"""Provenance tool: entity_source (§3.25).

Every entity extracted from a source carries ``the_source`` and its
position in the Kleio transcription (``the_line``, ``the_level``,
``the_order``). Sources nest (a register inside a book inside an
archive), so the tool follows ``inside`` up to the root and returns the
whole path.
"""

from __future__ import annotations

from sqlalchemy import select

from timelink.mcp.context import get_context
from timelink.mcp.errors import tool_errors as _wrapped
from timelink.mcp.paging import json_safe

#: most ids accepted by one entity_source call
MAX_SOURCE_IDS = 20

#: levels of source nesting followed before stopping (sources nest; a
#: cycle or a very deep hierarchy must not hang the call)
MAX_SOURCE_DEPTH = 10

#: characters of a source's ``obs`` kept in the result (it is often a
#: bibliography); longer ones are cut and flagged ``obs_truncated``
MAX_SOURCE_OBS = 600


def entity_source(database: str, ids: list[str]) -> dict:
    """Where each entity comes from: its source and its place in it —
    the "get source of entity X" tool.

    Args:
        database: database name as shown by ``list_databases``.
        ids: entity ids, 1 to 20.

    Returns:
        ``{database, results: [...]}``, one item per id: ``{id, error}``
        when the entity is not in the database, otherwise ``{id,
        entity_class, groupname, name, inside, the_source, the_level,
        the_order, the_line, source, source_path, note?}``. ``source`` is
        the direct source (``{id, entity_class, the_type, the_date, loc,
        ref, kleiofile, replaces, obs, inside}``) or None; ``source_path``
        lists the direct source followed by its parents up to the root.
        ``kleiofile`` is the Kleio transcription, relative to the Kleio
        home. Entities not extracted from a source — real entities, class
        definitions, authority registers — have no source and say so in
        ``note``.
    """
    if not 1 <= len(ids) <= MAX_SOURCE_IDS:
        raise ValueError(f"entity_source takes between 1 and {MAX_SOURCE_IDS} ids, got {len(ids)}")
    db = get_context().databases.get(database)
    with db.session() as session:
        results = [_source_of(session, db, entity_id) for entity_id in dict.fromkeys(ids)]
    return {"database": database, "results": json_safe(results)}


def _source_of(session, db, entity_id: str) -> dict:
    """The provenance of one entity."""
    entities = db.get_table("entities")
    named = db.get_view("named_entities")
    row = (
        session.execute(
            select(
                entities.c.id,
                entities.c["class"].label("entity_class"),
                entities.c.groupname,
                named.c.name.label("name"),
                entities.c.inside,
                entities.c.the_source,
                entities.c.the_level,
                entities.c.the_order,
                entities.c.the_line,
            )
            .join(named, named.c.id == entities.c.id, isouter=True)
            .where(entities.c.id == entity_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        return {"id": entity_id, "error": "entity not found"}

    item = dict(row)
    item["source"] = None
    item["source_path"] = []
    source_id = item["the_source"]
    if source_id is None:
        item["note"] = (
            "No source: this entity was not extracted from a source (real entities, class "
            "definitions and authority registers have none)."
        )
        return item

    depth = 0
    while source_id and depth < MAX_SOURCE_DEPTH:
        entry = _source_entry(session, db, source_id)
        if entry is None:
            item["source_path"].append({"id": source_id, "missing": True})
            item["note"] = f"Source '{source_id}' is not in this database."
            break
        if depth == 0:
            item["source"] = entry
        item["source_path"].append(entry)
        source_id = entry["inside"]
        depth += 1
    return item


def _source_entry(session, db, source_id: str) -> dict | None:
    """One source of the path: the entity row completed by the ``sources``
    columns when it has them (an authority register does not)."""
    entities = db.get_table("entities")
    sources = db.get_table("sources")
    row = (
        session.execute(
            select(
                entities.c.id,
                entities.c["class"].label("entity_class"),
                sources.c.the_type,
                sources.c.the_date,
                sources.c.loc,
                sources.c.ref,
                sources.c.kleiofile,
                sources.c.replaces,
                sources.c.obs,
                entities.c.inside,
            )
            .join(sources, sources.c.id == entities.c.id, isouter=True)
            .where(entities.c.id == source_id)
        )
        .mappings()
        .first()
    )
    if row is None:
        return None
    entry = dict(row)
    # a source's obs is often a bibliography (thousands of characters)
    if entry["obs"] and len(entry["obs"]) > MAX_SOURCE_OBS:
        entry["obs"] = entry["obs"][:MAX_SOURCE_OBS].rstrip() + "…"
        entry["obs_truncated"] = True
    return entry


def register(mcp) -> None:
    """Attach this module's tools to the FastMCP server."""
    mcp.tool(
        name="entity_source",
        description=(
            "Where entities come from, for up to 20 ids: the source each one was extracted "
            "from — type, date, place, archival reference, Kleio file — its position in the "
            "Kleio transcription (line, level, order) and the nesting path of the source up to "
            "its root. The 'get source of entity X' tool. Real entities and class definitions "
            "have no source, and the result says so. Params: ids (1 to 20)."
        ),
    )(_wrapped(entity_source))
