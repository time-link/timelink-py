"""Identifications of an MHK database that the identification files did not bring over.

The migration from MHK imports the identification files of a project, then
compares the result with the MHK database, and offers to import what is
missing straight from it (``timelink.mhk.linking_import``).

The MHK database is a SQLite stub of the legacy schema. No Kleio server is
needed: the migrated project is given its occurrences with a translation
written by hand, as if its sources had been imported.

"""

from datetime import timedelta
from pathlib import Path

import pytest
from sqlalchemy import create_engine, text
from typer.testing import CliRunner

from tests.kleio_import_helpers import import_xml, links, source_xml
from timelink.api.database import TimelinkDatabase
from timelink.api.models import KleioImportedFile
from timelink.api.models.rentity import Link, LinkStatus, REntity
from timelink.api.projects import read_registry, register_project
from timelink import cli as cli_module
from timelink.cli import app
from timelink.mhk import migrate as migration
from timelink.mhk.linking_import import (
    check_identifications,
    has_missing,
    import_identifications,
    read_mhk_identifications,
)
from timelink.mhk.migrate import identification_offer, import_offered_identifications, link_plan, migrate_mhk_home

USER = "demo"
DBNAME = "demo_db"

# the occurrences, in the sources of the project
PERSONS = [("per1", "Maria Silva"), ("per2", "Maria S."), ("per3", "João Silva")]

# (real entity, user, status, description, occurrence): rp-9 and rp-10 of
# user demo, rp-20 of another user. per-lost is not an entity of MHK: its
# link is dangling there too.
MHK_LINKS = [
    ("rp-9", "demo", "N", "Maria Silva", "per1"),
    ("rp-9", "demo", "N", "Maria Silva", "per2"),
    ("rp-9", "demo", "N", "Maria Silva", "per-lost"),
    ("rp-10", "demo", "N", "João Silva", "per3"),
    ("rp-20", "boss", "N", "Someone else", "per1"),
]

NOTHING_MISSING = {"real_entities": 0, "links": 0}


def _write(path: Path, content: str):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")


def mhk_database(path: Path) -> str:
    """A SQLite stub of the legacy schema holding the identifications above"""
    url = f"sqlite:///{path}"
    real = {link[:4] for link in MHK_LINKS}
    with create_engine(url).begin() as connection:
        connection.execute(
            text(
                "CREATE TABLE rentities (id varchar(64), the_class varchar(64), "
                "description varchar(128), status char(1), user varchar(64), obs varchar(16000))"
            )
        )
        connection.execute(text("CREATE TABLE rpersons (id varchar(64), sname varchar(64), sex char(1))"))
        connection.execute(text("CREATE TABLE entities (id varchar(64), class varchar(64))"))
        connection.execute(text("CREATE TABLE links (rid varchar(64), instance varchar(64), rule varchar(4000))"))
        connection.execute(
            text("INSERT INTO rentities VALUES (:id, 'rperson', :description, :status, :user, NULL)"),
            [dict(zip(("id", "user", "status", "description"), row)) for row in sorted(real)],
        )
        connection.execute(
            text("INSERT INTO entities VALUES (:id, 'person')"), [{"id": person} for person, _ in PERSONS]
        )
        connection.execute(
            text("INSERT INTO links VALUES (:rid, :instance, 'same-name')"),
            [{"rid": rid, "instance": occurrence} for rid, _, _, _, occurrence in MHK_LINKS],
        )
    return url


def mhk_home(root: Path) -> Path:
    """An MHK home with one project: sources, an identification file, a user"""
    home = root / "mhk-home"
    project = home / "sources" / "demo"
    _write(project / "sources" / "persons.cli", "kleio$gacto2.str\n")
    _write(
        project / "identifications" / "mhk_identification_demo.cli",
        "kleio$gacto2.str/authorities/Generated from database demo_db by user demo\n\n"
        "   identifications$real-entities-demo/Real entities/dbase=demo_db/user=demo/mode=backup\n",
    )
    _write(project / "identifications" / "mhk_identification_demo.json", '{"stale": "byproduct of MHK"}')
    _write(
        home / "users" / "demo" / "conf" / "mhk_user.properties",
        "mhk.user.level=2\nmhk.dbname=demo_db\nmhk.sources.base.dir=sources/demo\n",
    )
    return home


@pytest.fixture()
def url(tmp_path) -> str:
    return mhk_database(tmp_path / "demo_db.sqlite")


@pytest.fixture()
def database(tmp_path) -> TimelinkDatabase:
    """A Timelink database holding the occurrences, as after importing the sources"""
    directory = tmp_path / "database"
    db = TimelinkDatabase("demo", "sqlite", db_path=str(directory))
    translation = directory.parent / "persons.xml"
    translation.write_text(source_xml("ki-persons", PERSONS), encoding="utf-8")
    stats = import_xml(db, translation)
    assert stats["nerrors"] == 0, stats["errors"]
    yield db
    db.engine.dispose()


# ------------------------------------------------------------ reading and comparing


def test_read_mhk_identifications(url):
    original = read_mhk_identifications(DBNAME, USER, url)

    assert (original["database"], original["user"]) == (DBNAME, USER)
    assert {real.id for real in original["real_entities"]} == {"rp-9", "rp-10"}
    assert {(link.rid, link.entity) for link in original["links"]} == {
        ("rp-9", "per1"),
        ("rp-9", "per2"),
        ("rp-9", "per-lost"),
        ("rp-10", "per3"),
    }
    assert original["occurrences_not_in_mhk"] == {"per-lost"}

    every_user = read_mhk_identifications(DBNAME, None, url)
    assert {real.id for real in every_user["real_entities"]} == {"rp-9", "rp-10", "rp-20"}


def test_compare_tells_what_is_not_in_the_timelink_database(database, url):
    check = check_identifications(database, DBNAME, USER, url)

    assert check["original"] == {"real_entities": 2, "links": 4}
    assert check["imported"] == {"real_entities": 0, "links": 0}
    # the link to per-lost is left out: it could not be imported at all
    assert check["missing"] == {"real_entities": 2, "links": 3}
    assert check["links_to_occurrences_not_in_database"] == 1
    assert check["links_dangling_in_mhk"] == 1
    assert has_missing(check)


def test_compare_counts_a_link_whatever_its_user_in_timelink(database, url):
    """The identification files may name the user differently from the database"""
    with database.session() as session:
        session.add(REntity(id="rp-9", user=USER, description="Maria Silva", status=LinkStatus.N))
        session.flush()
        session.add(Link(rid="rp-9", entity="per1", user="someone-else", status=LinkStatus.N, rule="same-name"))
        session.commit()

    check = check_identifications(database, DBNAME, USER, url)

    assert check["imported"] == {"real_entities": 1, "links": 1}
    assert check["missing"] == {"real_entities": 1, "links": 2}


# --------------------------------------------------------------------- importing


def test_add_missing_imports_only_what_is_absent(database, url):
    """What the identification files brought, a real entity and a link, stays as it is"""
    with database.session() as session:
        session.add(REntity(id="rp-9", user=USER, description="Maria Silva, as the file has her", status=LinkStatus.N))
        session.flush()
        session.add(Link(rid="rp-9", entity="per1", user=USER, status=LinkStatus.N, rule="as the file has it"))
        session.commit()

    result = import_identifications(database, DBNAME, USER, mode="add-missing", connection_string=url)

    assert (result["real_entities_created"], result["real_entities_replaced"]) == (1, 0)
    assert (result["links_created"], result["links_replaced"]) == (2, 0)
    assert result["links_skipped"] == 1, "the link to per-lost"
    assert result["before"]["missing"] == {"real_entities": 1, "links": 2}
    assert result["after"]["missing"] == NOTHING_MISSING
    assert result["register"] == "mhk-demo_db-demo"
    assert links(database) == [
        (USER, "rp-10", "per3", LinkStatus.N, "same-name", None, "mhk-demo_db-demo"),
        (USER, "rp-9", "per1", LinkStatus.N, "as the file has it", None, None),
        (USER, "rp-9", "per2", LinkStatus.N, "same-name", None, "mhk-demo_db-demo"),
    ]
    with database.session() as session:
        assert session.get(REntity, "rp-9").description == "Maria Silva, as the file has her"
        assert session.get(REntity, "rp-10").description == "João Silva"
        # the legacy status is stored as the import of an identification file stores it
        assert session.get(REntity, "rp-10").status == LinkStatus.N


def test_replace_overwrites_what_the_files_brought_and_nothing_else(database, url):
    """Links made by hand or declared in the sources are never touched, and nothing is deleted"""
    with database.session() as session:
        session.add(REntity(id="rp-9", user="another", description="Edited in Timelink", status=LinkStatus.MANUAL))
        session.flush()
        session.add(
            Link(rid="rp-9", entity="per1", user="another", status=LinkStatus.MANUAL, rule="edited", aregister="reg")
        )
        session.add(Link(rid="rp-9", entity="per2", user="alice", status=LinkStatus.MANUAL, rule="by hand"))
        session.add(Link(rid="rp-10", entity="per3", user=USER, status=LinkStatus.SOURCE, rule="same_as", source="s1"))
        session.commit()

    result = import_identifications(database, DBNAME, USER, mode="replace", connection_string=url)

    assert (result["real_entities_created"], result["real_entities_replaced"]) == (1, 1)
    assert (result["links_created"], result["links_replaced"]) == (0, 1)
    assert links(database) == [
        ("alice", "rp-9", "per2", LinkStatus.MANUAL, "by hand", None, None),  # made by hand
        (USER, "rp-10", "per3", LinkStatus.SOURCE, "same_as", "s1", None),  # declared in a source
        (USER, "rp-9", "per1", LinkStatus.N, "same-name", None, "mhk-demo_db-demo"),  # came from a register
    ]
    with database.session() as session:
        real = session.get(REntity, "rp-9")
        assert (real.user, real.description, real.status) == (USER, "Maria Silva", LinkStatus.N)


def test_every_user_can_be_imported_at_once(database, url):
    result = import_identifications(database, DBNAME, None, connection_string=url)

    assert (result["real_entities_created"], result["links_created"]) == (3, 4)
    assert result["after"]["missing"] == NOTHING_MISSING
    assert {(link[0], link[1]) for link in links(database)} == {
        (USER, "rp-9"),
        (USER, "rp-10"),
        ("boss", "rp-20"),
    }


def test_add_missing_can_be_repeated(database, url):
    import_identifications(database, DBNAME, USER, connection_string=url)
    before = links(database)

    again = import_identifications(database, DBNAME, USER, connection_string=url)

    assert (again["real_entities_created"], again["links_created"]) == (0, 0)
    assert again["register"] == "mhk-demo_db-demo", "the same register records the origin"
    assert links(database) == before
    with database.session() as session:
        assert session.query(Link.id).count() == 3


def test_unknown_mode_is_refused(database, url):
    with pytest.raises(ValueError, match="mode must be one of"):
        import_identifications(database, DBNAME, USER, mode="merge", connection_string=url)


# ------------------------------------------------------------------- the migration


@pytest.fixture()
def migrated(tmp_path):
    """An MHK home whose project was migrated without rebuilding, then given its occurrences

    Returns the MHK home, the Timelink home and the function that gives the
    URL of an MHK database.
    """
    home = mhk_home(tmp_path)
    url = mhk_database(tmp_path / "demo_db.sqlite")
    to_home = tmp_path / "timelink-home"
    report = migrate_mhk_home(
        home,
        to_home,
        skip_users=True,
        skip_rebuild=True,
        registry_path=tmp_path / "registry.json",
        mhk_connection_string=lambda dbname: url,
    )
    assert report["errors"] == []
    assert report["identifications_offer"] == [], "nothing was rebuilt, so nothing was compared"
    assert report["mhk_database_checked"] is False
    # the sources were translated and imported out of band
    project = to_home / "projects" / "demo"
    assert (project / "identifications" / "mhk_identification_demo.cli").is_file()
    assert not (project / "identifications" / "mhk_identification_demo.json").exists()
    db = TimelinkDatabase("demo", "sqlite", db_path=str(project / "database" / "sqlite"))
    translation = tmp_path / "persons.xml"
    translation.write_text(source_xml("ki-persons", PERSONS), encoding="utf-8")
    assert import_xml(db, translation)["nerrors"] == 0
    db.engine.dispose()
    return home, to_home, (lambda dbname: url)


def run_again(migrated, **kwargs):
    home, to_home, connect = migrated
    return migrate_mhk_home(
        home,
        to_home,
        skip_users=True,
        registry_path=to_home.parent / "registry.json",
        mhk_connection_string=connect,
        **kwargs,
    )


def test_a_second_run_compares_with_mhk_and_offers_what_is_missing(migrated):
    """A project already migrated is kept as it is; its identifications are compared with MHK"""
    home, to_home, _ = migrated

    report = run_again(migrated)

    assert report["errors"] == []
    assert report["mhk_database_checked"] is True
    project = report["projects"][0]
    assert project["already_migrated"] is True
    assert "files_copied" not in project, "nothing was copied again"
    # what was never imported is, first: here all of it, the database of the
    # fixture having been built out of band, without the sources
    assert project["continued"] == {"sources": 1, "identification_files": 1}
    assert project["sources"]["files"] == 1 and project["identification_files"]["files"] == 1
    check = project["identifications_check"][0]
    assert check["missing"] == {"real_entities": 2, "links": 3}
    assert (project["rentities"], project["links"]) == (0, 0)

    offer = report["identifications_offer"]
    assert len(offer) == 1
    entry = offer[0]
    assert (entry["project"], entry["database"], entry["user"]) == ("demo", DBNAME, USER)
    assert entry["original"] == {"real_entities": 2, "links": 4}
    assert entry["present"] == {"real_entities": 0, "links": 0}
    assert "imported" not in entry, "nothing is imported by the report"
    message = entry["message"]
    assert (
        f"demo: 2 real entities and 3 links of user {USER} in the MHK database {DBNAME} "
        "are not in the Timelink database (the identification files did not bring them over)." in message
    )
    assert "The Timelink database has 0 of its 2 real entities and 0 of its 4 links." in message
    assert (
        "Besides, 1 link there points to occurrences that are not in the Timelink database "
        "and cannot be imported (1 of them is not even in the entities of MHK)." in message
    )
    assert "add-missing  adds only what is missing" in message
    assert "replace      also replaces what the identification files brought" in message
    assert entry["commands"] == {
        mode: (
            f"timelink migrate mhk --from {home} --to {to_home} " f"--projects demo --missing-identifications {mode}"
        )
        for mode in ("add-missing", "replace")
    }
    assert all(command in message for command in entry["commands"].values())


def test_a_second_run_imports_what_the_first_left_out_and_nothing_else(migrated):
    """What was never imported is; a source changed in the Timelink copy since is left alone

    A source changed since the import is one whose translation is later than
    it. The file is not edited here: on Linux the Kleio server rewrites a
    translated file as the user of its container, and it cannot be written.
    """
    home, to_home, _ = migrated

    first = run_again(migrated)

    assert first["projects"][0]["continued"] == {"sources": 1, "identification_files": 1}
    assert first["projects"][0]["sources"]["not_imported"] == 0

    # the server gives the time of a translation to the minute: for it to be
    # later than the import of the first run, that import is made an hour older
    source = to_home / "projects" / "demo" / "sources" / "persons.cli"
    database = TimelinkDatabase("demo", "sqlite", db_path=str(source.parent.parent / "database" / "sqlite"))
    with database.session() as session:
        (row,) = (
            session.query(KleioImportedFile).filter(KleioImportedFile.path == "projects/demo/sources/persons.cli").all()
        )
        row.imported -= timedelta(hours=1)
        session.commit()
    database.engine.dispose()

    second = run_again(migrated)

    project = second["projects"][0]
    assert second["errors"] == []
    assert project["continued"] == {"sources": 0, "identification_files": 0}
    assert project["sources"]["not_imported"] == 1, "the changed source waits for the project's own update"


def test_taking_the_offer_adds_what_is_missing(migrated):
    report = run_again(migrated)

    results = import_offered_identifications(report, migrated[1], "add-missing", mhk_connection_string=migrated[2])

    assert report["errors"] == []
    (result,) = results
    assert (result["mode"], result["real_entities_created"], result["links_created"]) == ("add-missing", 2, 3)
    assert result["links_skipped"] == 1
    assert report["identifications_offer"][0]["imported"] is result
    project = report["projects"][0]
    assert (project["rentities"], project["links"]) == (2, 3)
    assert project["identifications_check"] == [result["after"]], "the project's comparison tells how things stand"

    # with everything in place, a new run has nothing to offer
    after = run_again(migrated)
    assert after["identifications_offer"] == []
    assert identification_offer(after) == []


def test_a_mode_imports_at_once(migrated):
    report = run_again(migrated, missing_identifications="add-missing")

    assert report["missing_identifications"] == "add-missing"
    assert report["identifications_offer"][0]["imported"]["links_created"] == 3
    assert (report["projects"][0]["rentities"], report["projects"][0]["links"]) == (2, 3)


def test_an_mhk_database_that_cannot_be_read_is_reported_not_fatal(migrated):
    def cannot_connect(dbname):
        raise OSError(f"no such database: {dbname}")

    home, to_home, _ = migrated
    report = migrate_mhk_home(
        home,
        to_home,
        skip_users=True,
        registry_path=to_home.parent / "registry.json",
        mhk_connection_string=cannot_connect,
    )

    assert report["errors"] == []
    check = report["projects"][0]["identifications_check"][0]
    assert check["error"] == "OSError: no such database: demo_db"
    assert report["identifications_offer"] == []


def test_the_flags_are_checked(migrated):
    with pytest.raises(ValueError, match="links_from must be one of"):
        run_again(migrated, links_from="mariadb")
    with pytest.raises(ValueError, match="missing_identifications must be"):
        run_again(migrated, missing_identifications="merge")


def test_exports_only_does_not_compare(migrated):
    """``links_from="exports"`` imports the files and leaves the database alone"""
    report = run_again(migrated, links_from="exports")

    assert report["mhk_database_checked"] is False
    assert "identifications_check" not in report["projects"][0]
    assert report["identifications_offer"] == []


# ------------------------------------------------- where the files say they come from


def test_where_an_identification_file_says_it_comes_from(tmp_path):
    """MHK writes the database and user of an export in the header of the file"""
    from timelink.mhk.migrate import describe_origin, files_from_elsewhere, identification_origin

    def file(name, text):
        path = tmp_path / name
        path.write_text(text, encoding="utf-8")
        return path

    header = (
        "   identifications$real-entities/Real entities, including real persons and real objects"
        "/dbase=china/user=china-coimbra/mode=backup\n"
    )
    assert identification_origin(file("a.cli", f"kleio$gacto2.str\n\n{header}  rperson$rp-1/x/m\n")) == {
        "database": "china",
        "user": "china-coimbra",
    }
    only_database = identification_origin(file("b.cli", header.replace("/user=china-coimbra", "")))
    assert only_database == {"database": "china", "user": None}
    assert describe_origin(only_database) == "MHK database china"
    assert describe_origin({"database": None, "user": "someone"}) == "user someone"
    # what a file leaves unsaid matches any user, and any database
    assert files_from_elsewhere({"b.cli": only_database}, [("anyone", "china")]) == []
    assert files_from_elsewhere({"b.cli": only_database}, [("anyone", "other")]) == ["b.cli"]
    assert files_from_elsewhere(None, []) == []
    # no header, an empty one, no file
    assert identification_origin(file("c.cli", "kleio$gacto2.str\n  rperson$rp-1/x/m\n")) is None
    assert identification_origin(file("d.cli", "kleio$gacto2.str\n   identifications$x/y/mode=backup\n")) is None
    assert identification_origin(tmp_path / "missing.cli") is None


def test_a_project_without_an_mhk_user_has_its_files_imported_and_nothing_compared(tmp_path):
    """Files without an MHK user to compare with: the plan says that, not that a database is compared"""
    home = mhk_home(tmp_path)
    (home / "users").rename(tmp_path / "users-away")

    plan = migrate_mhk_home(home, tmp_path / "timelink-home", dry_run=True)

    (project,) = plan["projects"]
    assert project["link_strategy"] == "exports"
    assert link_plan(project["link_strategy"], project).endswith(
        "imported after the sources; the project has no MHK user, so no database is compared with the result"
    )
    assert project["ident_from_other"] == ["mhk_identification_demo.cli"]


def test_a_file_from_another_database_and_user_is_said_to_be_so(migrated):
    """An old file is often from another MHK database, or user: the plan and the offer say so"""
    home, _, _ = migrated
    file = home / "sources" / "demo" / "identifications" / "mhk_identification_demo.cli"
    file.write_text(
        file.read_text(encoding="utf-8").replace("dbase=demo_db/user=demo", "dbase=old_db/user=someone"),
        encoding="utf-8",
    )

    plan = run_again(migrated, dry_run=True)

    assert plan["projects"][0]["ident_from_other"] == ["mhk_identification_demo.cli"]

    report = run_again(migrated)

    entry = report["identifications_offer"][0]
    assert entry["ident_from"] == {"mhk_identification_demo.cli": {"database": "old_db", "user": "someone"}}
    assert (
        "are not in the Timelink database. The identification file mhk_identification_demo.cli was generated "
        "from MHK database old_db, user someone, not from this database and user: what it holds and what this "
        "database holds can differ. The Timelink database has 0 of its 2 real entities" in entry["message"]
    )
    assert "did not bring them over" not in entry["message"]


def test_cli_plan_says_where_the_identification_files_come_from(cli, migrated):
    file = migrated[0] / "sources" / "demo" / "identifications" / "mhk_identification_demo.cli"
    file.write_text(file.read_text(encoding="utf-8").replace("user=demo", "user=someone"), encoding="utf-8")

    result = cli("--dry-run")

    assert result.exit_code == 0, result.output
    assert (
        "identification file mhk_identification_demo.cli: generated from MHK database demo_db, user someone"
        " — not a database and user of this project" in result.output
    )


# ------------------------------------------------------------------------- the CLI


@pytest.fixture()
def cli(migrated, monkeypatch):
    """The migrate command on the migrated home, reading its MHK database from the stub

    The registry the command writes to when told nothing is the one the test
    suite isolates in the test's own directory.
    """
    home, to_home, connect = migrated
    monkeypatch.setattr(migration, "get_connection_string", connect)
    monkeypatch.setattr(migration, "is_mhk_installed", lambda: True)
    runner = CliRunner()

    def invoke(*arguments, **kwargs):
        return runner.invoke(
            app, ["migrate", "mhk", "--from", str(home), "--to", str(to_home), "--skip-users", *arguments], **kwargs
        )

    return invoke


def test_cli_says_what_is_missing_and_how_to_import_it(cli):
    result = cli()

    assert result.exit_code == 0, result.output
    assert "  demo  already migrated, kept" in result.output
    assert "identifications in MHK database demo_db, user demo: real entities 0/2, links 0/4 imported" in result.output
    assert "1 link to occurrences that are not in this database (1 of them dangling in MHK too)" in result.output
    assert "Identifications in the MHK database that were not migrated:" in result.output
    assert (
        "demo: 2 real entities and 3 links of user demo in the MHK database demo_db "
        "are not in the Timelink database" in result.output
    )
    assert "--missing-identifications add-missing" in result.output
    assert "--missing-identifications replace" in result.output
    # nobody is there to ask
    assert "Import them now" not in result.output


def test_cli_says_what_a_second_run_imported(cli):
    result = cli()

    assert result.exit_code == 0, result.output
    assert (
        "  demo  already migrated, kept  continued: 1 source, 1 identification file"
        " imported that an earlier run left out" in result.output
    )


def test_the_cli_says_when_the_server_gave_up_on_a_file_and_when_an_import_crashed():
    """The causes, where the counts of errors said nothing"""
    files = {
        "files": 178,
        "files_with_problems": 2,
        "needs_translation": 0,
        "translation_errors": 1,
        "aborted": 1,
        "not_imported": 2,
        "import_errors": 0,
        "import_failed": 1,
        "problems": [
            {
                "path": "identifications/ids.cli",
                "status": "E",
                "import_status": "N",
                "errors": 10,
                "import_errors": 0,
                "problem": "translated with errors; not imported",
                "aborted": True,
                "first_error": "ERROR: ids.cli line 2784 ** Error: missing element(s) in rperson(rp-647/m) must have: sex sname",
                "import_error": None,
            },
            {
                "path": "sources/date.cli",
                "status": "V",
                "import_status": "N",
                "errors": 0,
                "import_errors": 0,
                "problem": "not imported; import failed",
                "aborted": False,
                "first_error": None,
                "import_error": "ValueError: invalid literal for int() with base 10: 'dia'",
            },
        ],
    }

    line = cli_module._files_line("sources", files)
    lines = cli_module._problem_lines(files)

    assert (
        "1 translated with errors (1 given up by the Kleio server), 2 not imported, 0 imported with errors,"
        " 1 of those crashed on import" in line
    )
    assert lines[1] == (
        "        the Kleio server gave up on it: all after the first error below was not translated. Look there."
    )
    assert lines[2].endswith("must have: sex sname")
    assert lines[4] == "        its import raised: ValueError: invalid literal for int() with base 10: 'dia'"


def test_the_cli_counts_the_notebooks():
    """In the plan, in what was copied, in what a second run brought over"""
    planned = cli_module._planned_project_lines(
        {
            "name": "demo",
            "link_strategy": "exports",
            "ident_exports": [],
            "work_files": {"notebooks": 7, "inferences": 1},
            "users": [],
            "ident_from": {},
        }
    )
    assert "  demo  links: exports  ident exports: 0  notebooks: 7 files, inferences: 1\n" in planned

    fresh = cli_module._migrated_project_lines(
        {
            "name": "demo",
            "files_copied": {
                "sources": 178,
                "structures": 2,
                "identifications": 1,
                "notebooks": 7,
                "inferences": 1,
                "extras": 6,
                "kept": 0,
            },
        }
    ).split("\n")
    assert fresh[0] == "  demo  sources: 178  structures: 2  idents: 1  notebooks: 7  inferences: 1  extras: 6"

    again = cli_module._migrated_project_lines(
        {
            "name": "demo",
            "already_migrated": True,
            "brought_over": {"notebooks": 7, "inferences": 1, "extras": 0, "kept": 1},
        }
    ).split("\n")
    assert again[1] == "    brought over: notebooks 7 files, inferences 1; 1 already there, kept"

    nothing = cli_module._migrated_project_lines(
        {
            "name": "demo",
            "already_migrated": True,
            "brought_over": {"notebooks": 0, "inferences": 0, "extras": 0, "kept": 0},
        }
    )
    assert len(nothing.split("\n")) == 1, "nothing brought over is not a line"


def test_cli_imports_adding_what_is_missing(cli):
    result = cli("--missing-identifications", "add-missing")

    assert result.exit_code == 0, result.output
    assert (
        "imported (add-missing): 2 real entities created, 0 replaced; 3 links created, 0 replaced; now 3/4 links"
        in (result.output)
    )
    # with nothing left to offer, nothing is imported again
    again = cli("--missing-identifications", "add-missing")
    assert again.exit_code == 0, again.output
    assert "that were not migrated" not in again.output


def test_cli_imports_replacing(cli):
    result = cli("--missing-identifications", "replace")

    assert result.exit_code == 0, result.output
    assert "imported (replace): 2 real entities created, 0 replaced; 3 links created, 0 replaced; now 3/4 links" in (
        result.output
    )


def test_cli_refuses_a_mode_that_does_not_exist(cli):
    result = cli("--missing-identifications", "merge")

    assert result.exit_code == 1
    assert "Error: missing_identifications must be 'report' or one of ('add-missing', 'replace')" in result.output


@pytest.fixture()
def at_a_terminal(monkeypatch):
    """The command is being run from a terminal, and so can ask"""
    monkeypatch.setattr(cli_module, "_someone_is_there_to_answer", lambda: True)


def test_cli_offers_to_import_on_the_spot(cli, at_a_terminal):

    declined = cli(input="\n")

    assert declined.exit_code == 0, declined.output
    assert "Import them now, directly from the MHK database? [y/N]:" in declined.output
    assert "\n    imported (" not in declined.output, "declined: nothing is imported"

    accepted = cli(input="y\nr\n")

    assert accepted.exit_code == 0, accepted.output
    assert "(a) add only what is missing  (r) also replace what the identification files brought [a]:" in (
        accepted.output
    )
    assert "imported (replace): 2 real entities created, 0 replaced; 3 links created, 0 replaced; now 3/4 links" in (
        accepted.output
    )


def test_cli_registers_the_projects_unless_told_not_to(cli, tmp_path):
    """The projects go to the registry given, to the default one, or to none"""
    told = tmp_path / "told-registry.json"
    cli("--registry", str(told))
    assert read_registry(told)["demo"]["path"] == str((tmp_path / "timelink-home" / "projects" / "demo").resolve())

    default = tmp_path / "projects.json"
    cli()
    assert "demo" in read_registry(default), "the default registry of the suite is the test directory's"
    default.unlink()

    left_alone = cli("--registry", "none")
    assert "registry: not registered (the registry was not to be touched)" in left_alone.output
    assert not default.exists(), "nothing was written to the default registry"


def test_a_registry_clash_does_not_stop_the_migration(cli, tmp_path):
    """A name already registered for another folder is reported; the project migrates all the same

    The folder is not in the MHK home: it is no MHK project of this home,
    so its entry is not renamed.
    """
    elsewhere = tmp_path / "elsewhere" / "demo"
    elsewhere.mkdir(parents=True)
    (elsewhere / ".timelink-project").touch()
    register_project(elsewhere)  # the registry of the suite, in the test directory

    plan = cli("--dry-run")
    assert (
        f"registry: 'demo' is registered for {elsewhere.resolve()}, which is not in this MHK home:"
        " the migrated project will not be registered" in plan.output
    )
    assert set(read_registry()) == {"demo"}, "a dry run changes nothing"

    result = cli()

    assert result.exit_code == 0, result.output
    assert (
        f"registry: not registered (project name 'demo' already registered for {elsewhere.resolve()}; "
        "unregister it first or choose another name)" in result.output
    )
    assert "already migrated, kept" in result.output
    assert "are not in the Timelink database" in result.output, "the project was compared all the same"
    assert read_registry()["demo"]["path"] == str(elsewhere.resolve()), "the registry is not rewritten"
    assert set(read_registry()) == {"demo"}


# ------------------------------------------------------------- names in the registry


def test_the_migrated_project_takes_the_name_of_the_mhk_folder(tmp_path):
    """The MHK project is often registered under its MHK folder; that entry becomes mhk-<name>"""
    home = mhk_home(tmp_path)
    registry = tmp_path / "registry.json"
    register_project(home / "sources" / "demo", registry_path=registry)
    registered_at = read_registry(registry)["demo"]["registered_at"]
    to_home = tmp_path / "timelink-home"

    plan = migrate_mhk_home(home, to_home, dry_run=True, registry_path=registry)

    assert plan["projects"][0]["registry_plan"] == {
        "path": str((home / "sources" / "demo").resolve()),
        "legacy_name": "mhk-demo",
    }
    assert set(read_registry(registry)) == {"demo"}, "a dry run changes nothing"

    report = migrate_mhk_home(home, to_home, skip_users=True, skip_rebuild=True, registry_path=registry)

    assert report["projects"][0]["registry"] == {
        "registered": True,
        "reason": None,
        "legacy_name": "mhk-demo",
        "legacy_path": str((home / "sources" / "demo").resolve()),
    }
    entries = read_registry(registry)
    assert entries["demo"]["path"] == str((to_home / "projects" / "demo").resolve())
    assert entries["mhk-demo"]["path"] == str((home / "sources" / "demo").resolve())
    assert entries["mhk-demo"]["name"] == "mhk-demo"
    assert entries["mhk-demo"]["registered_at"] == registered_at, "the same registration, renamed"

    # a second run finds the name taken by the migrated project itself
    again = migrate_mhk_home(home, to_home, skip_users=True, skip_rebuild=True, registry_path=registry)

    assert again["projects"][0]["registry"] == {"registered": True, "reason": None}
    assert again["projects"][0].get("registry_plan") is None
    assert {name: entry["path"] for name, entry in read_registry(registry).items()} == {
        name: entry["path"] for name, entry in entries.items()
    }


def test_cli_renames_the_entry_of_the_mhk_folder(cli, migrated):
    """The command says what it did to the registry"""
    home, to_home, _ = migrated
    legacy = home / "sources" / "demo"
    register_project(legacy)  # the registry of the suite, in the test directory

    plan = cli("--dry-run")

    assert plan.exit_code == 0, plan.output
    assert (
        f"registry: 'demo' is registered for {legacy.resolve()}, a folder of this MHK home;"
        " the migrated project takes the name and that entry becomes 'mhk-demo'" in plan.output
    )
    assert set(read_registry()) == {"demo"}, "a dry run changes nothing"

    result = cli()

    assert result.exit_code == 0, result.output
    assert (
        f"registry: registered as demo; the entry for the MHK folder {legacy.resolve()} is now 'mhk-demo'"
        in result.output
    )
    assert {name: entry["path"] for name, entry in read_registry().items()} == {
        "demo": str((to_home / "projects" / "demo").resolve()),
        "mhk-demo": str(legacy.resolve()),
    }

    again = cli()

    assert "is now 'mhk-demo'" not in again.output, "nothing is left to rename"
    assert "registry:" not in again.output, "and there is nothing to say about the registry"
    assert set(read_registry()) == {"demo", "mhk-demo"}


def test_nothing_is_renamed_when_the_mhk_name_is_taken_too(cli, migrated, tmp_path):
    """Another folder is called mhk-<name>: the registry is left as it is, and the reason says so"""
    home = migrated[0]
    register_project(home / "sources" / "demo")
    other = tmp_path / "elsewhere"
    (other / "sources").mkdir(parents=True)
    register_project(other, name="mhk-demo")

    result = cli()

    assert result.exit_code == 0, result.output
    assert (
        f"registry: not registered (project name 'mhk-demo' already registered for {other.resolve()})" in result.output
    )
    assert {name: entry["path"] for name, entry in read_registry().items()} == {
        "demo": str((home / "sources" / "demo").resolve()),
        "mhk-demo": str(other.resolve()),
    }


def test_a_registered_project_can_be_renamed(tmp_path):
    from timelink.api.projects import rename_registered_project

    registry = tmp_path / "registry.json"
    first, second = tmp_path / "first", tmp_path / "second"
    for folder in (first, second):
        (folder / "sources").mkdir(parents=True)
    register_project(first, registry_path=registry)
    register_project(second, registry_path=registry)

    entry = rename_registered_project("first", "mhk-first", registry_path=registry)

    assert (entry["name"], entry["path"]) == ("mhk-first", str(first.resolve()))
    assert sorted(read_registry(registry)) == ["mhk-first", "second"]
    assert rename_registered_project("mhk-first", "mhk-first", registry_path=registry)["name"] == "mhk-first"
    for old, new, message in (
        ("mhk-first", "second", "'second' already registered for"),
        ("first", "third", "'first' is not registered"),
        ("mhk-first", "with/slash", "invalid project name"),
    ):
        with pytest.raises(ValueError, match=message):
            rename_registered_project(old, new, registry_path=registry)
    assert sorted(read_registry(registry)) == ["mhk-first", "second"], "a refused rename writes nothing"
