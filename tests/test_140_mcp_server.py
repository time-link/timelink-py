"""Test the Timelink MCP server tools (docs/mcp-tools-draft.md).

Builds the reference database through the library (as test_040 does),
then exercises the MCP tools against it with the context configured to
attach to the session Kleio server — the same path a deployment takes
with TIMELINK_MCP_KLEIO_URL/TOKEN.
"""

import asyncio
from pathlib import Path

import pytest
from sqlalchemy import text

from timelink.api.database import TimelinkDatabase
from timelink.api.database_utils import get_import_status as import_status_of
from timelink.api.models import Attribute, Person, REntity
from timelink.kleio.groups import KElement
from timelink.mcp import McpSettings, configure, get_context, reset_context
from timelink.mcp.guide import topic_names
from timelink.mcp.hints import closest
from timelink.mcp.paging import empty_page
from timelink.mcp.server import INSTRUCTIONS, create_server, load_db_structure
from timelink.mcp.tools.attributes import (
    attribute_types,
    attribute_values,
    entity_attributes,
    entity_details,
    find_entities_by_attribute,
    find_persons_by_name,
)
from timelink.mcp.tools.discovery import db_info, db_schema, list_databases, list_projects, scan_mhk_home
from timelink.mcp.tools.guide import timelink_guide
from timelink.mcp.tools.identity import entity_identity, find_real_entities
from timelink.mcp.tools.participation import act_participants, entity_acts
from timelink.mcp.tools.provenance import entity_source
from timelink.mcp.tools.relations import entity_relations, find_relations
from timelink.mcp.tools.sources import (
    get_import_report,
    get_import_status,
    get_translation_report,
    import_from_sources,
    kleio_server_info,
    translate_sources,
    wait_for_translations,
)

TEST_DB = "test_mcp_db"
TEST_SOURCES = "projects/test-project/sources/reference_sources/pandas"

EXPECTED_TOOLS = {
    "list_projects",
    "list_databases",
    "scan_mhk_home",
    "db_info",
    "db_schema",
    "attribute_types",
    "attribute_values",
    "find_entities_by_attribute",
    "find_persons_by_name",
    "entity_attributes",
    "entity_details",
    "find_relations",
    "entity_relations",
    "translate_sources",
    "wait_for_translations",
    "import_from_sources",
    "get_import_status",
    "get_import_report",
    "get_translation_report",
    "kleio_server_info",
    "timelink_guide",
    "find_real_entities",
    "entity_identity",
    "entity_acts",
    "act_participants",
    "entity_source",
}


def _attempt(thunk):
    """The value, or why it could not be had: the diagnosis must not fail itself"""
    try:
        return thunk()
    except Exception as exc:  # noqa: BLE001
        return f"{type(exc).__name__}: {exc}"


def _why_incomplete(database, kleio_server, files) -> str:
    """What the database and the translation files hold, for when the sources did not come in complete"""
    home = Path(kleio_server.kleio_home)
    parts = []
    with database.session() as session:
        counts = {}
        for table in ("entities", "persons", "attributes", "nattributes", "classes", "class_attributes"):
            counts[table] = _attempt(lambda t=table: session.execute(text(f"select count(*) from {t}")).scalar())
        parts.append(f"rows: {counts}")
        parts.append(
            "persons with a name: "
            + str(
                _attempt(lambda: session.execute(text("select count(*) from persons where name is not null")).scalar())
            )
        )
        parts.append(
            "persons of b1685 with a name: "
            + str(
                _attempt(
                    lambda: session.execute(
                        text("select count(*) from persons where id like 'b1685%' and name is not null")
                    ).scalar()
                )
            )
        )
        parts.append(
            "attribute types of the entities of b1685: "
            + str(
                _attempt(
                    lambda: session.execute(
                        text(
                            "select a.the_type, count(*) from attributes a join entities e on e.id = a.id"
                            " where e.id like 'b1685%' group by a.the_type order by 2 desc limit 8"
                        )
                    ).all()
                )
            )
        )
    for kfile in files:
        source = home / kfile.path
        xml, rpt = source.with_suffix(".xml"), source.with_suffix(".rpt")

        def describe(source=source, xml=xml, rpt=rpt):
            content = xml.read_text(encoding="utf-8", errors="replace")
            newer = round(source.stat().st_mtime - xml.stat().st_mtime, 3)
            tail = rpt.read_text(encoding="utf-8", errors="replace").splitlines()[-2:] if rpt.exists() else None
            head = source.read_text(encoding="utf-8").splitlines()[0][:60]
            return (
                f"{source.name}: source head {head!r}; xml {xml.stat().st_size} bytes,"
                f" 'residencia' {content.count('residencia')} times, {content.count('<group')} groups;"
                f" report tail {tail}; source newer than xml by {newer}s"
            )

        parts.append(str(_attempt(describe)))

    def element_classes():
        """The classes alive with the names the export gives its elements: with one that
        extends nothing but KElement alive, an import lost a name, a sex or a type
        (tests/test_016_import_element_class.py)"""
        return {
            name: [[base.__name__ for base in klass.__mro__] for klass in KElement.get_classes_for(name)]
            for name in ("nome", "sexo", "tipo", "valor")
        }

    parts.append("element classes: " + str(_attempt(element_classes)))
    return "\n".join(parts)


@pytest.fixture(scope="module")
def mcp_setup(kleio_server, tmp_path_factory):
    """Create the reference database and point the MCP context at it.

    The database lives in a multi-project home layout
    (``projects/<project>/database/sqlite``), exercising the recursive
    search and project annotation of list_databases.
    """
    home = tmp_path_factory.mktemp("mcp_home")
    sqlite_dir = home / "projects" / "test-mcp" / "database" / "sqlite"
    sqlite_dir.mkdir(parents=True)

    # build the database with the library, attaching the session server
    database = TimelinkDatabase(TEST_DB, "sqlite", db_path=str(sqlite_dir), kleio_server=kleio_server)
    outcome = database.update_from_sources(TEST_SOURCES)

    configure(
        McpSettings(
            db_type="sqlite",
            home=str(home),
            kleio_url=kleio_server.get_url(),
            kleio_token=kleio_server.get_token(),
        )
    )

    # the sources must have come in complete: the tests below read them, and
    # a database built out of half a translation would fail them for reasons
    # of its own. Said here, where the log of the build is shown with it.
    files = import_status_of(database, kleio_server.get_translations(path=TEST_SOURCES, recurse=True), match_path=True)
    standing = {
        kfile.path.rsplit("/", 1)[-1]: (
            kfile.status.value,
            kfile.errors,
            kfile.import_status.value if kfile.import_status else None,
        )
        for kfile in files
    }
    with database.session() as session:
        residences = session.query(Attribute).filter(Attribute.the_type == "residencia").count()
        unnamed = session.query(Person).filter(Person.id.like("b1685%"), Person.name.is_(None)).count()
        abreu = session.query(REntity).filter(REntity.description == "António de Abreu").count()
    if outcome["failed"] or residences == 0 or unnamed or not abreu:
        details = _why_incomplete(database, kleio_server, files)
        reset_context()
        with database.session() as session:
            database.drop_db(session=session)
        raise AssertionError(
            "the reference sources did not come in complete: "
            f"{outcome['failed']}; files (status, translation errors, import status): {standing};"
            f" attributes residencia: {residences}; persons of b1685 without a name: {unnamed};"
            f" real entity 'António de Abreu': {abreu}\n{details}"
        )

    yield {
        "db_name": TEST_DB,
        "project": "test-mcp",
        "home": str(home),
        "kleio_url": kleio_server.get_url(),
        "kleio_token": kleio_server.get_token(),
    }

    with database.session() as session:
        database.drop_db(session=session)
    reset_context()


# --------------------------------------------------------------- discovery


def test_scan_mhk_home(tmp_path):
    """The migration-advisory view of a legacy MHK home — read-only,
    and password hashes never appear in the result."""
    import json

    from timelink.mhk.passwords import make_mhk_password_hash

    home = tmp_path / "mhk-home"
    for sub in ("sources/legacy/sources", "sources/legacy/structures", "users/legacy/conf"):
        (home / sub).mkdir(parents=True)
    (home / "sources" / "legacy" / "sources" / "a.cli").write_text("kleio$gacto2.str\n", encoding="utf-8")
    (home / "users" / "legacy" / "conf" / "mhk_user.properties").write_text(
        "mhk.user.level=3\nmhk.dbname=legacy_db\nmhk.sources.base.dir=sources/legacy\n", encoding="utf-8"
    )
    (home / "users" / "legacy" / "conf" / "pwd").write_text(make_mhk_password_hash("legacy", "secret"))

    result = scan_mhk_home(str(home))
    projects = {p["name"]: p for p in result["projects"]}
    assert "legacy" in projects
    # no ident exports and (in tests) no MariaDB: strategy degrades to none
    assert projects["legacy"]["ident_exports"] == []
    assert projects["legacy"]["link_strategy"] in ("mariadb", "none")
    # the plan says in so many words how the identifications are taken
    assert projects["legacy"]["link_plan"].startswith(("No identification file", "No identifications to migrate"))
    assert projects["legacy"]["users"] == ["legacy"]
    users = {u["name"]: u for u in result["users"]}
    assert users["legacy"]["password_set"] is True
    assert users["legacy"]["level"] == "3"
    # the security property: no password material crosses the tool boundary
    assert "sha1:" not in json.dumps(result)
    assert "password_hash" not in json.dumps(result)


def test_scan_mhk_home_says_where_the_identification_files_come_from(tmp_path):
    """A file generated from another MHK database or user than the project's is pointed out."""
    home = tmp_path / "mhk-home"
    for sub in ("sources/legacy/sources", "sources/legacy/identifications", "users/legacy/conf"):
        (home / sub).mkdir(parents=True)
    (home / "sources" / "legacy" / "identifications" / "mhk_identification_legacy.cli").write_text(
        "kleio$gacto2.str\n\n   identifications$real-entities/Real entities/dbase=old_db/user=legacy/mode=backup\n",
        encoding="utf-8",
    )
    (home / "users" / "legacy" / "conf" / "mhk_user.properties").write_text(
        "mhk.user.level=3\nmhk.dbname=legacy_db\nmhk.sources.base.dir=sources/legacy\n", encoding="utf-8"
    )

    project = {p["name"]: p for p in scan_mhk_home(str(home))["projects"]}["legacy"]

    assert project["ident_from"] == {"mhk_identification_legacy.cli": {"database": "old_db", "user": "legacy"}}
    assert project["ident_from_other"] == ["mhk_identification_legacy.cli"]


def test_scan_mhk_home_says_what_happens_to_the_registered_names(tmp_path):
    """The registry often has an MHK project under its MHK folder: the plan says the entry is renamed."""
    from timelink.api.projects import register_project

    home = tmp_path / "mhk-home"
    (home / "sources" / "legacy" / "sources").mkdir(parents=True)
    register_project(home / "sources" / "legacy")  # the registry of the suite, in the test directory

    project = {p["name"]: p for p in scan_mhk_home(str(home))["projects"]}["legacy"]

    assert project["registry_plan"] == {
        "path": str((home / "sources" / "legacy").resolve()),
        "legacy_name": "mhk-legacy",
    }


def test_scan_mhk_home_requires_a_home():
    with pytest.raises(ValueError, match="does not exist"):
        scan_mhk_home("/no/such/mhk-home-anywhere")


def test_list_projects(mcp_setup):
    result = list_projects()
    assert result["root"] == mcp_setup["home"]
    projects = {p["name"]: p for p in result["projects"]}
    assert set(projects) == {mcp_setup["project"]}
    project = projects[mcp_setup["project"]]
    assert project["has_database"] is True
    assert [d["name"] for d in project["databases"]] == [mcp_setup["db_name"]]
    assert project["inside"] is None
    assert result["project_count"] == 1
    assert result["databases_without_project"] == 0


def test_list_projects_finds_databaseless_projects(tmp_path):
    """Projects are detected structurally, not from database files: a
    project with sources and structures but no imported database must
    be listed, together with nested subprojects and loose source
    collections; home infrastructure (``system``) is not a project.

    Needs no Kleio server — plain directories and empty sqlite files.
    """
    home = tmp_path / "home"
    for sub in (
        "sources/legacy/database",  # legacy-MHK project, no db file
        "sources/legacy/structures",
        "sources/legacy/sources",
        "sources/bare/sources",  # sources never imported, no database dir
        "sources/bare/identifications",
        "sources/legacy/sources/submod/database",  # git-submodule subproject
        "sources/legacy/sources/submod/structures",
        "sources/not-a-project/misc",  # plain directory
        "projects/alpha/database/sqlite",
        "system/database/sqlite",
    ):
        (home / sub).mkdir(parents=True)
    (home / "projects" / "alpha" / "database" / "sqlite" / "shared.sqlite").touch()
    (home / "system" / "database" / "sqlite" / "users.sqlite").touch()

    from timelink.mcp.context import get_context

    restore = get_context().settings
    configure(McpSettings(db_type="sqlite", home=str(home)))
    try:
        result = list_projects()
        projects = {p["name"]: p for p in result["projects"]}
        assert {"legacy", "bare", "submod", "alpha"} <= set(projects)
        assert "system" not in projects
        assert "not-a-project" not in projects
        assert "sources" not in projects  # the container itself

        legacy = projects["legacy"]
        assert legacy["has_database"] is True
        assert legacy["has_structures"] is True
        assert legacy["databases"] == []  # the gap: project exists, no db yet

        assert projects["bare"]["has_database"] is False
        assert projects["bare"]["databases"] == []

        assert projects["submod"]["inside"] == "sources/legacy"
        assert projects["legacy"]["inside"] is None

        alpha = projects["alpha"]
        assert [d["name"] for d in alpha["databases"]] == ["shared"]

        # the system users db belongs to no project
        assert result["databases_without_project"] == 1

        # every project annotation of list_databases is a listed project
        databases = list_databases()
        names = set(projects)
        assert all(d["project"] in names for d in databases["databases"] if d["project"] is not None)
        assert next(d for d in databases["databases"] if d["name"] == "users")["project"] is None
        assert next(d for d in databases["databases"] if d["name"] == "shared")["project"] == "alpha"
    finally:
        configure(restore)


def test_list_projects_single_project_home(tmp_path):
    """When the home root itself has the project layout, it is listed
    as the (only) project, marked ``is_home``."""
    home = tmp_path / "solo"
    for sub in ("database/sqlite", "sources", "structures"):
        (home / sub).mkdir(parents=True)
    (home / "database" / "sqlite" / "one.sqlite").touch()

    from timelink.mcp.context import get_context

    restore = get_context().settings
    configure(McpSettings(db_type="sqlite", home=str(home)))
    try:
        result = list_projects()
        assert result["project_count"] == 1
        project = result["projects"][0]
        assert project["is_home"] is True
        assert project["name"] == home.name
        assert [d["name"] for d in project["databases"]] == ["one"]
        # annotation agrees: the db belongs to the home project
        entry = next(d for d in list_databases()["databases"] if d["name"] == "one")
        assert entry["project"] == home.name
    finally:
        configure(restore)


def test_list_databases(mcp_setup):
    result = list_databases()
    names = [d["name"] for d in result["databases"]]
    assert mcp_setup["db_name"] in names
    assert result["default_db_type"] == "sqlite"
    entry = next(d for d in result["databases"] if d["name"] == mcp_setup["db_name"])
    assert entry["db_type"] == "sqlite"
    assert entry["project"] == mcp_setup["project"]
    assert entry["path"].endswith(".sqlite")
    assert result["sqlite_root"] == mcp_setup["home"]


def test_get_unknown_database_fails_loudly(mcp_setup):
    with pytest.raises(ValueError, match="not found"):
        db_info("no_such_database")


def test_db_info(mcp_setup):
    info = db_info(mcp_setup["db_name"])
    assert info["database"] == mcp_setup["db_name"]
    persons = next(t for t in info["tables"] if t["name"] == "persons")
    assert persons["rows"] > 0
    assert "person" in info["entity_classes"]
    assert "nrelations" in info["views"]


def test_db_schema_mapping(mcp_setup):
    schema = db_schema(mcp_setup["db_name"])
    mapping = {m["group"]: m for m in schema["group_model_mapping"]}
    # groups are Kleio groups (e.g. n, bap, ls) mapping to ORM models
    assert any(m["model"] == "Person" and m["table"] == "persons" for m in mapping.values())


def test_db_schema_describes_model(mcp_setup):
    schema = db_schema(mcp_setup["db_name"], model_or_table="person")
    names = [c["name"] for c in schema["columns"]]
    assert "name" in names


def test_db_schema_unknown_target_lists_available(mcp_setup):
    with pytest.raises(ValueError, match="not a known entity class"):
        db_schema(mcp_setup["db_name"], model_or_table="nope")


# -------------------------------------------------------------- attributes


def test_attribute_types(mcp_setup):
    """The discovery step before attribute_values: which types exist."""
    result = attribute_types(mcp_setup["db_name"])
    assert result["row_count"] > 0
    types = {row["the_type"] for row in result["rows"]}
    assert "residencia" in types
    row = next(r for r in result["rows"] if r["the_type"] == "residencia")
    assert row["count"] > 0 and row["values"] > 0


def test_attribute_values(mcp_setup):
    result = attribute_values(mcp_setup["db_name"], the_type="residencia")
    assert result["row_count"] > 0
    assert result["total_count"] >= result["row_count"]
    assert isinstance(result["rows"][0]["value"], str)


def test_attribute_values_unknown_type_is_empty(mcp_setup):
    """An unknown type yields a clean empty page, not a phantom null row."""
    result = attribute_values(mcp_setup["db_name"], the_type="no-such-type")
    assert result["rows"] == []
    assert result["row_count"] == 0
    assert result["total_count"] == 0


def test_attribute_values_paging(mcp_setup):
    full = attribute_values(mcp_setup["db_name"], the_type="residencia")
    page = attribute_values(mcp_setup["db_name"], the_type="residencia", row_limit=2)
    assert page["row_count"] <= 2
    if full["total_count"] > 2:
        assert page["truncated"] is True
        assert page["next_offset"] == 2
        page2 = attribute_values(mcp_setup["db_name"], the_type="residencia", row_limit=2, offset=2)
        assert page2["rows"][0] != page["rows"][0]


def test_find_entities_by_attribute(mcp_setup):
    result = find_entities_by_attribute(mcp_setup["db_name"], the_type="residencia", the_value="alencarce%")
    assert result["row_count"] > 0
    row = result["rows"][0]
    assert row["id"]
    assert "residencia" in row  # the attribute value column
    assert any(r.get("name") for r in result["rows"])


def test_find_entities_by_attribute_dates(mcp_setup):
    result = find_entities_by_attribute(mcp_setup["db_name"], the_type="residencia", dates_in=["16850101", "16851231"])
    assert result["total_count"] > 0


def test_find_persons_by_name(mcp_setup):
    exact = find_persons_by_name(mcp_setup["db_name"], name="%matias%")
    assert exact["row_count"] > 0
    similar = find_persons_by_name(mcp_setup["db_name"], name="matias carvalho", similar=True)
    assert similar["row_count"] > 0


def test_entity_attributes(mcp_setup):
    search = find_entities_by_attribute(mcp_setup["db_name"], the_type="residencia")
    eid = search["rows"][0]["id"]
    result = entity_attributes(mcp_setup["db_name"], ids=[eid])
    assert result["row_count"] > 0
    types = {r["the_type"] for r in result["rows"]}
    assert "residencia" in types


def test_entity_details(mcp_setup):
    search = find_entities_by_attribute(mcp_setup["db_name"], the_type="residencia")
    eid = search["rows"][0]["id"]
    result = entity_details(mcp_setup["db_name"], ids=[eid])
    detail = result["details"][0]
    assert detail["id"] == eid
    assert detail["entity_class"] == "person"
    assert eid in detail["text"]  # kleio rendering contains the id

    # format="markdown" falls back to kleio when the class has no renderer
    as_markdown = entity_details(mcp_setup["db_name"], ids=[eid], format="markdown")
    assert as_markdown["details"][0]["text"] == detail["text"]

    # while Attribute renders its own markdown (regression: the method was
    # misnamed to_markdownn, invisible to the hasattr check)
    from timelink.api.models.attribute import Attribute

    db = get_context().databases.get(mcp_setup["db_name"])
    with db.session() as session:
        attribute_id = session.query(Attribute.id).filter(Attribute.entity == eid).first()[0]
    rendered = entity_details(mcp_setup["db_name"], ids=[attribute_id], format="markdown")
    assert "**Type:**" in rendered["details"][0]["text"]


def test_entity_details_rejects_too_many_ids(mcp_setup):
    with pytest.raises(ValueError, match="between 1 and 5"):
        entity_details(mcp_setup["db_name"], ids=[str(i) for i in range(6)])


# --------------------------------------------------------------- relations


def test_find_relations(mcp_setup):
    result = find_relations(mcp_setup["db_name"], row_limit=5)
    assert result["row_count"] > 0
    row = result["rows"][0]
    for key in (
        "relation_id",
        "origin_id",
        "origin_name",
        "destination_id",
        "destination_name",
        "relation_type",
    ):
        assert key in row


def test_find_relations_by_type_and_dates(mcp_setup):
    # SQL-paged results have no total_count; a wide-open date filter must
    # not lose rows relative to the unfiltered query at the same page size
    wide = find_relations(mcp_setup["db_name"], relation_type="%", dates_in=["00000000", "99999999"])
    plain = find_relations(mcp_setup["db_name"])
    assert wide["row_count"] == plain["row_count"]
    assert wide["truncated"] == plain["truncated"]


def test_entity_relations(mcp_setup):
    someone = find_relations(mcp_setup["db_name"], row_limit=1)["rows"][0]["origin_id"]
    result = entity_relations(mcp_setup["db_name"], id=someone)
    assert result["row_count"] > 0
    directions = {r["direction"] for r in result["rows"]}
    assert directions <= {"in", "out"}
    assert all(r["other_id"] != someone for r in result["rows"])
    outgoing = entity_relations(mcp_setup["db_name"], id=someone, direction="out")
    assert all(r["direction"] == "out" for r in outgoing["rows"])


def test_entity_relations_bad_direction(mcp_setup):
    with pytest.raises(ValueError, match="direction"):
        entity_relations(mcp_setup["db_name"], id="x", direction="sideways")


# ------------------------------------------------------- identity and linking
# The reference database carries the identity assertions of dehergne-a.cli:
# two mesmo_que whose target is in the file (they make two real entities)
# and three xmesmo_que whose target lives in another file (they make none).


def _reference_real_entities(mcp_setup):
    """The real entities of the reference database, by description."""
    result = find_real_entities(mcp_setup["db_name"])
    assert result["row_count"] == 2 and result["truncated"] is False
    return {row["description"]: row for row in result["rows"]}


def test_find_real_entities(mcp_setup):
    db_name = mcp_setup["db_name"]
    abreu = _reference_real_entities(mcp_setup)["António de Abreu"]
    assert abreu["user"] == "user"
    assert abreu["status"] == "SOURCE"
    assert abreu["n_occurrences"] == 2
    assert abreu["rid"].startswith("rp")  # generated by same_as: r + class initial + digits

    assert find_real_entities(db_name, user="user")["row_count"] == 2
    assert find_real_entities(db_name, user="nobody")["row_count"] == 0
    assert find_real_entities(db_name, status="source")["row_count"] == 2  # case-insensitive
    assert find_real_entities(db_name, status="MANUAL")["row_count"] == 0
    assert find_real_entities(db_name, description_like="%arnedo%")["row_count"] == 1
    assert find_real_entities(db_name, min_occurrences=3)["row_count"] == 0

    page = find_real_entities(db_name, row_limit=1)
    assert page["row_count"] == 1 and page["truncated"] is True and page["next_offset"] == 1
    assert find_real_entities(db_name, row_limit=1, offset=1)["row_count"] == 1

    with pytest.raises(ValueError, match="status must be one of"):
        find_real_entities(db_name, status="VALID")


def test_entity_identity(mcp_setup):
    db_name = mcp_setup["db_name"]
    rid = _reference_real_entities(mcp_setup)["António de Abreu"]["rid"]
    result = entity_identity(db_name, ids=["deh-joao-alberto-ref1", rid, "no-such-id", "deh-luis-de-almeida-ref2"])
    by_id = {item["id"]: item for item in result["results"]}

    # an occurrence: its real entity per user, and the assertion behind it
    occurrence = by_id["deh-joao-alberto-ref1"]
    assert occurrence["kind"] == "occurrence"
    assert occurrence["entity_class"] == "person"
    assert occurrence["name"] == "António de Abreu"
    assert [link["rid"] for link in occurrence["real_entities"]] == [rid]
    link = occurrence["real_entities"][0]
    assert link["user"] == "user" and link["status"] == "SOURCE"
    assert link["rule"] == "same_as('dehergne-a.cli')"
    assert link["source"] == "dehergne-a"
    assertion = occurrence["identification_relations"][0]
    assert assertion["direction"] == "out"
    assert assertion["destination"] == "deh-antonio-de-abreu"  # an occurrence id, not the rid
    assert assertion["destination_exists"] is True

    # a rid: the occurrences it groups
    real = by_id[rid]
    assert real["kind"] == "real_entity"
    assert real["user"] == "user" and real["status"] == "SOURCE"
    assert real["n_occurrences"] == 2
    assert {occ["entity"] for occ in real["occurrences"]} == {"deh-joao-alberto-ref1", "deh-antonio-de-abreu"}
    assert all(occ["occurrence_exists"] and occ["name"] == "António de Abreu" for occ in real["occurrences"])

    # an assertion whose target was never imported here: no link, said
    # explicitly; the relation waits for the target and names it
    dangling = by_id["deh-luis-de-almeida-ref2"]
    assert dangling["real_entities"] == []
    assertion = dangling["identification_relations"][0]
    assert assertion["destination"] is None
    assert assertion["destination_exists"] is False
    assert assertion["pending_target"] == "deh-belchior-miguel-carneiro-leitao"
    # an assertion whose target is here has nothing to wait for
    assert by_id["deh-joao-alberto-ref1"]["identification_relations"][0]["pending_target"] is None

    assert by_id["no-such-id"] == {"id": "no-such-id", "error": "entity not found"}


def test_entity_identity_user_filter_and_limits(mcp_setup):
    db_name = mcp_setup["db_name"]
    # a user with no identifications hides the real entity of an occurrence;
    # the assertion itself is still reported
    filtered = entity_identity(db_name, ids=["deh-joao-alberto-ref1"], user="nobody")["results"][0]
    assert filtered["real_entities"] == []
    assert filtered["identification_relations"][0]["destination"] == "deh-antonio-de-abreu"
    with pytest.raises(ValueError, match="between 1 and 20"):
        entity_identity(db_name, ids=[])
    with pytest.raises(ValueError, match="between 1 and 20"):
        entity_identity(db_name, ids=[f"id{i}" for i in range(21)])


def test_db_info_identity(mcp_setup):
    info = db_info(mcp_setup["db_name"])
    identity = info["identity"]
    assert identity["real_entities"] == 2
    assert identity["real_entities_by_user"] == {"user": 2}
    assert identity["real_entities_without_occurrences"] == 0
    assert identity["links"] == 4
    assert identity["links_by_status"] == {"SOURCE": 4}
    assert identity["linked_occurrences"] == 4
    assert identity["identification_relations"] == 5
    assert identity["identification_missing_destination"] == 3
    assert "source occurrences, not people" in info["note"]
    assert "2 real entities" in info["note"]
    assert "3 of 5 identity assertions" in info["note"]


def test_empty_searches_say_why(mcp_setup):
    """An empty page carries a note naming what exists instead."""
    db_name = mcp_setup["db_name"]
    # a type that does not exist: the closest existing types
    wrong_type = find_entities_by_attribute(db_name, the_type="residenc")
    assert wrong_type["rows"] == []
    assert "No attribute type 'residenc'" in wrong_type["note"]
    assert "'residencia'" in wrong_type["note"]
    values = attribute_values(db_name, the_type="no-such-type")
    assert "No attribute type 'no-such-type'" in values["note"]

    # an existing type with a value it does not have: its frequent values
    wrong_value = find_entities_by_attribute(db_name, the_type="residencia", the_value="lisboa")
    assert "Attribute type 'residencia' exists" in wrong_value["note"]
    assert "no value matches 'lisboa'" in wrong_value["note"]

    # a name nobody has
    assert "try similar=true" in find_persons_by_name(db_name, name="zznosuchzz")["note"]
    assert "try similar=true" not in find_persons_by_name(db_name, name="zznosuchzz", similar=True)["note"]

    # the real value is found, with and without wildcards: no note then
    assert find_entities_by_attribute(db_name, the_type="residencia", the_value="soure%")["row_count"] > 0
    assert "note" not in find_entities_by_attribute(db_name, the_type="residencia", the_value="soure%")
    # a page past the end is not explained as a miss
    assert "note" not in attribute_values(db_name, the_type="residencia", offset=10_000)


def test_relation_tools_say_what_they_leave_out(mcp_setup):
    """Participation in acts is not in the nrelations view; an empty result
    says so instead of leaving the agent with nothing."""
    db_name = mcp_setup["db_name"]
    hidden = find_relations(db_name, relation_type="function-in-act")
    assert hidden["rows"] == []
    assert "relations match in the database but none is returned by this tool" in hidden["note"]
    assert "act_participants" in hidden["note"] and "entity_acts" in hidden["note"]

    act = entity_relations(db_name, id="b1685.1", direction="in")
    assert act["rows"] == []
    assert "relation(s) that this tool does not show" in act["note"]
    assert "function-in-act" in act["note"]

    assert "not found in this database" in entity_relations(db_name, id="no-such-id")["note"]

    # a relation between named entities is still found: no note then
    found = find_relations(db_name, relation_type="parentesco")
    assert found["row_count"] > 0
    assert "note" not in found


# ------------------------------------------------------ acts and provenance
# b1685.cli is a baptism register: act b1685.1 (bap, 8 July 1685, manuel
# cordeiro) contains maria (n), her father, mother, godfather and godmother.


def test_entity_acts(mcp_setup):
    db_name = mcp_setup["db_name"]
    result = entity_acts(db_name, id="b1685.1-per1-per2")  # the father
    assert result["entity"] == {
        "id": "b1685.1-per1-per2",
        "entity_class": "person",
        "groupname": "pai",
        "name": "manuel madeira",
    }
    assert result["row_count"] == 1
    row = result["rows"][0]
    assert row["act_id"] == "b1685.1"
    assert row["role"] == "pai"
    assert row["relation_date"] == "16850708"
    assert row["act_type"] == "bap"
    assert row["act_date"] == "16850708"
    assert row["act_loc"] == "manuel cordeiro"
    assert row["act_class"] == "act"
    assert row["act_source"] == "b1685"
    # a page past the end is empty without being called a miss
    beyond = entity_acts(db_name, id="b1685.1-per1-per2", row_limit=1, offset=1)
    assert beyond["rows"] == [] and "note" not in beyond


def test_entity_acts_notes(mcp_setup):
    db_name = mcp_setup["db_name"]
    assert "not found in this database" in entity_acts(db_name, id="no-such-id")["note"]
    # the act itself: pointed to the other tool
    note = entity_acts(db_name, id="b1685.1")["note"]
    assert "is an act" in note
    assert "act_participants(id='b1685.1')" in note
    # an entity that is in no act
    assert "takes part in no act" in entity_acts(db_name, id="b1685")["note"]


def test_act_participants(mcp_setup):
    db_name = mcp_setup["db_name"]
    result = act_participants(db_name, id="b1685.1")
    act = result["act"]
    assert act["id"] == "b1685.1"
    assert act["entity_class"] == "act"
    assert act["the_type"] == "bap"
    assert act["the_date"] == "16850708"
    assert act["loc"] == "manuel cordeiro"
    # every participant with its role, in the order of the source
    assert [(row["role"], row["entity"]) for row in result["rows"]] == [
        ("n", "b1685.1-per1"),
        ("pai", "b1685.1-per1-per2"),
        ("mae", "b1685.1-per1-per3"),
        ("pad", "b1685.1-per4"),
        ("mad", "b1685.1-per5"),
    ]
    father = result["rows"][1]
    assert father["name"] == "manuel madeira"
    assert father["entity_class"] == "person"
    assert father["groupname"] == "pai"
    assert father["the_source"] == "b1685"
    assert father["the_line"] == 9
    # the role filter is an SQL LIKE pattern
    roles = act_participants(db_name, id="b1685.1", role="pa%")
    assert [row["role"] for row in roles["rows"]] == ["pai", "pad"]


def test_act_participants_notes(mcp_setup):
    db_name = mcp_setup["db_name"]
    assert "not found in this database" in act_participants(db_name, id="no-such-id")["note"]
    # a person: pointed to the other tool
    note = act_participants(db_name, id="b1685.1-per1")["note"]
    assert "is a person, not an act" in note
    assert "entity_acts(id='b1685.1-per1')" in note
    assert "has a role like 'zzz'" in act_participants(db_name, id="b1685.1", role="zzz")["note"]


def test_entity_source(mcp_setup):
    db_name = mcp_setup["db_name"]
    rid = _reference_real_entities(mcp_setup)["António de Abreu"]["rid"]
    ids = ["b1685.1-per1-per2", "b1685.1", "b1685", rid, "no-such-id"]
    result = entity_source(db_name, ids=ids)
    assert [item["id"] for item in result["results"]] == ids
    by_id = {item["id"]: item for item in result["results"]}

    # an occurrence: its source, its place in the transcription
    father = by_id["b1685.1-per1-per2"]
    assert father["the_source"] == "b1685"
    assert father["the_line"] == 9
    assert father["inside"] == "b1685.1-per1"
    assert father["source"]["id"] == "b1685"
    assert father["source"]["the_type"] == "reg paroquiais"
    assert father["source"]["loc"] == "fol. 30-34"
    assert father["source"]["kleiofile"].endswith("b1685.cli")
    # this source does not nest: the path is the source alone
    assert [entry["id"] for entry in father["source_path"]] == ["b1685"]

    # the act comes from the same source; the source is a source
    assert by_id["b1685.1"]["source"]["id"] == "b1685"
    assert by_id["b1685"]["entity_class"] == "source"

    # a real entity is not extracted from a source
    assert by_id[rid]["source"] is None
    assert "No source" in by_id[rid]["note"]

    assert by_id["no-such-id"] == {"id": "no-such-id", "error": "entity not found"}
    with pytest.raises(ValueError, match="between 1 and 20"):
        entity_source(db_name, ids=[f"id{i}" for i in range(21)])


# ------------------------------------------------------- sources / updates


def test_kleio_server_info(mcp_setup):
    info = kleio_server_info()
    assert info["attached"] is True
    assert info["url"].startswith("http")
    assert "token" not in str(info)


def test_get_import_status(mcp_setup):
    # explicit path: the fixture database lives in a synthetic project the
    # Kleio server does not serve, so point at the reference sources
    result = get_import_status(mcp_setup["db_name"], path=TEST_SOURCES)
    assert result["count"] > 0
    statuses = {f["import_status"] for f in result["files"]}
    # the fixture imports everything; the reference set itself contains a
    # file that imports with errors, so I (imported) and possibly E are set
    assert "I" in statuses
    assert statuses <= {"I", "E", "W"}
    imported = get_import_status(mcp_setup["db_name"], path=TEST_SOURCES, status="I")
    assert imported["count"] > 0


def test_update_pipeline_with_nothing_stale(mcp_setup):
    # everything was translated and imported by the fixture: the pipeline
    # must run through cleanly without re-doing work
    translated = translate_sources(mcp_setup["db_name"], path=TEST_SOURCES)
    assert translated["count"] == 0
    assert translated["source_path"] == TEST_SOURCES

    waited = wait_for_translations(mcp_setup["db_name"])
    assert waited["still_pending"] == []
    assert "note" in waited  # nothing was requested

    imported = import_from_sources(mcp_setup["db_name"], path=TEST_SOURCES)
    assert imported["counts"]["candidates"] > 0
    assert imported["counts"]["imported"] == 0
    assert imported["skipped"] == []


def test_get_translation_report(mcp_setup):
    files = get_import_status(mcp_setup["db_name"], path=TEST_SOURCES)["files"]
    with_report = next(f for f in files if f["rpt_url"])
    result = get_translation_report(mcp_setup["db_name"], with_report["path"])
    assert result["file"] == with_report["path"]
    assert result["report"]


def test_get_import_report(mcp_setup):
    files = get_import_status(mcp_setup["db_name"], path=TEST_SOURCES)["files"]
    result = get_import_report(mcp_setup["db_name"], files[0]["name"])
    assert isinstance(result["report"], str)


def test_default_path_scopes_to_database_project(kleio_server):
    """With no path argument, source tools default to the database's own
    project sources (``projects/<project>/sources``) in a multi-project
    home — not to the whole Kleio server."""
    from tests import KLEIO_HOME

    database = None
    sqlite_dir = KLEIO_HOME / "projects" / "test-project" / "database" / "sqlite"
    try:
        database = TimelinkDatabase("test-mcp-defaults", "sqlite", db_path=str(sqlite_dir), kleio_server=kleio_server)
        restore = get_context().settings
        configure(
            McpSettings(
                db_type="sqlite",
                home=str(KLEIO_HOME),
                kleio_url=kleio_server.get_url(),
                kleio_token=kleio_server.get_token(),
            )
        )
        try:
            status = get_import_status("test-mcp-defaults")
            assert status["count"] > 0
            assert all(f["path"].startswith("projects/test-project/") for f in status["files"])
            # fresh database: everything is new, nothing imported
            assert {f["import_status"] for f in status["files"]} == {"N"}
        finally:
            configure(restore)
    finally:
        if database is not None:
            with database.session() as session:
                database.drop_db(session=session)


# ------------------------------------------------------ server and paging


def test_max_rows_cap(mcp_setup):
    # reconfigure with a tiny cap; tools must clamp even a huge row_limit
    configure(
        McpSettings(
            db_type="sqlite",
            home=mcp_setup["home"],
            kleio_url=mcp_setup["kleio_url"],
            kleio_token=mcp_setup["kleio_token"],
            max_rows=2,
        )
    )
    try:
        result = attribute_values(mcp_setup["db_name"], the_type="residencia", row_limit=1000)
        assert result["row_count"] <= 2
        assert result["truncated"] is True
    finally:
        configure(
            McpSettings(
                db_type="sqlite",
                home=mcp_setup["home"],
                kleio_url=mcp_setup["kleio_url"],
                kleio_token=mcp_setup["kleio_token"],
            )
        )


def test_server_registers_expected_tools():
    # registration needs no database; the context builds from env defaults
    reset_context()
    try:
        server = create_server()
        tools = asyncio.run(server.list_tools())
        assert {t.name for t in tools} == EXPECTED_TOOLS
    finally:
        reset_context()


def test_schema_resource_content():
    text = load_db_structure()
    assert "Timelink database structure" in text


# ---------------------------------------------------------------------- guide
# Needs no Kleio server: the guide is packaged with the server.


def test_guide_topics_load():
    """Every topic is a non-empty text, and the overview is what the
    server sends as instructions (one source, two transports)."""
    for topic in topic_names():
        text = timelink_guide(topic)
        assert text.startswith("# "), topic
        assert len(text) > 500, topic
    assert timelink_guide() == INSTRUCTIONS == timelink_guide("overview")
    assert timelink_guide("schema") == timelink_guide("structure") == load_db_structure()
    # the instructions stay short enough to sit in every session
    assert len(INSTRUCTIONS) < 4000


def test_guide_says_what_the_data_means():
    """The rules an agent needs before its first call are in the overview;
    the reference corrects the identity description of the old draft."""
    overview = timelink_guide("overview")
    assert "source occurrence, not a person" in overview
    assert "timelink_guide(topic=" in overview
    # the tools for the meta-relations are named where an agent looks first
    for tool in ("entity_acts", "act_participants", "entity_source", "entity_identity"):
        assert tool in overview
    # the date rule says what a dates_in filter cannot do
    assert ">1755" in overview and "silently misses" in overview
    structure = timelink_guide("structure")
    assert "never a real-entity id" in structure
    assert "valid`/`invalid`/`possible`" not in structure
    assert "AUTOMATIC" in structure and "blinks" in structure
    assert "silently misses every qualified one" in structure
    linking = timelink_guide("linking")
    assert "destination_exists" in linking
    # a same_as waiting for an occurrence of a source not imported yet
    assert "pending_target" in linking
    assert "import order" in linking
    strategies = timelink_guide("strategies")
    assert "relation tools do not return them" in strategies
    assert 'act_participants(database, id="b1685.1")' in strategies
    assert "entity_source(database, ids=[...])" in strategies
    assert "did not complete" in strategies


def test_guide_unknown_topic_lists_topics():
    with pytest.raises(ValueError, match="unknown guide topic 'nope'.*overview.*linking"):
        timelink_guide("nope")


def test_guide_resources_listed():
    """Every topic is a static resource (no template to expand), and the
    schema template kept for compatibility still exists."""
    restore = get_context().settings  # leave the context as found
    try:
        server = create_server()
        resources = asyncio.run(server.list_resources())
        templates = asyncio.run(server.list_resource_templates())
        contents = asyncio.run(server.read_resource("timelink://guide/linking"))
    finally:
        configure(restore)
    assert {str(resource.uri) for resource in resources} == {f"timelink://guide/{topic}" for topic in topic_names()}
    assert any(template.uri_template == "timelink://schema/{database}" for template in templates)
    assert contents[0].content == timelink_guide("linking")


# ---------------------------------------------------------------------- hints


def test_closest_ignores_case_and_prefers_substrings():
    types = ["residencia", "Residencia@x", "grau", "local-residencia", "jesuita-entrada"]
    # a misspelling: the closest spelling first, never an unrelated type
    near = closest(types, "residncia")
    assert near[0] == "residencia"
    assert "grau" not in near and "jesuita-entrada" not in near
    # the text itself: every type containing it, in file order
    assert closest(types, "RESIDENCIA", n=10) == ["residencia", "Residencia@x", "local-residencia"]
    assert closest(types, "zzzzzz") == []


def test_empty_page_carries_a_note_only_when_given():
    assert "note" not in empty_page()
    assert empty_page("nothing here")["note"] == "nothing here"
    assert empty_page()["total_count"] == 0


def test_db_info_identity_on_empty_database(tmp_path):
    """A fresh database reports an all-zero identity block and says so.

    Needs no Kleio server — an empty database created through the library.
    """
    home = tmp_path / "home"
    TimelinkDatabase("empty", "sqlite", db_path=str(home / "projects" / "alpha" / "database" / "sqlite"))
    restore = get_context().settings
    configure(McpSettings(db_type="sqlite", home=str(home)))
    try:
        info = db_info("alpha/empty")
    finally:
        configure(restore)
    identity = info["identity"]
    assert identity["real_entities"] == 0
    assert identity["real_entities_by_user"] == {}
    assert identity["links_by_status"] == {}
    assert identity["identification_relations"] == 0
    assert identity["identification_missing_destination"] == 0
    assert "source occurrences" in info["note"]
    assert "nothing identified" in info["note"]


def test_tool_errors_surface_guidance(mcp_setup):
    """The registration wrapper converts exceptions to ToolError so the
    guidance text (candidates, available names) reaches MCP clients on
    both mcp 1.x and 2.x."""
    from timelink.mcp.errors import ToolError, tool_errors

    def raises_value_error():
        raise ValueError("ambiguous: alpha/shared, beta/shared")

    with pytest.raises(ToolError, match="ambiguous: alpha/shared, beta/shared"):
        tool_errors(raises_value_error)()

    with pytest.raises(ToolError, match="not found"):
        tool_errors(db_info)("no_such_database")

    def crashes():
        return 1 / 0

    with pytest.raises(ToolError, match="ZeroDivisionError"):
        tool_errors(crashes)()


def test_settings_from_env():
    settings = McpSettings.from_env(
        {
            "TIMELINK_MCP_DB_TYPE": "postgres",
            "TIMELINK_MCP_MAX_ROWS": "10",
            "TIMELINK_MCP_HOME": "/tmp/home",
        }
    )
    assert settings.db_type == "postgres"
    assert settings.max_rows == 10
    assert settings.resolved_home() == Path("/tmp/home")
    # the sqlite search root defaults to the home and can be overridden
    assert settings.resolved_sqlite_root() == Path("/tmp/home")
    assert McpSettings.from_env(
        {"TIMELINK_MCP_HOME": "/tmp/home", "TIMELINK_MCP_SQLITE_ROOT": "/tmp/elsewhere"}
    ).resolved_sqlite_root() == Path("/tmp/elsewhere")
    # with nothing configured, both fall back to ~/.timelink
    assert McpSettings.from_env({}).resolved_sqlite_root() == McpSettings.from_env({}).resolved_home()

    with pytest.raises(ValueError, match="db_type"):
        McpSettings.from_env({"TIMELINK_MCP_DB_TYPE": "mysql"})


# --------------------------------------------------- multiproject layouts


def test_multiproject_name_collisions(tmp_path):
    """Two projects with the same database name: annotate, disambiguate.

    Needs no Kleio server — empty databases created directly through the
    library, as the test_010 fixtures do.
    """
    home = tmp_path / "home"
    for project in ("alpha", "beta"):
        sqlite_dir = home / "projects" / project / "database" / "sqlite"
        TimelinkDatabase("shared", "sqlite", db_path=str(sqlite_dir))
    system_dir = home / "system" / "database" / "sqlite"
    TimelinkDatabase("users", "sqlite", db_path=str(system_dir))

    from timelink.mcp.context import get_context

    restore = get_context().settings
    configure(McpSettings(db_type="sqlite", home=str(home)))
    try:
        result = list_databases()
        by_project = {d["project"]: d for d in result["databases"]}
        assert set(by_project) == {"alpha", "beta", None}
        assert all(d["name"] == "shared" for p, d in by_project.items() if p in ("alpha", "beta"))

        # bare ambiguous name fails with both candidates listed
        with pytest.raises(ValueError, match="ambiguous.*alpha/shared.*beta/shared"):
            db_info("shared")

        # qualified project/name connects to the right file
        alpha = db_info("alpha/shared")
        assert alpha["db_type"] == "sqlite"
        assert any(t["name"] == "persons" for t in alpha["tables"])
        beta_path = home / "projects" / "beta" / "database" / "sqlite" / "shared.sqlite"
        assert beta_path.is_file()
        # relative and absolute path forms also connect
        db_info("projects/beta/database/sqlite/shared.sqlite")
        db_info(str(beta_path))
        # unambiguous name connects directly
        db_info("users")
    finally:
        configure(restore)


# ------------------------------------------------------- project registry


def test_registry_scattered_projects(tmp_path):
    """Registered projects outside the home join discovery and resolution.

    Needs no Kleio server — empty databases created directly through the
    library, as the test_010 fixtures do.
    """
    from timelink.api.projects import register_project, registered_projects, unregister_project
    from timelink.mcp.context import get_context

    home = tmp_path / "home"
    TimelinkDatabase("shared", "sqlite", db_path=str(home / "projects" / "alpha" / "database" / "sqlite"))
    # a project living outside the home, anywhere on the machine
    scattered = tmp_path / "elsewhere" / "dehergne-repertoire"
    TimelinkDatabase("dehergne", "sqlite", db_path=str(scattered / "database" / "sqlite"))
    registry = tmp_path / "projects.json"

    register_project(scattered, registry_path=registry)
    assert [e["name"] for e in registered_projects(registry)] == ["dehergne-repertoire"]

    restore = get_context().settings
    configure(McpSettings(db_type="sqlite", home=str(home), registry=str(registry)))
    try:
        # discovery: home project plus the registered one, with source
        projects = {p["name"]: p for p in list_projects()["projects"]}
        assert set(projects) == {"alpha", "dehergne-repertoire"}
        assert projects["alpha"]["source"] == "home"
        assert projects["dehergne-repertoire"]["source"] == "registry"
        assert [d["name"] for d in projects["dehergne-repertoire"]["databases"]] == ["dehergne"]

        # databases: the registered project's db joins, annotated with its name
        entries = {(d["name"], d["project"]) for d in list_databases()["databases"]}
        assert ("dehergne", "dehergne-repertoire") in entries
        assert ("shared", "alpha") in entries

        # the registered project/name form connects and queries
        info = db_info("dehergne-repertoire/dehergne")
        assert any(t["name"] == "persons" for t in info["tables"])

        # same database name in home and registry: bare name is ambiguous
        # with both qualified candidates listed
        TimelinkDatabase("dehergne", "sqlite", db_path=str(home / "projects" / "beta" / "database" / "sqlite"))
        try:
            db_info("dehergne")
            raise AssertionError("bare name should be ambiguous")
        except ValueError as exc:
            assert "ambiguous" in str(exc)
            assert "beta/dehergne" in str(exc)
            assert "dehergne-repertoire/dehergne" in str(exc)
    finally:
        configure(restore)

    # unregister removes the project from discovery and resolution
    configure(McpSettings(db_type="sqlite", home=str(home), registry=str(registry)))
    try:
        removed = unregister_project("dehergne-repertoire", registry_path=registry)
        assert removed is not None
        assert all(d["project"] != "dehergne-repertoire" for d in list_databases()["databases"])
    finally:
        configure(restore)


def test_registry_validation_and_guards(tmp_path, monkeypatch):
    from timelink.api.projects import maybe_register_project, register_project

    registry = tmp_path / "projects.json"
    not_a_project = tmp_path / "plain"
    not_a_project.mkdir()
    with pytest.raises(ValueError, match="not a timelink project"):
        register_project(not_a_project, registry_path=registry)

    first = tmp_path / "first-project"
    (first / "sources").mkdir(parents=True)
    register_project(first, registry_path=registry)
    second = tmp_path / "second-project"
    (second / "sources").mkdir(parents=True)
    with pytest.raises(ValueError, match="already registered"):
        register_project(second, name="first-project", registry_path=registry)
    # re-registering the same path under a new name does not duplicate
    entry = register_project(first, name="renamed", registry_path=registry)
    assert entry["name"] == "renamed"

    # auto-registration guards: temp dirs and fixture homes are skipped.
    # tempfile.gettempdir() is pinned to a directory we control so the
    # test is hermetic: on CI the pytest tmp_path itself lives under the
    # system temp dir, which would trigger the guard for every fixture.
    import tempfile

    system_tmp = tmp_path / "system-tmp"
    system_tmp.mkdir()
    monkeypatch.setattr(tempfile, "gettempdir", lambda: str(system_tmp))
    throwaway = system_tmp / "thrown-away"
    (throwaway / "sources").mkdir(parents=True)
    assert maybe_register_project(throwaway, registry_path=registry) is None

    fixture_home = tmp_path / "somewhere" / "timelink-home" / "proj"
    (fixture_home / "sources").mkdir(parents=True)
    assert maybe_register_project(fixture_home, registry_path=registry) is None
    monkeypatch.setenv("TIMELINK_AUTO_REGISTER", "0")
    assert maybe_register_project(first, registry_path=registry) is None
    monkeypatch.delenv("TIMELINK_AUTO_REGISTER")
    # a real project outside those guards is auto-registered silently
    real = tmp_path / "real-project"
    (real / "database").mkdir(parents=True)
    assert maybe_register_project(real, registry_path=registry) is not None
