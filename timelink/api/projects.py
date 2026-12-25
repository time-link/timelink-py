"""Discovery and creation of Timelink projects in a home directory.

A project is the association of a set of Kleio sources with a database
(see the ``timelink_home`` reference in timelink-docs). Normally that
association lives in a directory of the filesystem, which is what this
module discovers: a directory below the search root that carries a
``.timelink-project`` marker, or has a ``database/``, ``structures/``
or ``sources/`` child, is a project. Discovery based on database files
alone (``get_sqlite_databases``) misses projects whose sources were
never imported — those appear here too, with ``has_database`` showing
the gap. A ``.timelink-home`` marker instead identifies a multi-project
home container, which is never a project itself.

Every documented home layout is covered by walking the one root:
single project (the root has the project layout), multi-project
(``projects/<project>/database/sqlite`` plus ``system``), project with
git-submodule subprojects (nested in a parent project's ``sources/``,
reported with ``inside`` set) and legacy MHK (``sources/<project>``).

The web application keeps its own project registry (``Project`` model
in the users database, which can also represent distributed projects
through ``databaseURL`` / ``kleioServerURL``); ``TimelinkWebApp``
feeds it from this filesystem discovery. Projects without a directory
(only reachable through the registry) are invisible here by design.
"""

from __future__ import annotations

import json
import logging
import os
import tempfile
from datetime import datetime
from pathlib import Path

logger = logging.getLogger(__name__)

PROJECT_MARKER = ".timelink-project"
HOME_MARKER = ".timelink-home"
STRICT_SUBDIRS = ("database", "structures")  # unambiguous project layout
LOOSE_SUBDIRS = ("sources",)  # Kleio sources not imported yet; not proof at the root

# Subdirectories scaffolded by create_project, each with a README
# placeholder so the layout survives in git (empty directories do not):
# (subdirectory, README title, README text).
CREATED_SUBDIRS = (
    ("database/sqlite", "SQLite databases", "SQLite database files of this project."),
    ("inferences", "Inferences", "Information deduced from the sources (for instance, same-as identifications)."),
    ("notebooks", "Notebooks", "Analysis notebooks for this project."),
    (
        "sources",
        "Kleio sources",
        "Kleio source files (`.cli`, `.kleio`), their XML translations and translation reports (`.rpt`).",
    ),
    ("structures", "Structures", "Kleio structure files describing the internal structure of the historical sources."),
)

# Never walked into (nothing nests there that can be a project).
PRUNE_NAMES = {"database", "structures", "notebooks", "__pycache__", "node_modules"}
# Multi-project home infrastructure, not a project (direct child of the root).
HOME_INFRASTRUCTURE = {"system"}


def _readme_text(title: str, readme: str) -> str:
    return f"# {title}\n\n{readme}\n"


def is_scaffold_readme(path: str | Path) -> bool:
    """Whether ``path`` is a README.md still exactly as the scaffold writes it.

    :func:`create_project` and :func:`upgrade_project` put a placeholder in
    each project subdirectory they create; a README edited since then, or
    one that came from somewhere else, is not one of those.

    Args:
        path: the file to check.

    Returns:
        True if ``path`` is the README.md of a scaffolded subdirectory
        and its text was never changed.
    """
    path = Path(path)
    if path.name != "README.md":
        return False
    for sub, title, readme in CREATED_SUBDIRS:
        if path.parent.name == Path(sub).name:
            try:
                return path.read_text(encoding="utf-8") == _readme_text(title, readme)
            except (OSError, UnicodeDecodeError):
                return False
    return False


def project_layout(path: Path) -> dict:
    """Structural facts of one candidate directory (no walking).

    Returns ``{marker, home_marker, has_database, has_structures,
    has_sources}``; all False for a missing or unreadable directory.
    """
    try:
        children = {entry.name for entry in os.scandir(path) if entry.is_dir()}
    except OSError:
        return {
            "marker": False,
            "home_marker": False,
            "has_database": False,
            "has_structures": False,
            "has_sources": False,
        }
    return {
        "marker": (path / PROJECT_MARKER).is_file(),
        "home_marker": (path / HOME_MARKER).is_file(),
        "has_database": "database" in children,
        "has_structures": "structures" in children,
        "has_sources": "sources" in children,
    }


def is_project_layout(layout: dict) -> bool:
    """A project directory: marker or project subdirectories, and not a
    home container (``.timelink-home`` marks multi-project homes)."""
    if layout["home_marker"]:
        return False
    return layout["marker"] or layout["has_database"] or layout["has_structures"] or layout["has_sources"]


def is_strict_project_layout(layout: dict) -> bool:
    """The stricter rule applied to the search root itself: a bare
    ``sources/`` child at the root is the legacy-MHK container of
    projects, not a project of its own."""
    if layout["home_marker"]:
        return False
    return layout["marker"] or layout["has_database"] or layout["has_structures"]


def is_project(path: Path) -> bool:
    """Structural test: is this directory a Timelink project?"""
    return is_project_layout(project_layout(path))


def home_is_project(root: Path) -> bool:
    """Whether the root is itself a single-project home layout."""
    return is_strict_project_layout(project_layout(root))


def discover_projects(root: Path) -> list[dict]:
    """Walk the root and describe every project directory below it.

    Returns one entry per project, sorted by ``relative_path``:
    ``{name, path, relative_path, marker, has_database, has_structures,
    has_sources, inside}`` where ``inside`` is the relative path of the
    nearest enclosing project (None for top-level projects).
    """
    projects: list[dict] = []
    root = root.expanduser()
    if not root.is_dir():
        return projects

    stack: list[tuple[Path, str | None]] = [(root, None)]  # (directory, enclosing project)
    while stack:
        directory, inside = stack.pop()
        is_root = directory == root
        layout = project_layout(directory)
        relative = directory.relative_to(root).as_posix()
        enclosing = inside
        if not is_root and is_project_layout(layout):
            projects.append(
                {
                    "name": directory.name,
                    "path": str(directory),
                    "relative_path": relative,
                    **layout,
                    "inside": inside,
                }
            )
            enclosing = relative
        try:
            children = [entry for entry in os.scandir(directory) if entry.is_dir() and not entry.is_symlink()]
        except OSError:
            continue
        for entry in children:
            if entry.name.startswith(".") or entry.name in PRUNE_NAMES:
                continue
            if is_root and entry.name in HOME_INFRASTRUCTURE:
                continue
            stack.append((Path(entry.path), enclosing))
    return sorted(projects, key=lambda project: project["relative_path"])


def get_timelink_projects(directory_path: str | Path | None = None) -> list[dict]:
    """List the Timelink projects in a home directory.

    The counterpart of :func:`timelink.api.database_sqlite.get_sqlite_databases`
    for projects: structural discovery, so projects without a database
    yet are listed. See :func:`discover_projects` for the entry shape.

    Args:
        directory_path: the timelink home to search; None searches the
            current working directory (as the CLI does). ``~`` and
            ``~user`` prefixes are expanded.
    """
    root = Path(directory_path or os.getcwd()).expanduser()
    return discover_projects(root)


def create_project(name: str, home: str | Path | None = None, *, force: bool = False) -> dict:
    """Scaffold a new Timelink project in a home directory.

    Creates ``<home>/projects/<name>`` with the project layout
    (``sources``, ``structures``, ``database/sqlite``, ``inferences``,
    ``notebooks``) and the ``.timelink-project`` marker; the home root
    gets the ``.timelink-home`` marker when it does not have it yet,
    and ``system/database/sqlite`` when the home is created from scratch.
    The result is discoverable by :func:`discover_projects` and
    recognized by ``KleioServer.find_local_kleio_home``.

    Args:
        name: name of the project; used as the directory name, so it
            must be a plain directory name (no path separators, not
            starting with a dot).
        home: the timelink home root; None uses the current working
            directory, as the CLI does. The home is created when
            missing. Must not itself be a project directory.
        force: when the project directory already exists, fill in the
            missing parts instead of raising; the default refuses, so
            an unrelated directory is never taken over silently.

    Returns:
        The created project in the :func:`discover_projects` entry
        shape (``name``, ``path``, layout facts).

    Raises:
        ValueError: invalid project name, or the home is itself a
            project directory, or the target path exists and is not a
            directory.
        FileExistsError: the project directory already exists and
            ``force`` is False.
    """
    if not name or name in (".", "..") or name.startswith(".") or "/" in name or "\\" in name:
        raise ValueError(f"invalid project name: {name!r} (must be a plain directory name)")
    root = Path(home) if home is not None else Path.cwd()
    if home_is_project(root):
        raise ValueError(
            f"{root} is itself a project directory; use its parent or a dedicated home as the timelink home"
        )
    home_existed = root.is_dir()
    project_dir = root / "projects" / name
    if project_dir.exists() and not project_dir.is_dir():
        raise ValueError(f"{project_dir} exists and is not a directory")
    if project_dir.is_dir() and not force:
        raise FileExistsError(f"project directory already exists: {project_dir} (use force to fill in missing parts)")
    for sub, title, readme in CREATED_SUBDIRS:
        (project_dir / sub).mkdir(parents=True, exist_ok=True)
        readme_path = project_dir / sub / "README.md"
        if not readme_path.exists():
            readme_path.write_text(_readme_text(title, readme), encoding="utf-8")
    marker = project_dir / PROJECT_MARKER
    if not marker.exists():
        marker.touch()
    if not (root / HOME_MARKER).exists():
        (root / HOME_MARKER).touch()
    if not home_existed:
        # users+projects database directory, per the timelink-home layout
        (root / "system" / "database" / "sqlite").mkdir(parents=True, exist_ok=True)
    return {"name": name, "path": str(project_dir), **project_layout(project_dir)}


def upgrade_project(path: str | Path) -> dict:
    """Bring an existing Timelink project up to the current layout.

    Creates the standard project subdirectories that are missing
    (``sources``, ``structures``, ``database/sqlite``, ``inferences``,
    ``notebooks``), with a README placeholder in each one newly
    created, and adds the ``.timelink-project`` marker when absent.
    Existing directories and files are never touched: no README is
    added to a ``sources/`` that already exists, and the home root is
    left alone (no ``.timelink-home`` marker, no ``system/``
    infrastructure). Works on every layout the discovery recognizes,
    including legacy MHK projects under ``sources/<project>``.

    Args:
        path: the project directory to upgrade. It must already be
            recognized as a project (marker, or a ``database/``,
            ``structures/`` or ``sources/`` child); the upgrade is
            refused otherwise — use :func:`create_project` for new
            projects.

    Returns:
        The project in the :func:`discover_projects` entry shape, plus
        ``created``: the relative paths (subdirectories and the
        marker) that this call created; empty when the project was
        already up to date.

    Raises:
        ValueError: the path is not a directory, or is not recognized
            as a Timelink project.
    """
    project_dir = Path(path)
    if not project_dir.is_dir():
        raise ValueError(f"{project_dir} is not a directory")
    if not is_project(project_dir):
        raise ValueError(
            f"{project_dir} is not a Timelink project (no {PROJECT_MARKER} marker and no "
            "database/, structures/ or sources/ child); create new projects with `timelink create local`"
        )
    created: list[str] = []
    for sub, title, readme in CREATED_SUBDIRS:
        sub_dir = project_dir / sub
        if sub_dir.exists() and not sub_dir.is_dir():
            raise ValueError(f"{sub_dir} exists and is not a directory")
        existed = sub_dir.is_dir()
        sub_dir.mkdir(parents=True, exist_ok=True)
        if not existed:
            created.append(sub)
            readme_path = sub_dir / "README.md"
            if not readme_path.exists():
                readme_path.write_text(_readme_text(title, readme), encoding="utf-8")
    marker = project_dir / PROJECT_MARKER
    if not marker.exists():
        marker.touch()
        created.append(PROJECT_MARKER)
    return {
        "name": project_dir.name,
        "path": str(project_dir),
        "created": created,
        **project_layout(project_dir),
    }


def project_dirs(root: Path) -> set[Path]:
    """Paths of the project directories below the root (root excluded)."""
    return {Path(project["path"]) for project in discover_projects(root)}


def known_projects(root: Path) -> set[Path]:
    """Project directories of the root, plus the root itself when the
    home is a single-project layout (strict rule)."""
    known = project_dirs(root)
    if home_is_project(root):
        known.add(root)
    return known


def nearest_project(path: Path, root: Path, known: set[Path]) -> Path | None:
    """The nearest ancestor of ``path`` (itself included, root included)
    that is one of the ``known`` project directories; None when the
    path is outside every project."""
    try:
        parts = path.relative_to(root).parts
    except ValueError:
        return None
    for depth in range(len(parts), -1, -1):
        ancestor = root.joinpath(*parts[:depth])
        if ancestor in known:
            return ancestor
    return None


def project_for(path: Path, root: Path, known: set[Path] | None = None) -> str | None:
    """The project a path belongs to: the name of the nearest ancestor
    directory discovered as a project. In a single-project home (the
    root itself has the project layout) that is the root's name; paths
    under home infrastructure such as ``system`` or otherwise outside
    any project get None.
    """
    known = known_projects(root) if known is None else known
    nearest = nearest_project(path.parent, root, known)
    return nearest.name if nearest is not None else None


# ---------------------------------------------------------------------------
# Project registry — projects scattered anywhere on the machine
#
# Filesystem discovery covers one home at a time; research projects often
# live in several places (a Kleio home, git checkouts under ~/develop, an
# external volume). The registry is the machine-level list of known
# projects: a small JSON file under ~/.timelink (see the ``timelink_home``
# reference in timelink-docs). Consumers such as the MCP server union it
# with home discovery, so ``project/name`` database references work for
# registered projects outside the configured home.

DEFAULT_REGISTRY = Path("~/.timelink/projects.json")


def _registry_file(registry_path: str | Path | None) -> Path:
    return Path(registry_path).expanduser() if registry_path else DEFAULT_REGISTRY.expanduser()


def read_registry(registry_path: str | Path | None = None) -> dict[str, dict]:
    """The registry as ``{name: entry}``; empty when absent or unreadable."""
    file = _registry_file(registry_path)
    try:
        entries = json.loads(file.read_text())
    except FileNotFoundError:
        return {}
    except (OSError, ValueError) as exc:
        logger.warning("Ignoring unreadable project registry %s: %s", file, exc)
        return {}
    if not isinstance(entries, dict):
        logger.warning("Ignoring malformed project registry %s", file)
        return {}
    return {str(name): dict(entry) for name, entry in entries.items() if isinstance(entry, dict)}


def _write_registry(entries: dict[str, dict], registry_path: str | Path | None) -> None:
    file = _registry_file(registry_path)
    file.parent.mkdir(parents=True, exist_ok=True)
    tmp = file.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(entries, indent=2, sort_keys=True) + "\n")
    os.replace(tmp, file)  # atomic within the same directory


def registered_projects(registry_path: str | Path | None = None) -> list[dict]:
    """Registered projects sorted by name: ``{name, path, registered_at}``."""
    return [dict(entry, name=name) for name, entry in sorted(read_registry(registry_path).items())]


def register_project(path: str | Path, name: str | None = None, registry_path: str | Path | None = None) -> dict:
    """Register a project directory in the machine registry.

    The directory must have a project layout (``.timelink-project`` marker
    or a ``database/``, ``structures/`` or ``sources/`` child). The name
    defaults to the directory's basename and must not contain ``/`` — it
    becomes the ``project`` part of ``project/name`` database references.
    Re-registering an existing path refreshes its entry instead of
    duplicating it.

    Raises:
        ValueError: when the path is not a project, or the name is empty,
            contains ``/``, or is already taken by a different path.
    """
    directory = Path(path).expanduser().resolve()
    if not directory.is_dir():
        raise ValueError(f"not a directory: {directory}")
    if not is_project(directory):
        raise ValueError(
            f"{directory} is not a timelink project: expected a {PROJECT_MARKER} "
            "marker or a database/, structures/ or sources/ subdirectory"
        )
    project_name = (name or directory.name).strip()
    if not project_name or "/" in project_name:
        raise ValueError(f"invalid project name: {project_name!r}")

    entries = read_registry(registry_path)
    for existing_name, entry in entries.items():
        if Path(entry.get("path", "")).resolve() == directory and existing_name != project_name:
            del entries[existing_name]  # re-registration under a new name
            break
    if project_name in entries and Path(entries[project_name].get("path", "")).resolve() != directory:
        raise ValueError(
            f"project name '{project_name}' already registered for "
            f"{entries[project_name].get('path')}; unregister it first or choose another name"
        )
    entry = {
        "name": project_name,
        "path": str(directory),
        "registered_at": datetime.now().isoformat(timespec="seconds"),
    }
    # drop stale entries pointing at the same directory under other names
    entries = {
        existing_name: existing
        for existing_name, existing in entries.items()
        if Path(existing.get("path", "")).resolve() != directory
    }
    entries[project_name] = entry
    _write_registry(entries, registry_path)
    logger.info("Registered project %s at %s", project_name, directory)
    return entry


def unregister_project(name_or_path: str, registry_path: str | Path | None = None) -> dict | None:
    """Remove a project from the registry by name or path.

    Returns the removed entry, or None when nothing matched. The project
    directory itself is untouched.
    """
    entries = read_registry(registry_path)
    target = Path(name_or_path).expanduser()
    removed = None
    for existing_name, entry in list(entries.items()):
        if existing_name == name_or_path or (
            target.is_absolute() and Path(entry.get("path", "")).resolve() == target.resolve()
        ):
            removed = dict(entry, name=existing_name)
            del entries[existing_name]
    if removed is not None:
        _write_registry(entries, registry_path)
        logger.info("Unregistered project %s", removed["name"])
    return removed


def rename_registered_project(name: str, new_name: str, registry_path: str | Path | None = None) -> dict:
    """Give a registered project another name; its folder is not touched.

    Returns the entry, under its new name. The migration of an MHK home
    renames with it the entry of a project's MHK folder to ``mhk-<name>``,
    so that the migrated project can have the plain name.

    Raises:
        ValueError: when no entry is called ``name``, or ``new_name`` is
            empty, contains ``/`` or is taken by another folder.
    """
    new_name = new_name.strip()
    if not new_name or "/" in new_name:
        raise ValueError(f"invalid project name: {new_name!r}")
    entries = read_registry(registry_path)
    if name not in entries:
        raise ValueError(f"project '{name}' is not registered")
    entry = dict(entries[name], name=new_name)
    folder = Path(entry.get("path", "")).resolve()
    if new_name != name and new_name in entries:
        if Path(entries[new_name].get("path", "")).resolve() != folder:
            raise ValueError(f"project name '{new_name}' already registered for {entries[new_name].get('path')}")
        del entries[new_name]  # the same folder, registered under both names
    del entries[name]
    entries[new_name] = entry
    _write_registry(entries, registry_path)
    logger.info("Registered project %s is now named %s", name, new_name)
    return entry


def maybe_register_project(path: str | Path, registry_path: str | Path | None = None) -> dict | None:
    """Auto-register a project, silently, when that is clearly wanted.

    Used by interactive entry points (``TimelinkNotebook``): registers the
    project unless auto-registration is disabled (``TIMELINK_AUTO_REGISTER``
    falsy), the path is a temporary directory or a test-fixture home
    (``timelink-home``), or the directory has no project layout. Never
    raises — failures are logged and swallowed.
    """
    if os.environ.get("TIMELINK_AUTO_REGISTER", "1").lower() in ("0", "false", "no"):
        return None
    directory = Path(path).expanduser()
    try:
        # resolve both sides: on macOS gettempdir() is /var/folders/...
        # while resolved paths become /private/var/folders/... — the
        # unresolved comparison never matched, disabling this guard there
        if directory.resolve().is_relative_to(Path(tempfile.gettempdir()).resolve()):
            return None
    except OSError:  # pragma: no cover - resolve on odd paths
        return None
    if any(part == "timelink-home" for part in directory.parts):
        return None
    try:
        return register_project(directory, registry_path=registry_path)
    except ValueError as exc:
        logger.debug("Not auto-registering %s: %s", directory, exc)
        return None
