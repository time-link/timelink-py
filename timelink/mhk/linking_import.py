"""Copy the identifications of an MHK database into a Timelink database.

The legacy MHK databases (MySQL/MariaDB) keep the identifications, the
result of record linking, in two tables: ``rentities`` (the real
entities) and ``links`` (which occurrence belongs to each). This module
reads them and writes real entities and links through the Timelink
models, with no Kleio file in between, so nothing is lost to translation.

It is the second way of migrating identifications. The first is to import
the identification files of the project (``timelink.mhk.migrate``). The
migration does that, compares the result with the original database
(:func:`compare_identifications`) and offers this import for what the
files did not bring over.

Two modes:

* ``add-missing`` creates the real entities and links that the Timelink
  database does not have, and changes nothing else.
* ``replace`` does that and overwrites the real entities and links that
  are there with the values of the MHK database. Only links that came
  from an authority register are overwritten: links made by hand or
  declared in the sources are never touched. Nothing is deleted.

A link whose occurrence is not in the Timelink database is not imported;
the result says how many. Such a link is often dangling in MHK as well.
"""

from __future__ import annotations

from dataclasses import dataclass
from datetime import datetime

from sqlalchemy import bindparam, create_engine, text
from sqlalchemy.orm import Session

from timelink.api.models.aregister import ARegister
from timelink.api.models.entity import Entity
from timelink.api.models.rentity import Link, LinkStatus, REntity

#: what to do with the identifications the Timelink database already has
MODES = ("add-missing", "replace")

# size of an IN list, below the limit of every supported database
_CHUNK = 500

# the single-letter statuses of MHK; an unknown or absent one is taken as
# the legacy N, which MHK considers valid. N is LinkStatus.N, whose stored
# name is "N": the same bytes the import of an identification file writes
# for a /status=N, so that both ways of migrating leave the same thing
_MHK_STATUS = {
    "N": LinkStatus.N,
    "M": LinkStatus.MANUAL,
    "A": LinkStatus.AUTOMATIC,
    "S": LinkStatus.SOURCE,
    "I": LinkStatus.INVALID,
    "U": LinkStatus.UNLINKED,
}


@dataclass(frozen=True)
class MhkRealEntity:
    """A real entity as the ``rentities`` table of MHK holds it"""

    id: str
    description: str
    status: str | None
    user: str
    obs: str | None


@dataclass(frozen=True)
class MhkLink:
    """A link as the ``links`` table of MHK holds it: ``entity`` is the occurrence"""

    rid: str
    entity: str
    rule: str | None


def read_mhk_identifications(dbname: str, user: str | None = None, connection_string: str | None = None) -> dict:
    """The identifications of an MHK database, as its tables hold them.

    Args:
        dbname: name of the MHK database; recorded in the result.
        user: only the real entities of this MHK user, and their links;
            None for those of every user.
        connection_string: SQLAlchemy URL of the MHK database; None uses
            the installed MHK (:func:`timelink.mhk.utilities.get_connection_string`).
            The queries also run on SQLite, which the tests use.

    Returns:
        ``{database, user, real_entities: [MhkRealEntity], links: [MhkLink],
        occurrences_not_in_mhk: {id}}``; the last one has the occurrences
        linked that are not even in the ``entities`` table of MHK.
    """
    if connection_string is None:
        from timelink.mhk.utilities import get_connection_string

        connection_string = get_connection_string(dbname)
    where = "" if user is None else "WHERE r.user = :user"
    params = {} if user is None else {"user": user}
    engine = create_engine(connection_string)
    try:
        with engine.connect() as connection:
            real = [
                MhkRealEntity(id=rid, description=description or "", status=status, user=owner or "", obs=obs)
                for rid, description, status, owner, obs in connection.execute(
                    text(f"SELECT r.id, r.description, r.status, r.user, r.obs FROM rentities r {where} ORDER BY r.id"),
                    params,
                )
            ]
            links = [
                MhkLink(rid=rid, entity=instance, rule=rule)
                for rid, instance, rule in connection.execute(
                    text(
                        "SELECT l.rid, l.instance, l.rule FROM links l JOIN rentities r ON r.id = l.rid "
                        f"{where} ORDER BY l.rid, l.instance"
                    ),
                    params,
                )
            ]
            # a link whose occurrence is not even in the entities table is
            # dangling in MHK; one whose occurrence is there but did not
            # make it to Timelink was lost with its source on the way
            occurrences = {link.entity for link in links}
            absent = occurrences - _present_in(connection, "entities", occurrences)
    finally:
        engine.dispose()
    return {
        "database": dbname,
        "user": user,
        "real_entities": real,
        "links": links,
        "occurrences_not_in_mhk": absent,
    }


def _present_in(connection, table: str, ids: set) -> set:
    """The ids, among ``ids``, that the ``id`` column of ``table`` has, in chunks"""
    present = set()
    ordered = sorted(ids)
    for n in range(0, len(ordered), _CHUNK):
        query = text(f"SELECT id FROM {table} WHERE id IN :ids").bindparams(bindparam("ids", expanding=True))
        present.update(row[0] for row in connection.execute(query, {"ids": ordered[n : n + _CHUNK]}))
    return present


def compare_identifications(session: Session, original: dict) -> dict:
    """What of the identifications of an MHK database is not in this session's database.

    Real entities are told apart by their id and links by real entity and
    occurrence, whichever user owns them in the Timelink database: the
    identification files may name the user differently from the database.

    Links are counted only when their occurrence is in the Timelink
    database; the others could not be imported at all, and are counted
    apart, with those among them that are dangling in MHK too.

    Args:
        session: a session of the Timelink database.
        original: the result of :func:`read_mhk_identifications`.

    Returns:
        ``{database, user, original: {real_entities, links},
        imported: {real_entities, links}, missing: {real_entities, links},
        links_to_occurrences_not_in_database, links_dangling_in_mhk}``.
    """
    real_ids = {real.id for real in original["real_entities"]}
    imported_real = real_ids & _existing_ids(session, real_ids, REntity)
    links = original["links"]
    occurrences_here = _existing_ids(session, {link.entity for link in links})
    importable = {(link.rid, link.entity) for link in links if link.entity in occurrences_here}
    imported_links = importable & _existing_links(session, importable)
    dangling = original.get("occurrences_not_in_mhk", frozenset())
    return {
        "database": original["database"],
        "user": original["user"],
        "original": {"real_entities": len(real_ids), "links": len(links)},
        "imported": {"real_entities": len(imported_real), "links": len(imported_links)},
        "missing": {
            "real_entities": len(real_ids - imported_real),
            "links": len(importable - imported_links),
        },
        "links_to_occurrences_not_in_database": len(links) - len(importable),
        "links_dangling_in_mhk": sum(1 for link in links if link.entity in dangling),
    }


def check_identifications(database, dbname: str, user: str | None, connection_string: str | None = None) -> dict:
    """:func:`compare_identifications` for a whole Timelink database.

    Raises whatever the MHK connection raises when the database is not reachable.
    """
    original = read_mhk_identifications(dbname, user, connection_string)
    with database.session() as session:
        return compare_identifications(session, original)


def has_missing(check: dict) -> bool:
    """Whether a comparison found identifications that were not imported"""
    return bool(check.get("missing", {}).get("real_entities") or check.get("missing", {}).get("links"))


def import_identifications(
    database,
    dbname: str,
    user: str | None,
    mode: str = "add-missing",
    connection_string: str | None = None,
    register: str | None = None,
) -> dict:
    """Import the identifications of an MHK database into a Timelink database.

    Args:
        database: the Timelink database (a ``TimelinkDatabase``).
        dbname: name of the MHK database.
        user: the MHK user whose identifications are imported; None for
            those of every user.
        mode: ``add-missing`` or ``replace`` (see the module).
        connection_string: SQLAlchemy URL of the MHK database; None uses
            the installed MHK.
        register: id of the authority register that records the origin of
            what is imported; defaults to ``mhk-<database>-<user>``.

    Returns:
        ``{database, user, mode, register, before, after, real_entities_created,
        real_entities_replaced, links_created, links_replaced,
        links_skipped, links_without_real_entity}``; ``before`` and
        ``after`` are :func:`compare_identifications` results.
    """
    if mode not in MODES:
        raise ValueError(f"mode must be one of {MODES}, not {mode!r}")
    original = read_mhk_identifications(dbname, user, connection_string)
    register = register or f"mhk-{dbname}-{user}"
    with database.session() as session:
        before = compare_identifications(session, original)
        written = _write(session, original, mode, register)
        session.commit()
        after = compare_identifications(session, original)
    return {
        "database": dbname,
        "user": user,
        "mode": mode,
        "register": register,
        "before": before,
        "after": after,
        **written,
    }


def _rows_with_id(session: Session, model, ids):
    """The rows of ``model`` whose id is among ``ids``, in chunks"""
    ordered = sorted(ids)
    for n in range(0, len(ordered), _CHUNK):
        yield from session.query(model).filter(model.id.in_(ordered[n : n + _CHUNK]))


def _existing_ids(session: Session, ids, model=Entity) -> set:
    """The ids, among ``ids``, of the rows of ``model`` that exist"""
    return {row.id for row in _rows_with_id(session, model, ids)}


def _existing_links(session: Session, pairs) -> set:
    """The (real entity, occurrence) pairs, among ``pairs``, that have a link"""
    found = set()
    rids = sorted({rid for rid, _ in pairs})
    for n in range(0, len(rids), _CHUNK):
        found.update(
            (rid, entity)
            for rid, entity in session.query(Link.rid, Link.entity).filter(Link.rid.in_(rids[n : n + _CHUNK])).all()
        )
    return found & set(pairs)


def _status(code: str | None, current=None) -> LinkStatus:
    if code is None or not str(code).strip():
        return current if current is not None else LinkStatus.N
    return _MHK_STATUS.get(str(code).strip().upper(), LinkStatus.N)


def _write(session: Session, original: dict, mode: str, register: str) -> dict:
    """Write the identifications of ``original`` in the session (not committed)"""
    real = original["real_entities"]
    links = original["links"]
    if session.get(ARegister, register) is None:
        session.add(
            ARegister(
                id=register,
                the_type="identifications",
                the_date=datetime.now().strftime("%Y%m%d"),
                dbase=original["database"],
                replace_mode="backup",
                obs=f"Identifications of MHK user {original['user']} copied from database {original['database']}",
            )
        )
        session.flush()

    real_by_id = {row.id: row for row in _rows_with_id(session, REntity, {entity.id for entity in real})}
    created_real = replaced_real = 0
    for entity in real:
        existing = real_by_id.get(entity.id)
        if existing is None:
            session.add(
                REntity(
                    id=entity.id,
                    user=entity.user,
                    description=entity.description,
                    status=_status(entity.status),
                    obs=entity.obs,
                )
            )
            created_real += 1
        elif mode == "replace":
            existing.user = entity.user
            existing.description = entity.description or existing.description
            existing.status = _status(entity.status, existing.status)
            if entity.obs is not None:
                existing.obs = entity.obs
            replaced_real += 1
    session.flush()

    rids = {entity.id for entity in real}
    owner = {entity.id: entity.user for entity in real}
    status = {entity.id: _status(entity.status) for entity in real}
    occurrences_here = _existing_ids(session, {link.entity for link in links})
    link_by_pair = {}
    for n in range(0, len(links), _CHUNK):
        chunk = sorted({link.rid for link in links[n : n + _CHUNK]})
        for link in session.query(Link).filter(Link.rid.in_(chunk)):
            link_by_pair[(link.rid, link.entity)] = link
    created = replaced = skipped = without_real = 0
    for link in links:
        if link.rid not in rids:
            without_real += 1
        elif link.entity not in occurrences_here:
            skipped += 1
            continue
        existing = link_by_pair.get((link.rid, link.entity))
        if existing is None:
            session.add(
                Link(
                    rid=link.rid,
                    entity=link.entity,
                    user=owner[link.rid],
                    status=status[link.rid],
                    rule=link.rule or f"mhk:{original['database']}",
                    aregister=register,
                )
            )
            created += 1
        elif mode == "replace" and existing.aregister is not None:
            existing.user = owner[link.rid]
            existing.status = status[link.rid]
            if link.rule:
                existing.rule = link.rule
            existing.aregister = register
            replaced += 1
    return {
        "real_entities_created": created_real,
        "real_entities_replaced": replaced_real,
        "links_created": created,
        "links_replaced": replaced,
        "links_skipped": skipped,
        "links_without_real_entity": without_real,
    }
