"""Identity tools: find_real_entities, entity_identity (§3.21–3.22).

Read-only views of entity resolution: the real entities (``rentities``),
the links that tie occurrences to them (``links``) and the
``identification`` relations from which those links are made. No view
covers these tables, and ``nrelations`` drops the relations whose
destination is missing — exactly the ones an agent must hear about — so
the tools read the tables directly. :func:`identity_summary` feeds the
``identity`` block of ``db_info``. What statuses and users mean is in the
``linking`` topic of the guide.
"""

from __future__ import annotations

from sqlalchemy import and_, case, func, or_, select, true

from timelink.api.models.entity import Entity
from timelink.api.models.rentity import Link, LinkStatus, REntity
from timelink.mcp.context import get_context
from timelink.mcp.errors import tool_errors as _wrapped
from timelink.mcp.hints import quote_list
from timelink.mcp.paging import clamp_limit, json_safe, page_from_fetch, with_note

#: most ids accepted by one entity_identity call
MAX_IDENTITY_IDS = 20

#: the_type of the relations that assert identity
IDENTIFICATION_TYPE = "identification"


def _occurrence_counts():
    """(rid, number of linked occurrences) as a subquery."""
    return select(Link.rid.label("rid"), func.count().label("n_occurrences")).group_by(Link.rid).subquery()


def find_real_entities(
    database: str,
    user: str | None = None,
    status: str | None = None,
    description_like: str | None = None,
    min_occurrences: int | None = None,
    row_limit: int = 30,
    offset: int = 0,
) -> dict:
    """List the real entities of a database, each with its occurrence count.

    Real entities belong to users; without ``user`` the list mixes every
    user's identifications, and one person can appear once per user.

    Args:
        database: database name as shown by ``list_databases``.
        user: restrict to the real entities asserted by this user.
        status: restrict to one link status name (``SOURCE``, ``MANUAL``,
            ``AUTOMATIC``, ``UNLINKED``, ``INVALID``, ``MHK``, ``N``);
            case-insensitive.
        description_like: LIKE filter on the real entity's description.
        min_occurrences: only real entities with at least this many
            linked occurrences (0 includes the ones without any).
        row_limit: page size.
        offset: page offset for paging.

    Returns:
        ``{rows: [{rid, user, status, description, n_occurrences}],
        row_count, truncated, next_offset?, note?}``.
    """
    ctx = get_context()
    db = ctx.databases.get(database)
    limit = clamp_limit(row_limit, 30, ctx.settings.max_rows)

    conditions = []
    if user is not None:
        conditions.append(REntity.user == user)
    if status is not None:
        valid = sorted(member.name for member in LinkStatus)
        wanted = status.strip().upper()
        if wanted not in valid:
            raise ValueError(f"status must be one of {valid}, got {status!r}")
        conditions.append(REntity.status == wanted)
    if description_like:
        conditions.append(REntity.description.like(description_like))

    counts = _occurrence_counts()
    n_occurrences = func.coalesce(counts.c.n_occurrences, 0)
    if min_occurrences is not None:
        conditions.append(n_occurrences >= int(min_occurrences))

    statement = (
        select(
            REntity.id.label("rid"),
            REntity.user.label("user"),
            REntity.status.label("status"),
            REntity.description.label("description"),
            n_occurrences.label("n_occurrences"),
        )
        .outerjoin(counts, counts.c.rid == REntity.id)
        .where(and_(*conditions) if conditions else true())
        .order_by(REntity.user, REntity.id)
        .limit(limit + 1)
        .offset(offset)
    )
    with db.session() as session:
        rows = [json_safe(dict(row)) for row in session.execute(statement).mappings().all()]
    page = page_from_fetch(rows, offset, limit)
    if not page["rows"] and offset == 0:
        return with_note(page, _identity_note(db))
    return page


def _identity_note(db) -> str:
    summary = identity_summary(db)
    if not summary or not summary["real_entities"]:
        return (
            "This database has no real entity: nothing is identified here. Identity is created by "
            "same_as/xsame_as in the sources, by authority registers, or by hand in the web UI."
        )
    return (
        "No real entity matches these filters. Users with real entities: "
        f"{quote_list(summary['real_entities_by_user'])}; link statuses: {quote_list(summary['links_by_status'])}. "
        "db_info → identity has the totals."
    )


def identity_summary(db) -> dict | None:
    """Totals that tell an agent how much of a database is identified.

    Args:
        db: an open :class:`TimelinkDatabase`.

    Returns:
        ``{real_entities, real_entities_by_user,
        real_entities_without_occurrences, links, links_by_status,
        linked_occurrences, identification_relations,
        identification_missing_destination}``, or None when the database
        lacks the identity tables.
    """
    if not all(db.table_exists(name) for name in ("rentities", "links", "relations", "entities")):
        return None
    relations = db.get_table("relations")
    entities = db.get_table("entities")
    linked = select(Link.rid).where(Link.rid == REntity.id).exists()
    destination_exists = select(entities.c.id).where(entities.c.id == relations.c.destination).exists()
    identification = func.lower(relations.c.the_type) == IDENTIFICATION_TYPE
    with db.session() as session:
        by_user = dict(
            session.execute(select(REntity.user, func.count()).group_by(REntity.user).order_by(REntity.user)).all()
        )
        by_status = session.execute(select(Link.status, func.count()).group_by(Link.status).order_by(Link.status)).all()
        summary = {
            "real_entities": sum(by_user.values()),
            "real_entities_by_user": by_user,
            "real_entities_without_occurrences": session.scalar(
                select(func.count()).select_from(REntity).where(~linked)
            ),
            "links": session.scalar(select(func.count()).select_from(Link)),
            "links_by_status": {str(status): count for status, count in by_status},
            "linked_occurrences": session.scalar(
                select(func.count(func.distinct(Link.entity))).where(Link.entity.isnot(None))
            ),
            "identification_relations": session.scalar(
                select(func.count()).select_from(relations).where(identification)
            ),
            "identification_missing_destination": session.scalar(
                select(func.count())
                .select_from(relations)
                .where(identification, or_(relations.c.destination.is_(None), ~destination_exists))
            ),
        }
    return json_safe(summary)


def entity_identity(database: str, ids: list[str], user: str | None = None) -> dict:
    """Who an entity is: the real entity behind an occurrence, or the
    occurrences behind a real entity.

    Accepts occurrence ids and rids (real entity ids) in the same call
    and tells which is which. For an occurrence it lists the real
    entities, one per user, and the ``identification`` relations that
    assert its identity — including those whose destination is missing
    from the database, which created no link; ``pending_target`` is the
    occurrence a ``same_as`` relation waits for. For a rid it lists the
    occurrences with name, class and source.

    Args:
        database: database name as shown by ``list_databases``.
        ids: entity ids, 1 to 20.
        user: for occurrences, keep only the real entities asserted by
            this user (a rid is returned whoever asserts it).

    Returns:
        ``{database, results: [...]}`` — one item per id: ``kind =
        real_entity`` (``user, status, description, obs, entity_class,
        inside, n_occurrences, occurrences``), ``kind = occurrence``
        (``name, entity_class, groupname, inside, the_source,
        real_entities, identification_relations``), or ``{id, error}``.
    """
    if not 1 <= len(ids) <= MAX_IDENTITY_IDS:
        raise ValueError(f"entity_identity takes between 1 and {MAX_IDENTITY_IDS} ids, got {len(ids)}")
    db = get_context().databases.get(database)
    named = db.get_view("named_entities")
    results = []
    with db.session() as session:
        for entity_id in dict.fromkeys(ids):
            rentity = session.get(REntity, entity_id)
            if rentity is not None:
                results.append(json_safe(_real_entity(session, named, rentity)))
            else:
                results.append(json_safe(_occurrence(session, db, named, entity_id, user)))
    return {"database": database, "results": results}


def _real_entity(session, named, rentity) -> dict:
    """The real entity with its linked occurrences."""
    statement = (
        select(
            Link.entity.label("entity"),
            Link.user,
            Link.status,
            Link.rule,
            Link.source,
            Link.aregister,
            Entity.pom_class.label("entity_class"),
            Entity.the_source,
            Entity.groupname,
            named.c.name.label("name"),
        )
        .join(Entity, Entity.id == Link.entity, isouter=True)
        .join(named, named.c.id == Link.entity, isouter=True)
        .where(Link.rid == rentity.id)
        .order_by(Link.entity)
    )
    occurrences = []
    for row in session.execute(statement).mappings():
        item = dict(row)
        item["occurrence_exists"] = item.pop("entity_class") is not None
        occurrences.append(item)
    return {
        "id": rentity.id,
        "kind": "real_entity",
        "user": rentity.user,
        "status": rentity.status,
        "description": rentity.description,
        "obs": rentity.obs,
        "entity_class": rentity.pom_class,
        "inside": rentity.inside,
        "n_occurrences": sum(1 for item in occurrences if item["occurrence_exists"]),
        "occurrences": occurrences,
    }


def _occurrence(session, db, named, entity_id: str, user: str | None) -> dict:
    """The real entities an occurrence belongs to, and its identity assertions."""
    entity = session.get(Entity, entity_id)
    if entity is None:
        return {"id": entity_id, "error": "entity not found"}

    link_conditions = [Link.entity == entity_id]
    if user is not None:
        link_conditions.append(Link.user == user)
    links = (
        session.execute(
            select(
                Link.rid,
                Link.user,
                Link.status,
                Link.rule,
                Link.source,
                Link.aregister,
                REntity.description,
            )
            .join(REntity, REntity.id == Link.rid, isouter=True)
            .where(and_(*link_conditions))
            .order_by(Link.user, Link.rid)
        )
        .mappings()
        .all()
    )

    relations = db.get_table("relations")
    entities = db.get_table("entities")
    destination_exists = select(entities.c.id).where(entities.c.id == relations.c.destination).exists()
    statement = (
        select(
            relations.c.id.label("relation_id"),
            relations.c.origin,
            relations.c.destination,
            relations.c.the_value,
            relations.c.the_date,
            relations.c.obs,
            case((relations.c.origin == entity_id, "out"), else_="in").label("direction"),
            destination_exists.label("destination_exists"),
        )
        .where(
            func.lower(relations.c.the_type) == IDENTIFICATION_TYPE,
            or_(relations.c.origin == entity_id, relations.c.destination == entity_id),
        )
        .order_by(relations.c.id)
    )
    assertions = [dict(row) for row in session.execute(statement).mappings()]
    waiting = [item["relation_id"] for item in assertions if item["destination"] is None]
    pending_info = {}
    if waiting:
        # a same_as that waits for an occurrence of a source not imported yet
        # keeps the occurrence in the extra_info of its relation
        pending_info = dict(
            session.execute(select(entities.c.id, entities.c.extra_info).where(entities.c.id.in_(waiting))).all()
        )
    for item in assertions:
        extra_info = pending_info.get(item["relation_id"])
        destination = extra_info.get("destination", {}) if isinstance(extra_info, dict) else {}
        item["pending_target"] = destination.get("pending_destination")

    name = session.scalar(select(named.c.name).where(named.c.id == entity_id))
    return {
        "id": entity_id,
        "kind": "occurrence",
        "name": name,
        "entity_class": entity.pom_class,
        "groupname": entity.groupname,
        "inside": entity.inside,
        "the_source": entity.the_source,
        "real_entities": [dict(row) for row in links],
        "identification_relations": assertions,
    }


def register(mcp) -> None:
    """Attach this module's tools to the FastMCP server."""
    mcp.tool(
        name="find_real_entities",
        description=(
            "List the real entities of a database — the people behind occurrences, as resolved by "
            "entity resolution — each with user, status, description and number of linked "
            "occurrences (0 is possible). Real entities belong to users: pass user to keep one "
            "user's identifications (users are listed by db_info). Params: user, status (SOURCE, "
            "MANUAL, AUTOMATIC, UNLINKED, INVALID, MHK, N), description_like (SQL LIKE), "
            "min_occurrences, row_limit/offset."
        ),
    )(_wrapped(find_real_entities))
    mcp.tool(
        name="entity_identity",
        description=(
            "Who an entity is, for up to 20 ids, accepting occurrence ids and real entity ids "
            "(rids) in one call. An occurrence returns the real entities it belongs to (one per "
            "user, with status, rule, source) and its identification relations, flagging those "
            "whose destination is missing (they created no link; pending_target tells which "
            "occurrence a same_as waits for, to be linked when its source is imported). A rid "
            "returns its occurrences with name, class and source. Params: ids (1 to 20), user (for "
            "occurrences, only this user's identifications)."
        ),
    )(_wrapped(entity_identity))
