"""An import keeps what the elements of an export are, whatever classes are alive.

The importer gives each element of an export its class through the name of the
element. Classes are made on the fly for elements nobody declares (by another
group, by another import) and live until the garbage collector runs. With one
alive that has the name of an element of the export and extends nothing, the
element stopped answering to its class and its value was lost: the name of a
person (``nome`` of class ``name``), a sex (``sexo`` of class ``sex``), the type
of an attribute (``tipo`` of class ``type``).
"""

from pathlib import Path

from sqlalchemy import text

from tests import TEST_DIR
from timelink.api.database import TimelinkDatabase
from timelink.kleio.groups import KElement
from timelink.kleio.importer import import_from_xml

EXPORT = Path(TEST_DIR, "xml_data/test-atr-date.xml")
TEST_DB = "import_element_class"


def _classes_nobody_declares(*names):
    """Classes with these names, extending nothing but KElement, that win the lookup
    by name: also over the localized classes the tests of the groups leave alive,
    since of the classes with a name the one with the longer line of ancestors is
    the one found."""
    deepest = []
    for name in names:
        klass = KElement.extend(name)
        deepest.append(klass.extend(name).extend(name))
    return deepest


def test_an_import_keeps_the_classes_of_the_export():
    """nome, sexo, tipo keep their class with same-named classes alive"""
    deepest = _classes_nobody_declares("nome", "sexo", "tipo", "valor")  # noqa: F841
    database = TimelinkDatabase(TEST_DB, "sqlite", db_path=f"{TEST_DIR}/sqlite", drop_if_exists=True)
    try:
        with database.session() as session:
            import_from_xml(str(EXPORT), session=session, options={"return_stats": True, "mode": "TL"})
            person = session.execute(text("SELECT name, sex FROM persons WHERE id = 't140337'")).one()
            types = session.execute(
                text("SELECT the_type IS NULL, count(*) FROM attributes WHERE entity = 't140337' GROUP BY 1")
            ).all()
        assert tuple(person) == ("António Pinto Abadeço", "m")
        assert [tuple(row) for row in types] == [(0, 34)]
    finally:
        with database.session() as session:
            database.drop_db(session=session)
        database.engine.dispose()
