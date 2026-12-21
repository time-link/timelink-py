"""Helpers for tests that import Kleio translations into an empty database.

The translations are written here as the Kleio translator produces them, so
that the import runs without a Kleio server. ``dbsystem`` creates an empty
database for each test, on SQLite and on PostgreSQL.

Check tests.__init__.py for parameters

"""

from pathlib import Path
from time import sleep

from sqlalchemy import select

from tests import TEST_DIR
from timelink.api.database_postgres import get_postgres_container
from timelink.api.models.rentity import Link, REntity
from timelink.kleio.importer import import_from_xml
from timelink.kleio.schemas import KleioFile

# the empty_db fixture of conftest.py creates the databases on this name
db_path = Path(TEST_DIR, "sqlite")
TEST_DB = "kleio_import"

# to parametrize the empty_db fixture indirectly
test_set = [("sqlite", TEST_DB), ("postgres", TEST_DB)]

TARGETS = "ki-targets"
SAMEAS = "ki-sameas"

PERSONS = [
    ("ki-s1", "Same One"),
    ("ki-s2", "Same Two"),
    ("ki-s3", "Same Three"),
    ("ki-s4", "Same Four"),
    ("ki-s5", "Same Five"),
    ("ki-s6", "Same Six"),
]

# three real entities: {s1, s2}, {s3, t1} and {s5, s6}; s4 and t2 are not declared
DECLARATIONS = [
    ("ki-s1-rela1", "ki-s1", "ki-s2"),
    ("ki-s3-rela2", "ki-s3", "ki-t1"),
    ("ki-s5-rela3", "ki-s5", "ki-s6"),
]

TARGET_PERSONS = [("ki-t1", "Target One"), ("ki-t2", "Target Two")]

# rperson is not a built-in class: the register must define it, as the
# translations of identifications files do
RPERSON_CLASSES = """
<CLASS NAME="rentity" SUPER="entity" TABLE="rentities" GROUP="rentity">
     <ATTRIBUTE NAME="id" COLUMN="id" CLASS="id" TYPE="varchar" SIZE="64" PRECISION="0" PKEY="1" ></ATTRIBUTE>
     <ATTRIBUTE NAME="the_class" COLUMN="the_class" CLASS="the_class" TYPE="varchar" SIZE="32" PRECISION="0"
           PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="description" COLUMN="description" CLASS="name" TYPE="varchar" SIZE="128" PRECISION="0"
           PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="user" COLUMN="user" CLASS="user" TYPE="varchar" SIZE="64" PRECISION="0" PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="status" COLUMN="status" CLASS="status" TYPE="varchar" SIZE="64" PRECISION="0"
           PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="obs" COLUMN="obs" CLASS="obs" TYPE="varchar" SIZE="16654" PRECISION="0"
           PKEY="0" ></ATTRIBUTE>
</CLASS>
<CLASS NAME="rperson" SUPER="rentity" TABLE="rpersons" GROUP="rperson">
     <ATTRIBUTE NAME="id" COLUMN="id" CLASS="id" TYPE="varchar" SIZE="64" PRECISION="0" PKEY="1" ></ATTRIBUTE>
     <ATTRIBUTE NAME="seq" COLUMN="seq" CLASS="seq" TYPE="int" SIZE="10" PRECISION="0" PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="sname" COLUMN="sname" CLASS="name" TYPE="varchar" SIZE="128" PRECISION="0" PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="user" COLUMN="user" CLASS="user" TYPE="varchar" SIZE="64" PRECISION="0" PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="status" COLUMN="status" CLASS="status" TYPE="varchar" SIZE="1" PRECISION="0"
           PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="sex" COLUMN="sex" CLASS="sex" TYPE="varchar" SIZE="1" PRECISION="0" PKEY="0" ></ATTRIBUTE>
     <ATTRIBUTE NAME="obs" COLUMN="obs" CLASS="obs" TYPE="varchar" SIZE="16654" PRECISION="0"
           PKEY="0" ></ATTRIBUTE>
</CLASS>
"""


def wait_for_postgres_server():
    """Wait until the PostgreSQL container accepts connections over TCP.

    The postgres image answers pg_isready from a temporary start-up server
    that does not listen on TCP, so the server can still be initialising
    when it is reported as started; a database created meanwhile has no
    class mappings.
    """
    container = get_postgres_container()
    for _ in range(60):
        status, _ = container.exec_run("pg_isready -h localhost")
        if status == 0:
            return
        sleep(1)
    raise RuntimeError("The PostgreSQL server did not become ready")


def group(group_id, name, klass, order, level, line, inside, elements=()):
    """A GROUP element as the Kleio translator writes it"""
    elements = [
        ("line", "line", line),
        ("id", "id", group_id),
        ("groupname", "groupname", name),
        ("inside", "inside", inside),
        ("class", "class", klass),
        ("order", "order", order),
        ("level", "level", level),
    ] + list(elements)
    body = "".join(
        f'    <ELEMENT NAME="{element}" CLASS="{element_class}"><core>{value}</core></ELEMENT>\n'
        for element, element_class, value in elements
    )
    return (
        f'<GROUP ID="{group_id}" NAME="{name}" CLASS="{klass}" '
        f'ORDER="{order}" LEVEL="{level}" LINE="{line}">\n' + body + "</GROUP>\n"
    )


def kleio(source_id, body):
    return (
        "<?xml version='1.0'?>\n"
        f'<KLEIO STRUCTURE="sources.str" SOURCE="/kleio-home/sources/{source_id}.cli" '
        f'TRANSLATOR="gactoxml2.str" WHEN="2026-01-01 10:00:00" OBS="" SPACE="">\n'
        f"{body}</KLEIO>\n"
    )


def source_xml(source_id, persons, declarations=()):
    """A source with persons and, at the end, its same_as declarations"""
    body = group(source_id, "fonte", "source", 1, 1, 1, "root")
    for order, (person_id, name) in enumerate(persons, start=2):
        body += group(
            person_id,
            "n",
            "person",
            order,
            2,
            order,
            source_id,
            [("name", "name", name), ("sex", "sex", "m")],
        )
    for order, (relation_id, origin, destination) in enumerate(declarations, start=len(persons) + 2):
        body += (
            f'<RELATION ID="{relation_id}" ORG="{origin}" DEST="{destination}" '
            f'TYPE="META" VALUE="same_as"/>\n'
            + group(
                relation_id,
                "relation",
                "relation",
                order,
                2,
                order,
                source_id,
                [
                    ("type", "type", "identification"),
                    ("value", "value", "same as"),
                    ("destname", "destname", "n/a"),
                    ("origin", "origin", origin),
                    ("destination", "destination", destination),
                    ("id", "id", relation_id),
                    ("date", "date", "20200101"),
                ],
            )
        )
    return kleio(source_id, body)


def register_xml(register_id, user, real_persons):
    """An authority register: real persons with explicit ids and their occurrences

    real_persons is a list of (real entity id, description, occurrence ids)
    """
    body = group(
        register_id,
        "identifications",
        "aregister",
        1,
        1,
        1,
        "root",
        [
            ("name", "name", "Test register"),
            ("dbase", "dbase", "test"),
            ("user", "user", user),
            ("date", "date", "20260101"),
            ("mode", "mode", "backup"),
        ],
    )
    for order, (real_id, description, _) in enumerate(real_persons, start=2):
        body += group(
            real_id,
            "rperson",
            "rperson",
            order,
            2,
            order,
            register_id,
            [
                ("sname", "name", description),
                ("sex", "sex", "m"),
                ("status", "status", "N"),
                ("description", "name", description),
                ("user", "user", user),
                ("the_class", "the_class", "rperson"),
            ],
        )
    for real_id, _, occurrences in real_persons:
        for occurrence in occurrences:
            body += (
                f'<RELATION ID="{real_id}-{occurrence}" REGISTER="{register_id}" '
                f'USER="{user}" ORG="{occurrence}" DEST="{real_id}" '
                f'TYPE="META" VALUE="attach_to_rentity"/>\n'
            )
    return kleio(register_id, RPERSON_CLASSES + body)


def write_targets(directory, persons=TARGET_PERSONS) -> Path:
    """The source holding the targets of the same_as declared in other sources"""
    targets = directory / "ki-targets.xml"
    targets.write_text(source_xml(TARGETS, persons))
    return targets


def write_sources(directory, persons=PERSONS, declarations=DECLARATIONS) -> tuple[Path, Path]:
    """The source holding the targets of xsame_as and the source declaring them"""
    return write_targets(directory), write_sameas(directory, persons, declarations)


def write_sameas(directory, persons=PERSONS, declarations=DECLARATIONS) -> Path:
    """The source with the same_as declarations"""
    sameas = directory / "ki-sameas.xml"
    sameas.write_text(source_xml(SAMEAS, persons, declarations))
    return sameas


# the path of ki-sameas.cli as newKleioFile stores it for each kleio_home: a
# Kleio server reports the files relative to its kleio_home
SINGLE_PROJECT_HOME = "sources/ki-sameas.cli"
MULTI_PROJECT_HOME = "projects/dehergne/sources/ki-sameas.cli"
LOCAL_HOME = "/Users/jrc/mhk-home/sources/dehergne/sources/ki-sameas.cli"


def served_xml(stored_path, declarations=DECLARATIONS, persons=PERSONS):
    """The translation of ki-sameas.cli with the path of one kleio_home

    This is the same file reached through a Kleio server with another
    kleio_home, as in the note "importing same file with different kleio
    server serving different kleio_home".
    """
    served = stored_path if stored_path.startswith("/") else f"/kleio-home/{stored_path}"
    return source_xml(SAMEAS, persons, declarations).replace(
        f'SOURCE="/kleio-home/sources/{SAMEAS}.cli"', f'SOURCE="{served}"'
    )


def listed_by_server(stored_path, translated, name=None):
    """A file as the Kleio server of one kleio_home lists it"""
    return KleioFile(
        path=stored_path,
        name=name or stored_path.rsplit("/", 1)[-1],
        size=1,
        directory="",
        modified=translated,
        modified_iso=translated,
        modified_string="",
        qtime=translated,
        qtime_string="",
        source_url="",
        status="V",
        translated=translated,
    )


def import_xml(database, path) -> dict:
    with database.session() as session:
        return import_from_xml(path, session, options={"return_stats": True})


def links(database) -> list:
    """(user, rid, entity, status, rule, source, aregister) of every link"""
    statement = select(
        Link.user,
        Link.rid,
        Link.entity,
        Link.status,
        Link.rule,
        Link.source,
        Link.aregister,
    ).order_by(Link.user, Link.rid, Link.entity)
    with database.session() as session:
        return [tuple(row) for row in session.execute(statement)]


def identifications(all_links) -> set:
    """Which occurrence each user put in which real entity, with which status"""
    return {link[:4] for link in all_links}


def real_entity_of(database, occurrence, user="user") -> str:
    with database.session() as session:
        return session.query(Link.rid).filter(Link.entity == occurrence, Link.user == user).scalar()


def empty_real_entities(database) -> list:
    """Real entities that no occurrence is linked to"""
    with database.session() as session:
        linked = select(Link.rid).where(Link.rid == REntity.id).exists()
        return list(session.execute(select(REntity.id).where(~linked).order_by(REntity.id)).scalars())
