"""Tests for the MHK → Timelink home migration.

Docker-free parts (scan, scaffold+copy, users, passwords, linking
exporter against a sqlite stub of the legacy schema) run everywhere;
the rebuild+identification-import path uses the session Kleio server
fixture, and live-MariaDB export is skipped unless MHK is installed.
"""

import sqlite3
from datetime import datetime
from pathlib import Path
from types import SimpleNamespace

import pytest
from sqlalchemy import create_engine, text

from timelink.api.database import TimelinkDatabase
from timelink.api.models import KleioImportedFile
from timelink.api.projects import read_registry
from timelink.mhk import migrate as migration
from timelink.mhk.migrate import (
    LEVEL_TO_ACCESS,
    migrate_mhk_home,
    migrate_project,
    migrate_users,
    read_mhk_users,
    scan_mhk_home,
)
from timelink.mhk.passwords import (
    is_mhk_password_hash,
    make_mhk_password_hash,
    verify_mhk_password,
)

#: an acute accent on its own: "S" followed by it reads "Sé", as macOS stores the name
DECOMPOSED_ACENT = "\u0301"


# ------------------------------------------------------------- passwords


def test_mhk_password_roundtrip():
    """A hash made with the MHK algorithm verifies with username+password."""
    hash_str = make_mhk_password_hash("fauc", "segredo-1685")
    assert is_mhk_password_hash(hash_str)
    assert verify_mhk_password("fauc", "segredo-1685", hash_str)
    # the hashed input is username+password concatenated: wrong user fails
    assert not verify_mhk_password("other", "segredo-1685", hash_str)
    assert not verify_mhk_password("fauc", "wrong", hash_str)


def test_mhk_password_malformed():
    assert not verify_mhk_password("u", "p", "sha1:not:a:hash")
    assert not verify_mhk_password("u", "p", "")
    assert not verify_mhk_password("u", "p", "$argon2id$...")


# ------------------------------------------------------------ fixtures


def _write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def _make_mhk_home(root: Path) -> Path:
    """A small synthetic mhk-home: two projects, one user each."""
    home = root / "mhk-home"
    # project 1: one source file + byproducts that must NOT be copied
    _write(
        home / "sources" / "demo" / "sources" / "b1685.cli", "kleio$gacto2.str\n\n   fonte$b1685/tipo=reg paroquiais\n"
    )
    # a source with an accented letter in its name, in the decomposed form macOS writes
    _write(
        home / "sources" / "demo" / "sources" / f"Doc 4 S{DECOMPOSED_ACENT}.cli",
        "kleio$gacto2.str\n\n   fonte$doc4/tipo=reg\n",
    )
    _write(home / "sources" / "demo" / "sources" / "b1685.xml", "<kleio>generated</kleio>")
    _write(home / "sources" / "demo" / "sources" / "b1685.rpt", "generated report")
    _write(home / "sources" / "demo" / "structures" / "README.md", "# structures\n")
    _write(home / "sources" / "demo" / "identifications" / "README.md", "# identifications\n")
    _write(
        home / "sources" / "demo" / "identifications" / "mhk_identification_demo.cli",
        "kleio$gacto2.str/authorities/Generated from database demo_db by user demo\n"
        "\n   identifications$real-entities-demo/Real entities/dbase=demo_db/user=demo/date=20240101/mode=backup\n",
    )
    _write(home / "sources" / "demo" / "identifications" / "mhk_identification_demo.org", "generated")
    _write(home / "sources" / "demo" / "identifications" / "mhk_identification_demo.json", "{}")
    # project 2: no identification export (MariaDB path would apply)
    _write(home / "sources" / "other" / "sources" / "x.cli", "kleio$gacto2.str\n")
    _write(home / "sources" / "other" / "database" / "sqlite" / "old.sqlite", "")
    # users
    _write(
        home / "users" / "demo" / "conf" / "mhk_user.properties",
        "#User demo mhk properties\nmhk.user.level=2\nmhk.dbname=demo_db\nmhk.sources.base.dir=sources/demo\n",
    )
    _write(home / "users" / "demo" / "conf" / "pwd", make_mhk_password_hash("demo", "demo-secret"))
    _write(
        home / "users" / "boss" / "conf" / "mhk_user.properties",
        "mhk.user.level=3\nmhk.dbname=other_db\nmhk.sources.base.dir=sources/other\n",
    )
    _write(home / "users" / "boss" / "conf" / "pwd", make_mhk_password_hash("boss", "boss-secret"))
    return home


@pytest.fixture()
def mhk_home(tmp_path):
    return _make_mhk_home(tmp_path)


# ------------------------------------------------------------------ scan


def test_scan_mhk_home(mhk_home):
    scan = scan_mhk_home(mhk_home)
    names = {p["name"]: p for p in scan["projects"]}
    assert set(names) == {"demo", "other"}
    assert names["demo"]["ident_exports"] == ["mhk_identification_demo.cli"]
    assert names["other"]["ident_exports"] == []
    assert names["demo"]["users"] == ["demo"]
    assert names["demo"]["dbnames"] == ["demo_db"]
    users = {u["name"]: u for u in scan["users"]}
    assert users["boss"]["level"] == "3"
    assert is_mhk_password_hash(users["demo"]["password_hash"])


def test_read_mhk_users_missing_files(tmp_path):
    """A user directory without conf files is reported, not fatal."""
    (tmp_path / "users" / "ghost").mkdir(parents=True)
    users = read_mhk_users(tmp_path)
    assert users == [{"name": "ghost", "level": None, "dbname": None, "sources_base_dir": None, "password_hash": None}]


# ------------------------------------------------------- scaffold + copy


def test_migrate_project_copies_sources_not_byproducts(mhk_home, tmp_path):
    to_home = tmp_path / "timelink-home"
    result = migrate_project(mhk_home / "sources" / "demo", to_home)
    project = Path(result["path"])
    assert result["files_copied"]["sources"] == 2
    assert (project / ".timelink-project").is_file()
    assert (project / "sources" / f"Doc 4 S{DECOMPOSED_ACENT}.cli").is_file(), "the accented name is kept"
    assert (to_home / ".timelink-home").is_file()
    assert (project / "sources" / "b1685.cli").is_file()
    for byproduct in ("b1685.xml", "b1685.rpt"):
        assert not (project / "sources" / byproduct).exists()
    assert (project / "identifications" / "mhk_identification_demo.cli").is_file()
    assert not (project / "identifications" / "mhk_identification_demo.org").exists()
    # a .json there is what the Kleio server of MHK wrote when it translated
    # the file: often stale, sometimes empty or corrupt. The Timelink server
    # makes its own, so it is not taken.
    assert not (project / "identifications" / "mhk_identification_demo.json").exists()


def test_the_notebooks_and_the_inferences_are_copied_and_the_extras_only_when_asked(mhk_home, tmp_path):
    """The notebooks are the work of the researchers: they come with the project"""
    project = mhk_home / "sources" / "demo"
    _write(project / "notebooks" / "analysis.ipynb", "{}")
    _write(project / "notebooks" / "data.json", "[]")  # data of a notebook, not a byproduct of a translation
    _write(project / "notebooks" / "README.md", "# the notebooks of the project")
    _write(project / "notebooks" / ".venv" / "pyvenv.cfg", "a virtual environment is pruned")
    _write(project / "inferences" / "deduced.cli", "kleio$gacto2.str\n")
    _write(project / "extras" / "manual.docx", "x")

    scanned = {p["name"]: p for p in scan_mhk_home(mhk_home)["projects"]}
    assert scanned["demo"]["work_files"] == {"notebooks": 3, "inferences": 1}

    result = migrate_project(project, tmp_path / "timelink-home")

    copied = result["files_copied"]
    assert (copied["notebooks"], copied["inferences"], copied["extras"], copied["kept"]) == (3, 1, 0, 0)
    notebooks = Path(result["path"]) / "notebooks"
    assert (notebooks / "analysis.ipynb").is_file() and (notebooks / "data.json").is_file()
    assert (Path(result["path"]) / "inferences" / "deduced.cli").is_file()
    assert (notebooks / "README.md").read_text(
        encoding="utf-8"
    ) == "# the notebooks of the project", "over the scaffold's"
    assert not (notebooks / ".venv").exists()
    assert not (Path(result["path"]) / "extras").exists()

    with_extras = migrate_project(project, tmp_path / "with-extras", with_extras=True)

    assert with_extras["files_copied"]["extras"] == 1
    assert (Path(with_extras["path"]) / "extras" / "manual.docx").is_file()


def test_a_second_run_brings_over_the_notebooks_it_has_not_and_keeps_those_it_has(mhk_home, tmp_path):
    """A first run before the notebooks were taken, or notebooks added in MHK since

    A README the Timelink scaffold wrote gives way to the MHK project's one;
    any other file there is kept as it is.
    """
    to_home = tmp_path / "timelink-home"
    registry = tmp_path / "registry.json"
    project = mhk_home / "sources" / "demo"
    assert migrate_mhk_home(mhk_home, to_home, skip_rebuild=True, registry_path=registry)["errors"] == []
    notebooks = to_home / "projects" / "demo" / "notebooks"
    (notebooks / "mine.ipynb").write_text("{}", encoding="utf-8")  # written in the Timelink project since
    _write(project / "notebooks" / "analysis.ipynb", '{"cells": []}')
    _write(project / "notebooks" / "mine.ipynb", '{"edited": "in MHK"}')
    _write(project / "notebooks" / "README.md", "# the notebooks of the project")
    _write(project / "inferences" / "README.md", "# the inference rules of the project")

    second = migrate_mhk_home(mhk_home, to_home, skip_rebuild=True, registry_path=registry)

    assert second["errors"] == []
    by_name = {p["name"]: p for p in second["projects"]}
    assert by_name["demo"]["brought_over"] == {"notebooks": 2, "inferences": 1, "extras": 0, "kept": 1}
    assert by_name["other"]["brought_over"] == {"notebooks": 0, "inferences": 0, "extras": 0, "kept": 0}
    assert (notebooks / "analysis.ipynb").read_text(encoding="utf-8") == '{"cells": []}'
    assert (notebooks / "mine.ipynb").read_text(encoding="utf-8") == "{}", "not overwritten"
    assert (notebooks / "README.md").read_text(encoding="utf-8") == "# the notebooks of the project"
    assert not (to_home / "projects" / "demo" / "extras").exists()

    third = migrate_mhk_home(mhk_home, to_home, skip_rebuild=True, registry_path=registry)

    demo = {p["name"]: p for p in third["projects"]}["demo"]
    assert demo["brought_over"] == {"notebooks": 0, "inferences": 0, "extras": 0, "kept": 4}, "all there already"
    assert (notebooks / "mine.ipynb").read_text(encoding="utf-8") == "{}"


def test_dry_run_changes_nothing(mhk_home, tmp_path):
    to_home = tmp_path / "timelink-home"
    report = migrate_mhk_home(mhk_home, to_home, dry_run=True, skip_users=False)
    assert report["dry_run"] is True
    assert {p["name"] for p in report["projects"]} == {"demo", "other"}
    by_name = {p["name"]: p for p in report["projects"]}
    assert by_name["demo"]["link_strategy"] in ("exports", "none", "mariadb")
    assert not to_home.exists()  # nothing written
    assert report["users"] and {u["name"] for u in report["users"]} == {"demo", "boss"}


def test_unknown_project_names_fail_loudly(mhk_home, tmp_path):
    with pytest.raises(ValueError, match="not found"):
        migrate_mhk_home(mhk_home, tmp_path / "to", projects=["no-such-project"], dry_run=True)


def test_the_migration_can_be_run_again(mhk_home, tmp_path):
    """A second run on the same target keeps what was migrated, and does not fail

    The offer of the missing identifications is taken by running the command
    again, so a second run must neither copy the sources over those edited
    in Timelink nor stumble on what the first run left behind.
    """
    to_home = tmp_path / "timelink-home"
    registry = tmp_path / "registry.json"
    first = migrate_mhk_home(mhk_home, to_home, skip_rebuild=True, registry_path=registry)
    edited = to_home / "projects" / "demo" / "sources" / "b1685.cli"
    edited.write_text("kleio$gacto2.str\n   fonte$b1685/obs=edited in Timelink\n", encoding="utf-8")

    second = migrate_mhk_home(mhk_home, to_home, skip_rebuild=True, registry_path=registry)

    assert first["errors"] == second["errors"] == []
    assert {p["name"] for p in second["projects"]} == {"demo", "other"}
    assert all(p["already_migrated"] for p in second["projects"])
    assert all("files_copied" not in p for p in second["projects"])
    assert "edited in Timelink" in edited.read_text(encoding="utf-8")
    assert sorted(read_registry(registry)) == ["demo", "other"]
    # the users database: each project and user once
    with sqlite3.connect(second["users"]["database"]) as connection:
        assert connection.execute("SELECT count(*) FROM projects").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM users").fetchone()[0] == 2
        assert connection.execute("SELECT count(*) FROM user_project_access").fetchone()[0] == 2


def test_a_project_found_twice_is_migrated_once(mhk_home, tmp_path):
    """A project and a copy of it nested in another project, under the same name

    The first found is migrated; the others are reported in
    ``duplicate_projects``.
    """
    nested = mhk_home / "sources" / "other" / "projects" / "demo"
    _write(nested / "sources" / "b1685.cli", "kleio$gacto2.str\n")

    report = migrate_mhk_home(mhk_home, tmp_path / "to", skip_rebuild=True, registry_path=tmp_path / "registry.json")

    assert report["errors"] == []
    assert [p["name"] for p in report["projects"]] == ["demo", "other"]
    (duplicate,) = report["duplicate_projects"]
    assert duplicate == {
        "name": "demo",
        "path": str(nested),
        "kept": str(mhk_home / "sources" / "demo"),
    }
    assert len(report["users"]["users"]) == 2, "the users are migrated once"


# ----------------------------------------------------------------- users


def test_migrate_users(mhk_home, tmp_path):
    to_home = tmp_path / "timelink-home"
    to_home.mkdir()
    scan = scan_mhk_home(mhk_home)
    migrate_users(scan["users"], to_home, scan["projects"])
    assert (to_home / "system" / "database" / "sqlite" / "timelink_users.sqlite").is_file()

    from timelink.web.models.user import User
    from timelink.web.models.user_database import UserDatabase

    users_db = UserDatabase(
        db_name="timelink_users.sqlite", db_type="sqlite", db_path=str(to_home / "system" / "database" / "sqlite")
    )
    with users_db.session() as session:
        demo = users_db.get_user_by_nickname("demo", session=session)
        boss = users_db.get_user_by_nickname("boss", session=session)
        assert demo is not None and boss is not None
        assert boss.is_admin is True and demo.is_admin is False
        # the legacy hash is stored verbatim and still verifies
        assert verify_mhk_password("demo", "demo-secret", demo.hashed_password)
        assert verify_mhk_password("boss", "boss-secret", boss.hashed_password)
        # access follows the MHK level and the user->project map
        from timelink.web.models.project import Project, ProjectAccess

        rows = session.query(ProjectAccess).all()
        by_user_project = {}
        names = {p.id: p.name for p in session.query(Project).all()}
        ids = {u.nickname: u.id for u in session.query(User).all()}
        for row in rows:
            level = row.access_level.value if hasattr(row.access_level, "value") else row.access_level
            by_user_project[(row.user_id, names.get(row.project_id))] = str(level)
        assert by_user_project[(ids["demo"], "demo")] == LEVEL_TO_ACCESS["2"]
        assert by_user_project[(ids["boss"], "other")] == LEVEL_TO_ACCESS["3"]


# -------------------------------------------------------- linking export


def _legacy_schema_stub(db_path: Path) -> str:
    """sqlite stub of the legacy rentities/links schema with two rows."""
    url = f"sqlite:///{db_path}"
    engine = create_engine(url)
    with engine.begin() as conn:
        conn.execute(
            text(
                "CREATE TABLE rentities (id varchar(64), the_class varchar(64), "
                'description varchar(128), status char(1), "user" varchar(64), obs varchar(16000))'
            )
        )
        conn.execute(text("CREATE TABLE rpersons (id varchar(64), sname varchar(64), sex char(1))"))
        conn.execute(text("CREATE TABLE robjects (id varchar(64), the_type varchar(64))"))
        conn.execute(text("CREATE TABLE entities (id varchar(64), class varchar(64))"))
        conn.execute(
            text(
                "CREATE TABLE links (rid varchar(64), instance varchar(64), rule varchar(4000), lstatus varchar(1024))"
            )
        )
        conn.execute(
            text("INSERT INTO rentities VALUES (:id, :cls, :descr, :st, :u, :obs)"),
            [{"id": "rp-1", "cls": "rperson", "descr": "Maria Silva", "st": "N", "u": "demo", "obs": "nota"}],
        )
        conn.execute(text("INSERT INTO rpersons VALUES ('rp-1', 'Maria Silva', 'f')"))
        conn.execute(text("INSERT INTO entities VALUES ('per1', 'person')"))
        conn.execute(text("INSERT INTO links VALUES ('rp-1', 'per1', 'same-as from test', 'N')"))
        conn.execute(text("INSERT INTO links VALUES ('rp-1', 'missing-occ', 'other', 'N')"))
    return url


def test_linking_exporter(tmp_path):
    from timelink.mhk.linking_export import save_linking_dictionary

    url = _legacy_schema_stub(tmp_path / "legacy.sqlite")
    export = str(tmp_path / "identifications" / "mhk_identification_demo.json")
    count = save_linking_dictionary(url, export, for_user="demo", mhk_user="demo", mhk_admin="demo", db_name="demo_db")
    assert count == 1

    cli = Path(export[: -len(".json")] + ".cli").read_text(encoding="utf-8")
    assert cli.startswith("kleio$gacto2.str/authorities/")
    assert "identifications$real-entities-demo" in cli
    assert "/dbase=demo_db" in cli
    assert "/mode=backup" in cli
    assert "rperson$rp-1/Maria Silva/f" in cli
    # occurrences are numbered in instance order: missing-occ < per1
    assert "occ$missing-occ/id=rp-1-occ1/obs=WARNING: Occurrence missing" in cli
    assert "occ$per1/id=rp-1-occ2" in cli

    import json

    data = json.loads(Path(export).read_text(encoding="utf-8"))
    assert data["size"] == 1
    assert data["real_entities"][0]["links"][0]["obs"] == "WARNING: Occurrence missing"
    # a note goes in as a Kleio long string
    assert 'rperson$rp-1/Maria Silva/f/status=N\n         obs="""\nnota\n         """\n' in cli


def test_linking_exporter_notes_and_objects(tmp_path):
    """Notes already in Kleio long-string form go in as they are; a real object gets its type"""
    from timelink.mhk.linking_export import save_linking_dictionary

    url = _legacy_schema_stub(tmp_path / "legacy.sqlite")
    kleio_note = '"""Aluno em 1712. Veja "Coimbra" (1713), p. 5."""'
    with create_engine(url).begin() as connection:
        connection.execute(
            text("INSERT INTO rentities VALUES (:id, :cls, :descr, 'N', 'demo', :obs)"),
            [
                {"id": "rp-2", "cls": "robject", "descr": "Coimbra", "obs": kleio_note},
                {"id": "rp-3", "cls": "rperson", "descr": "Trino", "obs": 'escreveu """isto""" e o resto'},
                {"id": "rp-4", "cls": "rperson", "descr": "Branco", "obs": "   "},
            ],
        )
        connection.execute(text("INSERT INTO robjects VALUES ('rp-2', 'lugar')"))
        connection.execute(text("INSERT INTO rpersons VALUES ('rp-3', 'Trino', 'm')"))
        connection.execute(text("INSERT INTO rpersons VALUES ('rp-4', 'Branco', 'm')"))

    export = str(tmp_path / "identifications" / "mhk_identification_demo.json")
    count = save_linking_dictionary(url, export, for_user="demo", mhk_user="demo", mhk_admin="demo", db_name="demo_db")

    assert count == 4
    cli = Path(export[: -len(".json")] + ".cli").read_text(encoding="utf-8")
    # already a long string: verbatim, not wrapped in another
    assert f"      robject$rp-2/Coimbra/lugar/status=N\n         obs={kleio_note}\n" in cli
    # a note with a stray """ inside: a long string, the stray ones reduced to quotes
    assert '      rperson$rp-3/Trino/m/status=N\n         obs="""\nescreveu "isto" e o resto\n         """\n' in cli
    # a blank note: no obs element at all
    assert "      rperson$rp-4/Branco/m/status=N\n\n" in cli


# ------------------------------------------- full migration (kleio path)


def test_full_migration_with_rebuild(mhk_home, tmp_path):
    """End to end: scaffold, copy, rebuild, import the identification file, compare, users.

    The driver starts (and stops) its own Kleio server on the target
    home, exactly as the CLI does — the session fixture serves a
    different home and cannot see the migrated files. Requires Docker.
    The MHK database is the sqlite stub of the legacy schema.
    """
    to_home = tmp_path / "timelink-home"
    url = _legacy_schema_stub(tmp_path / "legacy.sqlite")
    report = migrate_mhk_home(
        mhk_home,
        to_home,
        projects=["demo"],
        skip_users=False,
        registry_path=tmp_path / "registry.json",  # never touch the real one
        mhk_connection_string=lambda dbname: url,
    )
    assert report["errors"] == []
    project = report["projects"][0]
    assert project["files_copied"]["sources"] == 2
    assert project["sources"]["files"] == 2 and project["sources"]["files_with_problems"] == 0, project["sources"]
    assert project["identification_files"]["files"] == 1, project["identification_files"]
    assert project["identification_files"]["files_with_problems"] == 0, project["identification_files"]
    assert project["entities"] > 0  # the fonte group became entities
    assert project["rentities"] == 0  # the identification file of the fixture declares no real entity
    # compared with the MHK database: its real entity rp-1 is not there,
    # and neither are the occurrences it is linked to
    (check,) = project["identifications_check"]
    assert check["missing"] == {"real_entities": 1, "links": 0}
    assert check["links_to_occurrences_not_in_database"] == 2
    assert check["links_dangling_in_mhk"] == 1
    (entry,) = report["identifications_offer"]
    assert entry["commands"]["add-missing"].endswith("--projects demo --missing-identifications add-missing")
    users = {u["name"]: u for u in report["users"]["users"]}
    assert users["demo"]["password_migrated"] is True
    # the migrated database is discoverable in the new home
    from timelink.api.projects import discover_projects

    assert "demo" in {p["name"] for p in discover_projects(to_home)}
    # the source with the accented name was imported like the other: the server answers an
    # empty document to a request for it, its translation file is read instead
    from sqlalchemy import text

    database = TimelinkDatabase("demo", "sqlite", db_path=str(to_home / "projects" / "demo" / "database" / "sqlite"))
    with database.session() as session:
        imported = set(session.execute(text("SELECT id FROM sources")).scalars())
    database.engine.dispose()
    assert {"b1685", "doc4"} <= imported


# --------------------------- a run that ended too early, and files the Kleio server gave up on


def _listed(path, status, import_status, errors=0, import_errors=0):
    """A Kleio file as the server lists it and the database knows it"""
    return SimpleNamespace(
        path=path,
        status=SimpleNamespace(value=status),
        import_status=SimpleNamespace(value=import_status),
        errors=errors,
        import_errors=import_errors,
    )


class _ListingServer:
    """A Kleio server that lists files and gives their reports, and nothing more"""

    def __init__(self, files, reports=None):
        self.files = files
        self.reports = reports or {}
        self.reported = []

    def get_translations(self, path="", recurse=True):
        return list(self.files)

    def get_report(self, kfile):
        self.reported.append(kfile.path)
        return self.reports.get(kfile.path)


ABORTED = (
    "** Processing rperson record rperson$rp-1754/domingos goncalves/m/status=N\n"
    "*** ERROR: MAXIMUM NUMBER OF ERRORS REACHED. TRANSLATION ABORTED.\n"
    "*** End of File\n\n"
    "ERROR: identifications/cli line 2784 ** Error: missing element(s) in rperson(rp-647/domingos cardoso/m)"
    " must have: sex sname\n"
)


def _as_listed(db, files, match_path=False):
    """get_import_status when there is no database: the files as the server lists them"""
    return files


def test_a_translation_the_server_gave_up_on_is_reported_with_its_first_error(monkeypatch):
    """Ten errors can be the rest of a file lost: the first error says where to look

    An identification file of an MHK home had a quote that was never closed; from
    there the server misread every line, gave up after ten errors, and 788 of
    its 990 real persons never reached the database. The report said "10
    translation errors".
    """
    files = [
        _listed("ids/gave-up.cli", "E", "E", errors=10, import_errors=1026),
        _listed("ids/with-errors.cli", "E", "I", errors=3),
        _listed("ids/clean.cli", "V", "I"),
    ]
    server = _ListingServer(
        files, {"ids/gave-up.cli": ABORTED, "ids/with-errors.cli": "ERROR: ids/with-errors.cli line 3 ** Error: a name"}
    )
    monkeypatch.setattr(migration, "get_import_status", _as_listed)

    report = migration._files_report(None, server, "ids")

    assert (report["files"], report["translation_errors"], report["aborted"]) == (3, 2, 1)
    gave_up, with_errors = report["problems"]
    assert gave_up["aborted"] is True and gave_up["first_error"] == ABORTED.splitlines()[-1]
    assert with_errors["aborted"] is False and with_errors["first_error"] is None
    assert server.reported == ["ids/gave-up.cli", "ids/with-errors.cli"], "only the files with translation errors"


def test_an_import_that_crashed_is_in_the_report_with_its_exception(monkeypatch):
    """A file whose import raised says so, where before it was only not imported"""
    files = [_listed("sources/date.cli", "V", "N"), _listed("sources/truncated.cli", "E", "N")]
    monkeypatch.setattr(migration, "get_import_status", _as_listed)
    failed = [
        {"path": "sources/date.cli", "error": "ValueError: invalid literal for int() with base 10: 'dia'"},
        {"path": "sources/truncated.cli", "error": "SAXParseException: no element found"},
    ]

    report = migration._files_report(None, _ListingServer(files, {"sources/truncated.cli": ABORTED}), "sources", failed)

    assert (report["not_imported"], report["import_failed"], report["aborted"]) == (2, 2, 1)
    date, truncated = report["problems"]
    assert date["problem"] == "not imported; import failed" and "dia" in date["import_error"]
    assert truncated["problem"] == "translated with errors; not imported; import failed"
    assert truncated["aborted"] is True, "both things wrong with it are said"


def test_a_report_the_server_cannot_give_costs_nothing(monkeypatch):
    """The first error of an aborted translation is a courtesy"""
    files = [_listed("sources/gave-up.cli", "E", "I", errors=10)]

    class Speechless(_ListingServer):
        def get_report(self, kfile):
            raise RuntimeError("the server cannot give the report")

    monkeypatch.setattr(migration, "get_import_status", _as_listed)

    report = migration._files_report(None, Speechless(files), "sources")

    assert (report["aborted"], report["translation_errors"]) == (0, 1)
    assert report["problems"][0]["aborted"] is False


def test_the_files_whose_import_failed_on_a_real_entity_not_there_yet(tmp_path):
    """A file can point to a real person declared in a file imported after it"""
    db = TimelinkDatabase(db_url=f"sqlite:///{tmp_path}/left_out.db")
    with db.session() as session:
        for path, report in (
            (
                "projects/p/identifications/a-ids.cli",
                "ERROR: a-ids.cli line 7 processing attach_to_rentity relation rp-1-occ1: Real entity rp-1 not found",
            ),
            (
                "projects/p/identifications/z-ids.cli",
                "ERROR: z-ids.cli line 9 processing attach_to_rentity relation rp-9-occ1:"
                " OccurrenceMissingError: Error, per1 must exist in the database",
            ),
            ("projects/p/sources/a.cli", "ERROR: a.cli line 1: Real entity rp-1 not found"),
        ):
            session.add(
                KleioImportedFile(
                    path=path,
                    name=Path(path).name,
                    structure="gacto2.str",
                    translator="KleioTranslator",
                    translation_date=datetime(2026, 12, 25),
                    error_rpt=report,
                )
            )
        session.commit()
    files = [
        _listed("projects/p/identifications/a-ids.cli", "V", "E"),
        _listed("projects/p/identifications/z-ids.cli", "V", "E"),
    ]

    waiting = migration._files_waiting_for_a_real_entity(db, _ListingServer(files), "projects/p/identifications")

    assert [kfile.path for kfile in waiting] == [
        "projects/p/identifications/a-ids.cli"
    ], "not the one failing on an occurrence, nor a file of the sources"
    db.engine.dispose()


class _RecordingDatabase:
    """A project database that records what the import from sources is asked"""

    def __init__(self, outcome=None):
        self.calls = []
        self.outcome = outcome or {"imported": [], "failed": []}

    def update_from_sources(self, path, **options):
        self.calls.append(("update", path, options))
        return self.outcome

    def import_from_xml(self, kfile, kserver=None, return_stats=True):
        self.calls.append(("again", kfile.path))


def test_identification_files_are_imported_again_for_the_real_persons_they_lacked(monkeypatch):
    files = [_listed("ids/a.cli", "V", "E"), _listed("ids/z.cli", "V", "E")]
    db = _RecordingDatabase()
    counts = iter([2, 0])
    monkeypatch.setattr(migration, "_count_by_import_status", lambda *args: next(counts))
    monkeypatch.setattr(migration, "_files_waiting_for_a_real_entity", lambda db, server, path: [files[0]])
    monkeypatch.setattr(
        migration, "_files_report", lambda db, server, path, failed=(): {"files": len(files), "failed": failed}
    )

    result = migration._import_identifications(db, _ListingServer(files), "ids")

    assert db.calls == [
        ("update", "ids", {"match_path": True, "with_translation_errors": True, "max_wait": None}),
        ("again", "ids/a.cli"),
    ], "all the files once, then the one that lacked a real entity"
    assert result == {"files": 2, "failed": [], "imported_again": ["ids/a.cli"], "imported": 2}


def test_in_a_project_already_migrated_the_identification_files_with_errors_are_imported_again(monkeypatch):
    db = _RecordingDatabase()
    counts = iter([3, 1])
    monkeypatch.setattr(migration, "_count_by_import_status", lambda *args: next(counts))
    monkeypatch.setattr(migration, "_files_waiting_for_a_real_entity", lambda db, server, path: [])
    monkeypatch.setattr(migration, "_files_report", lambda db, server, path, failed=(): {"files": 3})

    result = migration._import_identifications(db, _ListingServer([]), "ids", left_over=True)

    assert db.calls == [
        (
            "update",
            "ids",
            {
                "match_path": True,
                "with_translation_errors": True,
                "with_import_errors": True,
                "skip_updated": True,
                "max_wait": None,
            },
        )
    ]
    assert result["imported"] == 2, "never imported, or imported with errors: two of the three"


def test_a_project_already_migrated_is_continued_not_rebuilt(mhk_home, tmp_path, monkeypatch):
    """Running the command again imports what an earlier run left out; nothing is copied or built again"""
    to_home = tmp_path / "timelink-home"
    registry = tmp_path / "registry.json"
    migrate_mhk_home(mhk_home, to_home, skip_rebuild=True, registry_path=registry)
    continued = []

    def continue_project(name, home, db_type, server):
        continued.append(name)
        return {
            "sources": {"files": 2, "files_with_problems": 1},
            "sources_imported": 2,
            "identification_files": {"files": 1, "files_with_problems": 0},
            "identification_files_imported": 1,
        }

    monkeypatch.setattr(migration, "is_mhk_installed", lambda: False)
    monkeypatch.setattr(migration, "_has_database", lambda *args: True)
    monkeypatch.setattr(migration, "_continue_project", continue_project)
    server = object()

    second = migrate_mhk_home(mhk_home, to_home, registry_path=registry, kleio_server=server)

    assert second["errors"] == []
    assert continued == ["demo", "other"], "each project already migrated, with the server the command has"
    demo = next(p for p in second["projects"] if p["name"] == "demo")
    assert demo["already_migrated"] is True and "files_copied" not in demo
    assert demo["continued"] == {"sources": 2, "identification_files": 1}
    assert demo["sources"] == {"files": 2, "files_with_problems": 1}, "reported as after a rebuild"
    assert demo["identification_files"] == {"files": 1, "files_with_problems": 0}
