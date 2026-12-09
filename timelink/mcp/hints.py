"""Notes on empty results: what was checked, what to try next.

A search that finds nothing is the commonest way an agent goes wrong
here: vocabularies are data-dependent and a wrong value is not an error.
So the empty page says so itself. The builders below run only on the
empty path (never on a hit) and report what exists instead of what was
asked for. The result key is ``note``, a string — the key the source
tools already use for remarks.
"""

from __future__ import annotations

import difflib
from collections.abc import Iterable

from sqlalchemy import and_, func, or_, select, true

GUIDE = "timelink_guide(topic='strategies')"


def closest(candidates: Iterable[str], target: str, n: int = 5) -> list[str]:
    """The ``n`` candidates closest to ``target``, ignoring case.

    Candidates containing the target come first, then the closest
    spellings; the candidates' own spelling is returned.
    """
    wanted = target.lower()
    unique: dict[str, str] = {}
    for candidate in candidates:
        if candidate:
            unique.setdefault(str(candidate).lower(), str(candidate))
    contains = [text for low, text in unique.items() if wanted in low]
    near = [unique[match] for match in difflib.get_close_matches(wanted, list(unique), n=n, cutoff=0.5)]
    ordered: list[str] = []
    for text in contains + near:
        if text not in ordered:
            ordered.append(text)
    return ordered[:n]


def quote_list(items: Iterable) -> str:
    """``'a', 'b'`` — the list form used in notes."""
    items = [str(item) for item in items]
    return ", ".join(f"'{item}'" for item in items) if items else "none"


def _is_pattern(value: str) -> bool:
    return "%" in value


def _like_conditions(column, value):
    """Conditions for a tool filter: a string is an SQL LIKE pattern, a list an IN-match."""
    if isinstance(value, str):
        return [column.like(value)]
    return [column.in_(list(value))]


def _count(session, table, conditions) -> int:
    statement = select(func.count()).select_from(table).where(and_(*conditions) if conditions else true())
    return session.scalar(statement) or 0


# ------------------------------------------------------------------ attributes


def missing_types(db, the_type) -> list[str]:
    """The requested attribute types that match nothing in the database.

    ``the_type`` follows the tool contract: a string is an SQL LIKE
    pattern, a list an exact IN-match.
    """
    attributes = db.get_table("attributes")
    wanted = [the_type] if isinstance(the_type, str) else list(the_type)
    missing = []
    with db.session() as session:
        for one in wanted:
            if not _count(session, attributes, _like_conditions(attributes.c.the_type, one)):
                missing.append(one)
    return missing


def type_note(db, missing: list[str]) -> str:
    """A type is asked for that does not exist; name the closest ones."""
    attributes = db.get_table("attributes")
    with db.session() as session:
        existing = [
            row[0] for row in session.execute(select(attributes.c.the_type).distinct().order_by(attributes.c.the_type))
        ]
    described = []
    for one in missing:
        near = closest(existing, one)
        described.append(f"'{one}'" + (f" (closest existing types: {quote_list(near)})" if near else ""))
    return (
        f"No attribute type {', '.join(described)} in this database. Vocabularies are data-dependent: "
        "attribute_types lists the types that exist, attribute_values(the_type=...) the values of one."
    )


def entities_with(db, the_type, the_value=None) -> int:
    """Number of entities having the attribute, before any other search filter."""
    attributes = db.get_table("attributes")
    conditions = _like_conditions(attributes.c.the_type, the_type)
    if the_value is not None:
        conditions += _like_conditions(attributes.c.the_value, the_value)
    with db.session() as session:
        statement = select(func.count(func.distinct(attributes.c.entity))).where(and_(*conditions))
        return session.scalar(statement) or 0


def attribute_search_note(db, the_type, the_value, **filters) -> str:
    """Why an attribute search is empty: the type, the value, or another filter."""
    missing = missing_types(db, the_type)
    if missing:
        return type_note(db, missing)

    found = entities_with(db, the_type, the_value)
    if not found:
        note = _value_note(db, the_type, the_value)
        if note:
            return note
        return (
            f"No entity has an attribute of type {the_type!r} with value {the_value!r}. "
            "attribute_values(the_type=...) lists the values that exist."
        )

    described = ", ".join(f"{name}={value!r}" for name, value in filters.items() if value)
    return (
        f"{found} entities have this attribute and value, but none passes the other filters ({described}). "
        "entity_type must be a class listed by db_schema; dates_in=[after, before] is exclusive; "
        "name_like is an SQL LIKE pattern."
    )


def _value_note(db, the_type, the_value) -> str | None:
    """The type exists but the value does not; show the frequent values."""
    if not isinstance(the_type, str) or _is_pattern(the_type) or the_value is None:
        return None
    attributes = db.get_table("attributes")
    of_type = attributes.c.the_type == the_type
    with db.session() as session:
        n_entities = session.scalar(select(func.count(func.distinct(attributes.c.entity))).where(of_type)) or 0
        if isinstance(the_value, list):
            present = set(
                session.execute(
                    select(attributes.c.the_value).where(of_type, attributes.c.the_value.in_(the_value)).distinct()
                ).scalars()
            )
            absent = [value for value in the_value if value not in present]
            if not absent:
                return None
            return (
                f"Attribute type '{the_type}' exists ({n_entities} entities) but has no value among "
                f"{quote_list(absent)}. attribute_values(the_type='{the_type}') lists its values."
            )
        top = session.execute(
            select(attributes.c.the_value, func.count().label("n"))
            .where(of_type)
            .group_by(attributes.c.the_value)
            .order_by(func.count().desc())
            .limit(8)
        ).all()
    return (
        f"Attribute type '{the_type}' exists ({n_entities} entities) but no value matches '{the_value}'. "
        f"Its most frequent values: {quote_list(value for value, _ in top)}. "
        f"attribute_values(the_type='{the_type}') lists the full vocabulary."
    )


def type_values_note(db, the_type) -> str:
    """Why ``attribute_values`` is empty for a type."""
    missing = missing_types(db, the_type)
    if missing:
        return type_note(db, missing)
    return (
        f"Attribute type '{the_type}' exists but has no value under these filters (groupname, dates_between); "
        "call attribute_values without them."
    )


def name_note(name: str, similar: bool) -> str:
    """Why a name search is empty."""
    if similar:
        advice = "names are as written in the source; try a surname with SQL wildcards, e.g. '%silva%'"
    else:
        advice = "try similar=true (ignores particles such as de/da/dos and the order of the name parts)"
    return (
        f"No person matches the name '{name}': {advice}. Each row is a source occurrence; "
        "entity_identity tells which real entity it belongs to."
    )


def ids_note(db, ids: list[str], what: str) -> str | None:
    """Which of ``ids`` are not in the database, or None when all are."""
    entities = db.get_table("entities")
    with db.session() as session:
        found = set(session.execute(select(entities.c.id).where(entities.c.id.in_(list(ids)))).scalars())
    absent = [one for one in ids if one not in found]
    if not absent:
        return None
    return f"ids not found in this database, no {what} for: {quote_list(absent)}"


# ------------------------------------------------------------------- relations

_HIDDEN_RELATIONS = (
    "The tool covers relations between named entities (persons, objects, geoentities); a relation "
    "to an act (function-in-act: the role of an entity in an act) or to a missing entity is left out. "
    "For the participants of an act call act_participants(id='<act id>'); for the acts an entity "
    "takes part in call entity_acts(id='<entity id>'); see " + GUIDE + "."
)


def relation_search_note(
    db,
    relation_type=None,
    relation_value=None,
    origin_id=None,
    destination_id=None,
    dates_in=None,
    name_filters=False,
) -> str:
    """Why a relation search is empty: not in the view, or not in the database.

    ``name_filters`` says the search also filtered on the parties' names,
    which the underlying table cannot check.
    """
    relations = db.get_table("relations")
    conditions = []
    if relation_type:
        conditions.append(relations.c.the_type.like(relation_type))
    if relation_value:
        conditions.append(relations.c.the_value.like(relation_value))
    if origin_id:
        conditions.append(relations.c.origin == origin_id)
    if destination_id:
        conditions.append(relations.c.destination == destination_id)
    if dates_in and len(dates_in) == 2:
        after, before = dates_in
        if after:
            conditions.append(relations.c.the_date > after)
        if before:
            conditions.append(relations.c.the_date < before)
    with db.session() as session:
        n = _count(session, relations, conditions)
    if n:
        scope = " (ignoring the name filters)" if name_filters else ""
        return f"{n} relations match in the database{scope} but none is returned by this tool. {_HIDDEN_RELATIONS}"
    return (
        "No relation matches these filters. Relation types and values are data-dependent: "
        "call find_relations without relation_type to sample them."
    )


def entity_relation_note(db, entity_id: str, direction: str = "both", relation_type=None) -> str:
    """Why ``entity_relations`` is empty for one entity."""
    entities = db.get_table("entities")
    relations = db.get_table("relations")
    with db.session() as session:
        if not _count(session, entities, [entities.c.id == entity_id]):
            return f"entity '{entity_id}' not found in this database."
        sides = []
        if direction in ("out", "both"):
            sides.append(relations.c.origin == entity_id)
        if direction in ("in", "both"):
            sides.append(relations.c.destination == entity_id)
        conditions = [or_(*sides)]
        if relation_type:
            conditions.append(relations.c.the_type.like(relation_type))
        n = _count(session, relations, conditions)
        by_type = session.execute(
            select(relations.c.the_type, func.count()).where(and_(*conditions)).group_by(relations.c.the_type)
        ).all()
    if not n:
        return f"entity '{entity_id}' exists but has no relation" + (" of this type" if relation_type else "") + "."
    counted = ", ".join(f"{the_type} ({count})" for the_type, count in by_type)
    return f"entity '{entity_id}' has {n} relation(s) that this tool does not show: {counted}. {_HIDDEN_RELATIONS}"


__all__ = [
    "GUIDE",
    "attribute_search_note",
    "closest",
    "entities_with",
    "entity_relation_note",
    "ids_note",
    "missing_types",
    "name_note",
    "quote_list",
    "relation_search_note",
    "type_note",
    "type_values_note",
]
