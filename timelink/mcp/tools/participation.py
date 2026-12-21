"""Participation tools: entity_acts, act_participants (§3.23–3.24).

Participation in acts is stored as ``function-in-act`` relations, entity
→ act, with the role as value. These are meta-relations: the generic
relation tools do not return them (they cover relations between named
entities only), so they get tools of their own. The tools read the
tables directly rather than the ``nfunctions`` view: they then depend on
no view's idea of which classes are "named", and carry what the view
lacks (the act's archival reference and source, the participant's
source).
"""

from __future__ import annotations

from sqlalchemy import func, select

from timelink.mcp.context import get_context
from timelink.mcp.errors import tool_errors as _wrapped
from timelink.mcp.paging import clamp_limit, json_safe, page_from_fetch, with_note

#: the_type of the relations that tie an entity to the act it takes part in
FUNCTION_IN_ACT = "function-in-act"


def _entity_head(session, db, entity_id: str) -> dict | None:
    """``{id, entity_class, groupname, name}`` of one entity, or None."""
    entities = db.get_table("entities")
    named = db.get_view("named_entities")
    row = (
        session.execute(
            select(
                entities.c.id,
                entities.c["class"].label("entity_class"),
                entities.c.groupname,
                named.c.name.label("name"),
            )
            .join(named, named.c.id == entities.c.id, isouter=True)
            .where(entities.c.id == entity_id)
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else None


def _is_act(session, db, entity_id: str) -> bool:
    """True for ``act`` and for its project-specific subclasses, which
    also have a row in ``acts``."""
    acts = db.get_table("acts")
    found = session.scalar(select(func.count()).select_from(acts).where(acts.c.id == entity_id))
    return bool(found)


def _act_row(session, db, act_id: str) -> dict:
    """The act's own columns: type, date, place, archival reference."""
    acts = db.get_table("acts")
    row = (
        session.execute(
            select(acts.c.id, acts.c.the_type, acts.c.the_date, acts.c.loc, acts.c.ref, acts.c.obs).where(
                acts.c.id == act_id
            )
        )
        .mappings()
        .first()
    )
    return dict(row) if row is not None else {"id": act_id}


def entity_acts(
    database: str,
    id: str,  # noqa: A002 (MCP parameter name)
    row_limit: int = 50,
    offset: int = 0,
) -> dict:
    """The acts an entity takes part in, each with its role, in
    chronological order — the "list acts for entity X" tool.

    Args:
        database: database name as shown by ``list_databases``.
        id: the entity id (a person, object, geoentity or any class that
            appears in acts).
        row_limit: page size.
        offset: page offset for paging.

    Returns:
        ``{database, entity: {id, entity_class, groupname, name}, rows:
        [{relation_id, role, relation_date, act_id, act_type, act_date,
        act_loc, act_ref, act_class, act_groupname, act_source}],
        row_count, truncated, next_offset?, note?}``.
    """
    ctx = get_context()
    db = ctx.databases.get(database)
    limit = clamp_limit(row_limit, 50, ctx.settings.max_rows)

    relations = db.get_table("relations")
    acts = db.get_table("acts")
    act_entity = db.get_table("entities").alias("act_entity")
    statement = (
        select(
            relations.c.id.label("relation_id"),
            relations.c.the_value.label("role"),
            relations.c.the_date.label("relation_date"),
            acts.c.id.label("act_id"),
            acts.c.the_type.label("act_type"),
            acts.c.the_date.label("act_date"),
            acts.c.loc.label("act_loc"),
            acts.c.ref.label("act_ref"),
            act_entity.c["class"].label("act_class"),
            act_entity.c.groupname.label("act_groupname"),
            act_entity.c.the_source.label("act_source"),
        )
        .join(act_entity, act_entity.c.id == relations.c.destination, isouter=True)
        .join(acts, acts.c.id == relations.c.destination, isouter=True)
        .where(relations.c.the_type == FUNCTION_IN_ACT, relations.c.origin == id)
        .order_by(acts.c.the_date, acts.c.id)
        .limit(limit + 1)
        .offset(offset)
    )
    with db.session() as session:
        head = _entity_head(session, db, id)
        if head is None:
            return with_note(
                {"database": database, "id": id, "rows": [], "row_count": 0, "truncated": False},
                f"entity '{id}' not found in this database.",
            )
        rows = [json_safe(dict(row)) for row in session.execute(statement).mappings().all()]
        note = None
        if not rows and offset == 0:
            if _is_act(session, db, id):
                note = f"entity '{id}' is an act: its participants are listed by act_participants(id='{id}')."
            else:
                note = (
                    f"entity '{id}' ({head['entity_class']}) takes part in no act. Participation is stored "
                    f"as {FUNCTION_IN_ACT} relations, created by the translator for the entities an act contains."
                )
    result = {"database": database, "entity": head, **page_from_fetch(rows, offset, limit)}
    return with_note(result, note)


def act_participants(
    database: str,
    id: str,  # noqa: A002 (MCP parameter name)
    role: str | None = None,
    row_limit: int = 50,
    offset: int = 0,
) -> dict:
    """The entities taking part in an act, each with its role, in the
    order of the source — the "list entities in act A" tool.

    Args:
        database: database name as shown by ``list_databases``.
        id: the act id (``act`` or a project-specific subclass).
        role: LIKE filter on the role, e.g. ``"pai"``, ``"geo%"``.
        row_limit: page size.
        offset: page offset for paging.

    Returns:
        ``{database, act: {id, entity_class, groupname, name, the_type,
        the_date, loc, ref, obs}, rows: [{relation_id, role,
        relation_date, entity, entity_class, groupname, name, the_line,
        the_order, the_source}], row_count, truncated, next_offset?,
        note?}``.
    """
    ctx = get_context()
    db = ctx.databases.get(database)
    limit = clamp_limit(row_limit, 50, ctx.settings.max_rows)

    relations = db.get_table("relations")
    entities = db.get_table("entities")
    named = db.get_view("named_entities")
    conditions = [relations.c.the_type == FUNCTION_IN_ACT, relations.c.destination == id]
    if role:
        conditions.append(relations.c.the_value.like(role))
    statement = (
        select(
            relations.c.id.label("relation_id"),
            relations.c.the_value.label("role"),
            relations.c.the_date.label("relation_date"),
            entities.c.id.label("entity"),
            entities.c["class"].label("entity_class"),
            entities.c.groupname,
            named.c.name.label("name"),
            entities.c.the_line,
            entities.c.the_order,
            entities.c.the_source,
        )
        .join(entities, entities.c.id == relations.c.origin)
        .join(named, named.c.id == entities.c.id, isouter=True)
        .where(*conditions)
        .order_by(entities.c.the_order, entities.c.the_line, entities.c.id)
        .limit(limit + 1)
        .offset(offset)
    )
    with db.session() as session:
        head = _entity_head(session, db, id)
        if head is None:
            return with_note(
                {"database": database, "id": id, "rows": [], "row_count": 0, "truncated": False},
                f"entity '{id}' not found in this database.",
            )
        act = {**head, **_act_row(session, db, id)}
        rows = [json_safe(dict(row)) for row in session.execute(statement).mappings().all()]
        note = None
        if not rows and offset == 0:
            if not _is_act(session, db, id):
                note = (
                    f"entity '{id}' is a {head['entity_class']}, not an act. "
                    f"For the acts it takes part in use entity_acts(id='{id}')."
                )
            elif role:
                note = (
                    f"No participant of act '{id}' has a role like '{role}'; "
                    "call act_participants without role to list them all."
                )
            else:
                note = f"Act '{id}' has no participant: no {FUNCTION_IN_ACT} relation points to it."
    result = {"database": database, "act": act, **page_from_fetch(rows, offset, limit)}
    return with_note(result, note)


def register(mcp) -> None:
    """Attach this module's tools to the FastMCP server."""
    mcp.tool(
        name="entity_acts",
        description=(
            "List the acts an entity takes part in, each with its role — the 'list acts for "
            "entity X' tool. Rows carry the act's id, type, date, place and archival reference, "
            "in chronological order. Participation is stored as function-in-act relations, "
            "which find_relations and entity_relations do not return; use this tool instead. "
            "Params: id (entity id), row_limit/offset."
        ),
    )(_wrapped(entity_acts))
    mcp.tool(
        name="act_participants",
        description=(
            "List the entities taking part in an act, each with its role — the 'list entities in "
            "act A' tool. Works for any kind of participant (persons, places, project-specific "
            "classes) and any act class. The result also carries the act itself: type, date, "
            "place, archival reference. Params: id (act id), role (SQL LIKE filter on the role, "
            "e.g. pai), row_limit/offset."
        ),
    )(_wrapped(act_participants))
