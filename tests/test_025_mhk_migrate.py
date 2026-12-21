"""Tests for the MHK → Timelink home migration.

Docker-free parts (scan, scaffold+copy, users, passwords, linking
exporter against a sqlite stub of the legacy schema) run everywhere;
the rebuild+identification-import path uses the session Kleio server
fixture, and live-MariaDB export is skipped unless MHK is installed.
"""

from pathlib import Path

import pytest
from sqlalchemy import create_engine, text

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
    assert result["files_copied"]["sources"] == 1
    assert (project / ".timelink-project").is_file()
    assert (to_home / ".timelink-home").is_file()
    assert (project / "sources" / "b1685.cli").is_file()
    for byproduct in ("b1685.xml", "b1685.rpt"):
        assert not (project / "sources" / byproduct).exists()
    assert (project / "identifications" / "mhk_identification_demo.cli").is_file()
    assert not (project / "identifications" / "mhk_identification_demo.org").exists()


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


# ------------------------------------------- full migration (kleio path)


def test_full_migration_with_rebuild(mhk_home, tmp_path):
    """End to end: scaffold, copy, rebuild, import identifications, users.

    The driver starts (and stops) its own Kleio server on the target
    home, exactly as the CLI does — the session fixture serves a
    different home and cannot see the migrated files. Requires Docker.
    """
    to_home = tmp_path / "timelink-home"
    report = migrate_mhk_home(
        mhk_home,
        to_home,
        projects=["demo"],
        skip_users=False,
        registry_path=tmp_path / "registry.json",  # never touch the real one
    )
    assert report["errors"] == []
    project = report["projects"][0]
    assert project["files_copied"]["sources"] == 1
    assert project["entities"] > 0  # the fonte group became entities
    users = {u["name"]: u for u in report["users"]["users"]}
    assert users["demo"]["password_migrated"] is True
    # the migrated database is discoverable in the new home
    from timelink.api.projects import discover_projects

    assert "demo" in {p["name"] for p in discover_projects(to_home)}
