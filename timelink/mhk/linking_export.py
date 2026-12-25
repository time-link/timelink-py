"""Export the MHK linking dictionary (rentities/links) to Kleio files.

Python port of ``LinkingDictionary.saveLinkingDictionary`` (Java, MHK
sources; a first sketch lived at ``/Users/jrc/develop/mhk/linking_dictionary.py``).
Reads the legacy ``rentities``/``links`` tables — MySQL/MariaDB in a
living MHK installation, any SQLAlchemy URL in tests — and writes the
authority-register pair Timelink imports:

* ``mhk_identification_<user>.cli`` — ``kleio$gacto2.str/authorities`` file
  with an ``identifications$real-entities-<user>`` group (``mode=backup``),
  one ``rperson$``/``robject$`` group per real entity and one ``occ$``
  group per link (numbered ``id=<rid>-occ<N>``);
* ``mhk_identification_<user>.json`` — the same content in the JSON
  format MHK's loader understands.

Importing the ``.cli`` after the project sources recreates the real
entities and links in a Timelink database (``attach_to_rentity`` meta
relations; a status ``N`` is stored as such, the legacy ``LinkStatus.N``).

This is the way to write an identification file from a database. The
migration from MHK (:mod:`timelink.mhk.migrate`) does not call it: it
imports the identification files the project already has and, for what
they leave behind, reads the database directly
(:mod:`timelink.mhk.linking_import`).
"""

from __future__ import annotations

import json
import os
from datetime import datetime, timezone

from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from timelink.kleio.utilities import kleio_escape

# One positional after the id per class: sex for rperson, the_type for robject
_SECOND_POSITIONAL = {"rperson": "sex", "robject": "the_type"}


def _kleio_note(obs) -> str | None:
    """A note of MHK as the value of an ``obs=`` element, None when empty.

    Many notes are already Kleio long strings (``\"\"\"...\"\"\"``, as the
    sources have them): those go in as they are. The others become long
    strings; any ``\"\"\"`` inside them would close the string early, so
    it is reduced to a quote.
    """
    note = str(obs or "").strip()
    if not note:
        return None
    if note.startswith('"""') and note.endswith('"""') and len(note) >= 6:
        return note
    return '"""\n' + note.replace('"""', '"') + '\n         """'


def save_linking_dictionary(
    db_connection_string: str,
    export_file: str,
    for_user: str,
    mhk_user: str,
    mhk_admin: str,
    db_name: str,
) -> int:
    """Export the linking dictionary of ``for_user`` to ``.json`` + ``.cli``.

    Args:
        db_connection_string: SQLAlchemy URL of the legacy MHK database
            (``timelink.mhk.utilities.get_connection_string`` for the
            live installation).
        export_file: base path; must end in ``.json`` — the ``.cli`` is
            written next to it.
        for_user: the user whose real entities are exported; ``"*"`` with
            admin rights exports every user's entities in one file.
        mhk_user: the user running the export.
        mhk_admin: the MHK admin user name (level 3).
        db_name: name of the source database (recorded in the files).

    Returns:
        the number of real entities exported.
    """

    if not export_file.endswith(".json"):
        raise ValueError("export_file must end in .json")
    cli_export_file = export_file[: -len(".json")] + ".cli"
    os.makedirs(os.path.dirname(export_file), exist_ok=True)

    engine = create_engine(db_connection_string)
    number_of_real_entities = 0
    current_time = datetime.now(timezone.utc).isoformat()
    date_str = datetime.now().strftime("%Y%m%d")
    date_human = datetime.now().strftime("%Y-%m-%d")

    admin_export = for_user == "*" and mhk_user == mhk_admin

    with (
        Session(engine) as session,
        open(export_file, "w", encoding="utf-8") as json_file,
        open(cli_export_file, "w", encoding="utf-8") as cli_file,
    ):
        cli_file.write(
            f"kleio$gacto2.str/authorities/Generated from database {db_name} by user {mhk_user}, "
            f"file date: +{date_human} Timestamp:{current_time}\n\n"
        )
        cli_file.write(
            f"   identifications$real-entities-{kleio_escape(str(for_user))}"
            "/Real entities, including real persons and real objects\n"
            f"      /dbase={kleio_escape(db_name)}\n"
            f"      /user={kleio_escape(str(for_user))}\n"
            f"      /date={date_str}\n"
            "      /mode=backup\n\n"
        )

        json_dictionary = {
            "date": date_str,
            "ISO8601": current_time,
            "dbname": db_name,
            "user": for_user,
            "admin": mhk_admin,
        }
        real_entities = []

        # r.user, unquoted: "user" is a string literal, and so an unknown
        # column, when the database is MariaDB
        where = "" if admin_export else "WHERE r.user = :for_user"
        query_str = f"SELECT r.id FROM rentities r {where} ORDER BY r.description, r.id"
        json_dictionary["query"] = query_str
        params = {} if admin_export else {"for_user": for_user}

        for (re_id,) in session.execute(text(query_str), params):
            re_details = (
                session.execute(
                    text("""
                    SELECT r.id, r.the_class, r.description, r.status, r.user, r.obs,
                           rp.sex AS rperson_sex, ro.the_type AS robject_type
                    FROM rentities r
                    LEFT JOIN rpersons rp ON r.id = rp.id
                    LEFT JOIN robjects ro ON r.id = ro.id
                    WHERE r.id = :re_id
                    """),
                    {"re_id": re_id},
                )
                .mappings()
                .first()
            )
            if re_details is None:
                continue
            number_of_real_entities += 1

            rclass = re_details["the_class"] or "rperson"
            name = re_details["description"] or ""
            json_real_entity = dict(re_details)
            json_links = []

            cli_file.write(f"      {rclass}${kleio_escape(re_id)}/{kleio_escape(name)}")
            if rclass in _SECOND_POSITIONAL:
                column = "rperson_sex" if rclass == "rperson" else "robject_type"
                cli_file.write(f"/{kleio_escape(str(re_details[column] or ''))}")
            status = re_details["status"]
            if status and str(status).strip():
                cli_file.write(f"/status={kleio_escape(str(status))}")
            cli_file.write("\n")
            note = _kleio_note(re_details["obs"])
            if note:
                cli_file.write(f"         obs={note}\n")

            links_result = session.execute(
                text("""
                    SELECT l.rid, l.instance, l.rule, e.class
                    FROM links l
                    LEFT OUTER JOIN entities e ON l.instance = e.id
                    WHERE l.rid = :re_id
                    ORDER BY l.instance
                    """),
                {"re_id": re_id},
            ).mappings()
            occ_number = 0
            for link_row in links_result:
                occ_number += 1
                link_json = {"instance": link_row["instance"], "rule": link_row["rule"]}
                missing = link_row["class"] is None
                if missing:
                    link_json["obs"] = "WARNING: Occurrence missing"
                json_links.append(link_json)
                occ_line = f"         occ${kleio_escape(link_row['instance'])}/id={re_id}-occ{occ_number}"
                if missing:
                    occ_line += "/obs=WARNING: Occurrence missing"
                cli_file.write(occ_line + "\n")
            json_real_entity["links"] = json_links
            real_entities.append(json_real_entity)
            cli_file.write("\n")

        json_dictionary["real_entities"] = real_entities
        json_dictionary["size"] = len(real_entities)
        json.dump(json_dictionary, json_file, indent=4, default=str)

    return number_of_real_entities
