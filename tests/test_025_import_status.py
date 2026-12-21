"""A file whose import did not complete must be reported as needing import.

``KleioHandler.newKleioFile`` clears the imported date of a file while it is
being imported, so that a file whose import fails is imported again, and the
identifications that only a complete import restores are restored. The same
file has a row per path in ``kleiofiles`` when it is reached through Kleio
servers with different kleio_homes, and the import status is checked by
file name: the date must be cleared on all of its rows, or a failure through
a new path goes unnoticed.

Check tests/__init__.py for parameters

"""

from datetime import datetime, timezone
from pathlib import Path
from xml.sax import SAXParseException

import pytest
from sqlalchemy import select

from tests import skip_on_github_actions
from tests.kleio_import_helpers import (
    LOCAL_HOME,
    MULTI_PROJECT_HOME,
    SINGLE_PROJECT_HOME,
    import_xml,
    identifications,
    links,
    listed_by_server,
    served_xml,
    source_xml,
    test_set,
    write_targets,
)
from timelink.api.models.system import KleioImportedFile

# https://docs.pytest.org/en/latest/how-to/skipping.html
pytestmark = skip_on_github_actions

# a translation older than any import of the tests
TRANSLATED = datetime(2026, 3, 19, 22, 17, 10, tzinfo=timezone.utc)
# a translation newer than any import of the tests
RETRANSLATED = datetime(2100, 1, 1, tzinfo=timezone.utc)


def status(database, stored_path, match_path=False, translated=TRANSLATED) -> str:
    """Import status of a file as the Kleio server of one kleio_home lists it"""
    files = database.get_import_status([listed_by_server(stored_path, translated)], match_path=match_path)
    return files[0].import_status.value


def written(tmp_path, name, text) -> Path:
    """A translation as a file for the import"""
    path = tmp_path / name
    path.write_text(text)
    return path


def cut(text) -> str:
    """A translation that arrives incomplete, as when the connection to the server fails"""
    return text[: len(text) * 6 // 10]


def imported_dates(database, name) -> dict:
    """Imported date of each row of a file, by path"""
    statement = select(KleioImportedFile.path, KleioImportedFile.imported).where(KleioImportedFile.name == name)
    with database.session() as session:
        rows = session.execute(statement).all()
    return dict(rows)


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_failed_import_through_another_path_is_imported_again(empty_db, tmp_path):
    """The path is new to the database: no row of it exists to tell that its import did not complete"""
    import_xml(empty_db, write_targets(tmp_path))
    import_xml(empty_db, written(tmp_path, "single.xml", served_xml(SINGLE_PROJECT_HOME)))
    before = links(empty_db)

    with pytest.raises(SAXParseException):
        import_xml(empty_db, written(tmp_path, "cut.xml", cut(served_xml(MULTI_PROJECT_HOME))))
    assert len(links(empty_db)) < len(before), "the failed import must have lost links"

    # whichever way the file is checked, it needs to be imported
    assert status(empty_db, MULTI_PROJECT_HOME) == "N"
    assert status(empty_db, MULTI_PROJECT_HOME, match_path=True) == "N"
    # and so does the path by which it was imported before
    assert status(empty_db, SINGLE_PROJECT_HOME, match_path=True) == "N"

    stats = import_xml(empty_db, written(tmp_path, "multi.xml", served_xml(MULTI_PROJECT_HOME)))

    assert stats["nerrors"] == 0, stats["errors"]
    assert identifications(links(empty_db)) == identifications(before)
    assert status(empty_db, MULTI_PROJECT_HOME) == "I"


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_a_failed_import_through_the_known_path_is_imported_again(empty_db, tmp_path):
    import_xml(empty_db, write_targets(tmp_path))
    import_xml(empty_db, written(tmp_path, "single.xml", served_xml(SINGLE_PROJECT_HOME)))
    before = identifications(links(empty_db))

    with pytest.raises(SAXParseException):
        import_xml(empty_db, written(tmp_path, "cut.xml", cut(served_xml(SINGLE_PROJECT_HOME))))

    assert status(empty_db, SINGLE_PROJECT_HOME) == "N"
    assert status(empty_db, SINGLE_PROJECT_HOME, match_path=True) == "N"

    stats = import_xml(empty_db, written(tmp_path, "again.xml", served_xml(SINGLE_PROJECT_HOME)))

    assert stats["nerrors"] == 0, stats["errors"]
    assert identifications(links(empty_db)) == before


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_the_other_paths_keep_their_import_information(empty_db, tmp_path):
    import_xml(empty_db, write_targets(tmp_path))
    import_xml(empty_db, written(tmp_path, "single.xml", served_xml(SINGLE_PROJECT_HOME)))
    first_date = imported_dates(empty_db, "ki-sameas.cli")[SINGLE_PROJECT_HOME]

    stats = import_xml(empty_db, written(tmp_path, "multi.xml", served_xml(MULTI_PROJECT_HOME)))

    assert stats["nerrors"] == 0, stats["errors"]
    dates = imported_dates(empty_db, "ki-sameas.cli")
    assert set(dates) == {SINGLE_PROJECT_HOME, MULTI_PROJECT_HOME}
    assert dates[SINGLE_PROJECT_HOME] == first_date
    # every path is current
    assert status(empty_db, SINGLE_PROJECT_HOME, match_path=True) == "I"
    assert status(empty_db, MULTI_PROJECT_HOME, match_path=True) == "I"
    assert status(empty_db, MULTI_PROJECT_HOME) == "I"
    # and a new translation of any of them is a file to import again
    assert status(empty_db, LOCAL_HOME, translated=RETRANSLATED) == "U"


def imported_file(path, report, imported) -> KleioImportedFile:
    """A row of the imported files table"""
    return KleioImportedFile(
        path=path,
        name=path.rsplit("/", 1)[-1],
        structure="sources.str",
        translator="gactoxml2.str",
        translation_date=datetime(2026, 3, 20, 2, 47, 27),
        nerrors=0,
        nwarnings=0,
        error_rpt=report,
        warning_rpt="No warnings",
        imported=imported,
        imported_string=str(imported),
    )


LOCAL_DEHERGNE_A = "/Users/jrc/mhk-home/sources/dehergne/sources/dehergne-a.cli"
MULTI_DEHERGNE_A = "projects/dehergne/sources/dehergne-a.cli"


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_the_status_of_a_file_is_that_of_its_last_import(empty_db):
    """Whatever the path of that import, and whatever the order of the rows

    Neither the first row nor the last one is the last import here.
    """
    older = datetime(2026, 3, 19, 22, 17, 10)
    later = datetime(2026, 3, 20, 2, 47, 27)
    with empty_db.session() as session:
        session.add_all(
            [
                imported_file(MULTI_DEHERGNE_A, "older report", older),
                imported_file("sources/dehergne-a.cli", "last report", later),
                imported_file(LOCAL_DEHERGNE_A, "failed report", None),
            ]
        )
        session.commit()

    assert status(empty_db, MULTI_DEHERGNE_A) == "I"
    # the translation of the last import is not newer than it
    assert status(empty_db, MULTI_DEHERGNE_A, translated=later.replace(tzinfo=timezone.utc)) == "I"
    assert status(empty_db, MULTI_DEHERGNE_A, translated=RETRANSLATED) == "U"
    assert "last report" in empty_db.get_import_rpt("dehergne-a.cli")
    # by path each row still speaks for itself
    assert status(empty_db, MULTI_DEHERGNE_A, match_path=True) == "I"
    assert status(empty_db, LOCAL_DEHERGNE_A, match_path=True) == "N"


ONE = "projects/one/sources/shared.cli"
TWO = "projects/two/sources/shared.cli"


def shared_xml(source_id, stored_path) -> str:
    """A translation of shared.cli with its own source and occurrences"""
    return source_xml(source_id, [(f"{source_id}-p1", "Person One")]).replace(
        f'SOURCE="/kleio-home/sources/{source_id}.cli"', f'SOURCE="/kleio-home/{stored_path}"'
    )


@pytest.mark.parametrize("empty_db", test_set, indirect=True)
def test_files_with_the_same_name_after_a_failed_import(empty_db, tmp_path):
    """Two sources share a file name; they are told apart by their path

    The date is cleared by file name, so when the import of one fails the
    other is reported as needing import too. Importing it again changes
    nothing, and is better than a failure going unnoticed.
    """
    one = written(tmp_path, "one.xml", shared_xml("ki-one", ONE))
    two = written(tmp_path, "two.xml", shared_xml("ki-two", TWO))
    for path in (one, two):
        import_xml(empty_db, path)
    assert status(empty_db, ONE, match_path=True) == "I"
    assert status(empty_db, TWO, match_path=True) == "I"

    with pytest.raises(SAXParseException):
        import_xml(empty_db, written(tmp_path, "cut.xml", cut(shared_xml("ki-one", ONE))))

    assert status(empty_db, ONE, match_path=True) == "N"
    assert status(empty_db, TWO, match_path=True) == "N"

    for path in (one, two):
        stats = import_xml(empty_db, path)
        assert stats["nerrors"] == 0, stats["errors"]

    assert status(empty_db, ONE, match_path=True) == "I"
    assert status(empty_db, TWO, match_path=True) == "I"
