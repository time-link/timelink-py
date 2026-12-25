"""Discovery tools: list_projects, list_databases, db_info, db_schema, scan_mhk_home."""

from __future__ import annotations

from timelink.mcp.context import get_context
from timelink.mcp.errors import tool_errors as _wrapped
from timelink.mcp.tools.identity import identity_summary

#: users listed by name in the db_info note before "..." takes over
_NOTE_USERS = 8


def list_projects(directory: str | None = None) -> dict:
    """List the Timelink projects under the configured home.

    Projects are detected structurally — a ``.timelink-project``
    marker, ``database/``, ``structures/`` or ``sources/`` child
    directory — not from database files, so projects whose sources
    were never imported appear too (``has_database`` and ``databases``
    show the gap). Each entry carries its layout, the databases found
    inside it and, for git-submodule subprojects, the enclosing
    project (``inside``).

    Args:
        directory: search this root instead of the configured one.

    Returns:
        ``{root, projects: [{name, path, relative_path, marker,
        has_database, has_structures, has_sources, inside,
        databases: [{name, path}]}], project_count,
        databases_without_project}``.
    """
    return get_context().databases.list_projects(directory=directory)


def list_databases(db_type: str | None = None, directory: str | None = None) -> dict:
    """List the Timelink databases available on this machine.

    The configured root (the timelink home, by default) is searched
    recursively, so databases of every project under a multi-project home
    are listed, each annotated with its ``project``.

    Args:
        db_type: ``sqlite``, ``postgres`` or ``all``; None uses the
            server's configured default engine.
        directory: sqlite only — search this root instead of the
            configured one (listing only; connecting uses the
            configured root or an absolute path).

    Returns:
        ``{default_db_type, sqlite_root?, databases: [{name, project?,
        db_type, path?}]}``.
    """
    return get_context().databases.list_databases(db_type=db_type, directory=directory)


def db_info(database: str) -> dict:
    """Report what is in one database: row counts, entity classes, views, version,
    and how much of it is identified.

    The "what is in this database" entry point — call it after
    ``list_databases`` and before ``db_schema``. The ``identity`` block
    counts the real entities and links by user and status; the ``note``
    reads the row counts the way the data means them (persons are
    occurrences).

    Args:
        database: database name as shown by ``list_databases``; when the
            same name exists in several projects, use the qualified
            ``project/name`` form or a path.

    Returns:
        ``{database, db_type, tables, entity_classes, views, version,
        kleio_server_attached, identity, note}``.
    """
    db = get_context().databases.get(database)
    tables = [{"name": name, "rows": count} for name, count in db.table_row_count()]
    try:
        version = db.get_database_version()
    except Exception:  # alembic_version table may be absent on partial dbs
        version = None
    identity = identity_summary(db)
    return {
        "database": database,
        "db_type": db.db_type,
        "tables": tables,
        "entity_classes": db.get_models_ids(),
        "views": db.view_names(),
        "version": version,
        "kleio_server_attached": db.get_kleio_server() is not None,
        "identity": identity,
        "note": _identity_note(tables, identity),
    }


def _identity_note(tables: list[dict], identity: dict | None) -> str | None:
    """Say what the person and real entity counts mean, in one sentence."""
    if identity is None:
        return None
    persons = next((table["rows"] for table in tables if table["name"] == "persons"), 0)
    broken = identity["identification_missing_destination"]
    tail = (
        f"{broken} of {identity['identification_relations']} identity assertions point to an "
        "entity missing from this database. Identity: entity_identity / find_real_entities; "
        "guide: timelink_guide(topic='linking')."
    )
    if not identity["real_entities"]:
        return f"Persons are source occurrences, not people: {persons} person rows and nothing identified here. {tail}"
    users = [f"'{user}' ({count})" for user, count in identity["real_entities_by_user"].items()]
    more = f" and {len(users) - _NOTE_USERS} others" if len(users) > _NOTE_USERS else ""
    return (
        f"Persons are source occurrences, not people: {persons} person rows against "
        f"{identity['real_entities']} real entities (by user: {', '.join(users[:_NOTE_USERS])}{more}). {tail}"
    )


def db_schema(database: str, model_or_table: str | None = None) -> dict:
    """Describe one entity class / table / view, or list the group→model mapping.

    Without ``model_or_table``, returns the Kleio-group → ORM-class
    mapping, which tells the agent which ``entity_type`` values and which
    attribute-bearing groups exist. The conceptual model and query recipes
    are the ``structure`` topic of ``timelink_guide``.

    Args:
        database: database name as shown by ``list_databases``.
        model_or_table: entity class id (``person``), table name
            (``persons``) or view name (``nrelations``).
    """
    db = get_context().databases.get(database)
    if model_or_table is None:
        mapping = [{"group": group, "table": table, "model": model} for group, table, model in db.describe(None)]
        return {"database": database, "group_model_mapping": mapping}

    try:
        columns = db.get_columns(model_or_table)
    except ValueError:
        available = sorted(set(db.get_models_ids()) | set(db.view_names()) | set(db.db_table_names()))
        raise ValueError(
            f"'{model_or_table}' is not a known entity class, table or view "
            f"of database '{database}'. Available: {available}"
        ) from None

    described = [
        {
            "name": col.name,
            "type": str(col.type),
            "nullable": getattr(col, "nullable", None),
            "primary_key": bool(getattr(col, "primary_key", False)),
            "foreign_keys": [fk.target_fullname for fk in getattr(col, "foreign_keys", [])],
        }
        for col in columns
    ]
    return {"database": database, "target": model_or_table, "columns": described}


def scan_mhk_home(mhk_home: str | None = None) -> dict:
    """Inspect a legacy MHK home and report what a migration would do.

    Read-only advisory view of `timelink migrate mhk --dry-run`: for
    each project under the home's ``sources/`` (nested git-submodule
    subprojects included) it reports the identification files it has,
    how the migration takes its identifications and what it does with
    them, in ``link_plan`` in so many words, and the MHK users attached
    to it; users are listed with level, database and whether a password
    is set — **password hashes are never returned**.

    ``link_strategy`` is ``exports`` when the project has identification
    files: they are imported, then the result is compared with the MHK
    database, and what the files left behind is offered for import
    straight from it; ``mariadb`` when it has none and MHK is installed
    (whatever identifications it has are in the database, and are offered
    the same way); ``none`` otherwise. Use this to advise a user planning
    a migration; the migration itself is a CLI operation, not a tool (see
    the ``linking`` guide).

    ``ident_from`` gives, per identification file, the MHK database and
    user it says it was generated from, and ``ident_from_other`` the files
    that come from none of the MHK users of the project: in an old home a
    file is often from a database, or a user, that no longer exists, and
    the migration then reports the identifications of the current database
    as missing.

    ``registry_plan`` is there for a project whose name the machine
    project registry has for another folder, as it often does for MHK
    projects: ``{path, legacy_name}``, where ``legacy_name`` is the name
    that entry gets, ``mhk-<name>``, when the folder is in the MHK home —
    the migrated project takes the plain name — or None when it is
    anywhere else, and the migrated project then stays out of the
    registry. It is what the migration does to the standard registry for
    a migration to ``~/timelink-home``.

    Args:
        mhk_home: path to the MHK home; None uses the installed MHK
            home of this machine (``~/.mhk`` pointer).

    Returns:
        ``{mhk_home, projects: [{name, path, inside, ident_exports,
        ident_from, ident_from_other, registry_plan, link_strategy,
        link_plan, users, dbnames}], users: [{name, level, dbname,
        sources_base_dir, password_set}], mariadb_available}``.
    """
    from pathlib import Path

    from timelink.mhk.migrate import (
        _link_strategy,
        _project_mhk_users,
        files_from_elsewhere,
        link_plan,
        registry_outlook,
        scan_mhk_home as scan,
    )
    from timelink.mhk.utilities import get_mhk_env, is_mhk_installed

    if mhk_home is None:
        if not is_mhk_installed():
            raise ValueError("no mhk_home given and MHK is not installed on this machine")
        env = get_mhk_env() or {}
        mhk_home = env.get("HOST_MHK_HOME") or env.get("mhk_home_dir")
        if not mhk_home:
            raise ValueError("could not determine the installed MHK home; pass mhk_home explicitly")

    home_path = Path(mhk_home).expanduser()
    if not home_path.is_dir():
        raise ValueError(f"mhk_home does not exist: {home_path}")

    result = scan(home_path)
    for user in result["users"]:
        # never expose password material through the tool interface
        user["password_set"] = bool(user.pop("password_hash"))
    for project in result["projects"]:
        project["link_strategy"] = _link_strategy(project, "auto", result["mariadb_available"])
        project["link_plan"] = link_plan(project["link_strategy"], project)
        project["ident_from_other"] = files_from_elsewhere(project["ident_from"], _project_mhk_users(project, result))
        plan = registry_outlook(
            project["name"], Path("~/timelink-home").expanduser() / "projects" / project["name"], home_path, None
        )
        if plan:
            project["registry_plan"] = plan
    return result


def register(mcp) -> None:
    """Attach this module's tools to the FastMCP server."""
    mcp.tool(
        name="scan_mhk_home",
        description=(
            "Inspect a legacy MHK home (read-only) and report what a migration "
            "to a Timelink home would do: the projects under its sources/ "
            "(with the identification files each one has and where each says it "
            "was generated from — ident_from, and ident_from_other for the files "
            "from another MHK database or user than the project's, common in old "
            "homes — the link-migration strategy exports|mariadb|none and "
            "link_plan, a sentence on how its identifications are taken: the "
            "files first, then a comparison with the MHK database that offers to "
            "import what the files left behind; and registry_plan for a project "
            "whose name the project registry has for another folder: the entry of "
            "a folder of this MHK home is renamed mhk-<name> and the migrated "
            "project takes the plain name, an entry of any other folder is left "
            "and the migrated project stays unregistered) "
            "and the MHK users with their levels and databases — password hashes "
            "are never returned. Use it to advise on migration; running the "
            "migration is a CLI command (timelink migrate mhk), not a tool — see "
            "the linking guide. Params: mhk_home (path; default: the installed "
            "MHK home of this machine)."
        ),
    )(_wrapped(scan_mhk_home))
    mcp.tool(
        name="list_projects",
        description=(
            "List the Timelink projects under the configured home plus every "
            "project registered on this machine (timelink project add); entries "
            "carry source: home|registry. "
            "Projects are detected structurally (a .timelink-project marker or a "
            "database/, structures/ or sources/ child directory), not from "
            "database files, so projects without a database yet are listed too "
            "— start here when orienting in a home; use list_databases for the "
            "databases themselves. Each entry carries layout flags, the "
            "databases found inside the project and, for git-submodule "
            "subprojects, the enclosing project (inside). Params: directory "
            "(overrides the search root for this listing)."
        ),
    )(_wrapped(list_projects))
    mcp.tool(
        name="list_databases",
        description=(
            "List the Timelink databases available on this machine. The configured "
            "timelink home is searched recursively, so every project of a "
            "multi-project home appears, each with its project annotation. Start "
            "here; pass a `database` name (or 'project/name' when ambiguous) from "
            "the result to every other tool. Params: db_type "
            "(sqlite|postgres|all, default from server config), directory (sqlite "
            "only, overrides the search root for this listing)."
        ),
    )(_wrapped(list_databases))
    mcp.tool(
        name="db_info",
        description=(
            "Report the contents of one database: row counts per table, entity "
            "classes, views, alembic version, whether a Kleio server is attached, "
            "and an identity summary (real entities and links by user and status). "
            "Read its note: it says what the counts mean (persons are source "
            "occurrences). The 'what is in this database' entry point; the guide "
            "behind it is timelink_guide. The database parameter accepts the name, "
            "'project/name' when the name exists in several projects, or a path."
        ),
    )(_wrapped(db_info))
    mcp.tool(
        name="db_schema",
        description=(
            "Describe one entity class, table or view (columns and types), or — "
            "when called without model_or_table — list the Kleio-group to "
            "ORM-class mapping, which shows valid entity_type values and "
            "attribute-bearing groups. The conceptual model and the query "
            "recipes are in timelink_guide(topic='structure')."
        ),
    )(_wrapped(db_schema))
