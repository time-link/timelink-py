"""This module provides utility functions for interacting with the Timelink database,
including generating random passwords, retrieving database passwords from the environment,
and determining the import status of Kleio files.

Functions:
    random_password() -> str:
        Generate a random password consisting of 10 ASCII letters.

    get_db_password() -> str:
        Retrieve the database password from the environment. If not set, generate a new one,
        set it in the environment, and return it.

    get_import_status(db: TimelinkDatabase, kleio_files: List[KleioFile], match_path=False) -> List[KleioFile]:
        Determine the import status of the provided Kleio files by comparing them with previously
        imported files in the database. Optionally match files by their path instead of their name.

    last_imported_by_name(imported_files: List) -> dict:
        Group the rows of imported files by file name, keeping the row of the last
        completed import of each file.

"""

from __future__ import annotations
from datetime import timezone
from pathlib import Path
import os
import random
import string
from typing import List, TYPE_CHECKING

from timelink.api.models.system import KleioImportedFileSchema
from timelink.kleio import KleioFile, import_status_enum

if TYPE_CHECKING:
    from timelink.api.database import TimelinkDatabase


def random_password():
    """Generate a random password consisting of 10 ASCII letters.

    Returns:
        str: A randomly generated 10-character string.
    """

    letters = string.ascii_letters
    result_str = "".join(random.choice(letters) for i in range(10))
    return result_str


def get_db_password():
    """Get the database password from the environment or generate a new one.

    Retrieves the password from the TIMELINK_DB_PASSWORD environment variable.
    If not set, generates a new random password and stores it in the environment.

    Returns:
        str: The database password.
    """
    # get password from environment
    db_password = os.environ.get("TIMELINK_DB_PASSWORD")
    if db_password is None:
        db_password = random_password()
        os.environ["TIMELINK_DB_PASSWORD"] = db_password
    return db_password


def last_imported_by_name(imported_files: List) -> dict:
    """The imported files by file name

    A file imported through Kleio servers with different kleio_homes has a
    row per path in the database; the row of its last completed import is
    the one that tells whether the file needs to be imported again.

    Args:
        imported_files (List): rows of imported files (KleioImportedFile or KleioImportedFileSchema)

    Returns:
        dict: file name -> the imported file with the most recent completed import
    """
    by_name = {}
    for imported in imported_files:
        known = by_name.get(imported.name)
        if known is None or _completed_after(imported, known):
            by_name[imported.name] = imported
    return by_name


def _completed_after(imported, known) -> bool:
    """Whether the import of a file completed after the one of another row of the same file"""
    if imported.imported is None:
        return False
    return known.imported is None or imported.imported > known.imported


def translation_location(kfile: KleioFile, kserver) -> tuple[str, dict]:
    """Where the import reads the translation of a Kleio file, and the options it needs.

    ``(path, options)``: the translation file on this machine and no options
    when the Kleio home is here, which is the case for a server run in Docker
    on it; else the url of the file at the server, with ``kleio_url`` and
    ``kleio_token`` among the options.

    The server serves its exports by file name over http, and a name with a
    non-ASCII character in decomposed form (an accented letter, as macOS
    writes it) comes back as an empty document; the file itself is fine.

    Args:
        kfile: the file, as the server lists it (``path`` relative to the home).
        kserver: the Kleio server that translated it.

    Returns:
        the path or url to give :func:`timelink.kleio.importer.import_from_xml`,
        and the options to add to its ``options``.
    """
    home = kserver.get_kleio_home()
    if kfile.path and home:
        local = Path(home).expanduser().joinpath(kfile.path).with_suffix(".xml")
        if local.is_file():
            return str(local), {}
    return kfile.xml_url, {"kleio_url": kserver.get_url(), "kleio_token": kserver.get_token()}


def get_import_status(db: TimelinkDatabase, kleio_files: List[KleioFile], match_path=False) -> List[KleioFile]:
    """Determine the import status of Kleio files by comparing with the database.

    Compares the provided Kleio files with previously imported files in the database
    to determine if they need to be imported, updated, or are already current. The
    import status is stored in each KleioFile object's import_status attribute.

    Import status values:
        - N (New): File has not been imported or translation is missing
        - U (Updated): File has been modified since last import
        - I (Imported): File successfully imported with no errors or warnings
        - E (Error): File was imported but has errors
        - W (Warning): File was imported but has warnings

    Args:
        db (TimelinkDatabase): Timelink database to check against.
        kleio_files (List[KleioFile]): List of Kleio files to check. Can also be
            a single KleioFile object, which will be wrapped in a list.
        match_path (bool, optional): If True, matches files by full path instead of
            just filename. Set to True when multiple files have the same name but
            different paths. Defaults to False.

    Returns:
        List[KleioFile]: The same list of Kleio files with updated import_status attributes.

    Raises:
        ValueError: If multiple files have the same name and match_path is False.

    Note:
        The import status is returned in the KleioFile.import_status attribute.
        See :attr:`timelink.api.models.system.KleioImportedFileSchema.import_status`
        and :class:`timelink.kleio.import_status_enum` for more details.
    """
    # if kleio_files is a single object wrap in a list
    if isinstance(kleio_files, KleioFile):
        kleio_files = [kleio_files]

    previous_imports: List[KleioImportedFileSchema] = db.get_imported_files()
    if match_path:
        imported_files_dict = {imported.path: imported for imported in previous_imports}
        valid_files_dict = {file.path: file for file in kleio_files}
    else:
        imported_files_dict = last_imported_by_name(previous_imports)
        valid_files_dict = {file.name: file for file in kleio_files}
        if len(valid_files_dict) != len(kleio_files):
            raise ValueError(
                "Some kleio files have the same name. "
                "Use match_path=True to match the full path of the kleio file "
                "with the path of the imported file."
            )

    for path, file in valid_files_dict.items():
        if path not in imported_files_dict or file.translated is None:  # noqa: W503
            file.import_status = import_status_enum.N
        elif imported_files_dict[path].imported is None:
            # if a reimport of a previous imported file fails its
            # imported date will be None and it needs reimport
            file.import_status = import_status_enum.N
        elif file.translated > imported_files_dict[path].imported.replace(tzinfo=timezone.utc):
            file.import_status = import_status_enum.U
        else:
            file.import_errors = imported_files_dict[path].nerrors
            file.import_warnings = imported_files_dict[path].nwarnings
            file.import_error_rpt = imported_files_dict[path].error_rpt
            file.import_warning_rpt = imported_files_dict[path].warning_rpt
            file.imported = imported_files_dict[path].imported
            file.imported_string = imported_files_dict[path].imported_string
            if imported_files_dict[path].nerrors > 0:
                file.import_status = import_status_enum.E
            elif imported_files_dict[path].nwarnings > 0:
                file.import_status = import_status_enum.W
            else:
                file.import_status = import_status_enum.I
    return kleio_files
