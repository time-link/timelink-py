"""Console script for timelink.

Provides basic mhk manager functionality, setup and launch of timelink projects, and launch point for the webapp.

Run with  python -m timelink.cli

"""

import os
import platform
import shlex
import socket
import subprocess
import sys
from pathlib import Path

import docker
import typer
from typing import Optional

from timelink import get_latest_version, migrations, version
from timelink.api.database import (
    TimelinkDatabase,
    get_postgres_dbnames,
    get_postgres_url,
    get_sqlite_databases,
    get_sqlite_url,
)
from timelink.kleio.kleio_server import KleioServer, find_free_port
from timelink.mhk.utilities import get_mhk_env, get_mhk_info, is_mhk_installed
from timelink.api.projects import CREATED_SUBDIRS
from timelink.api.projects import create_project as scaffold_project
from timelink.api.projects import upgrade_project

# get the current directory
# this is used to find the alembic.ini file
# and the migrations folder
# ROOT_PATH = Path(__file__).parent.parent
current_working_directory = os.getcwd()
SINGLE_PROJECT_DIRECTORY_REPO = "https://github.com/time-link/timelink-project-template.git"
MULTI_PROJECT_DIRECTORY_REPO = "https://github.com/time-link/timelink-home-template.git"
TIMELINK_ENV_PATH = Path.home() / ".timelink" / ".env"
DEFAULT_TIMELINK_HOME = Path("~/timelink-home").expanduser()

# We use Typer https://typer.tiangolo.com
app = typer.Typer(help=f"Timelink and MHK manager {version}")
mhk_app = typer.Typer()
app.add_typer(mhk_app, name="mhk", help="MHK legacy manager")
db_app = typer.Typer()
app.add_typer(db_app, name="db", help="Database manager")
create_app = typer.Typer()
app.add_typer(create_app, name="create", help="Create new project")
migrate_app = typer.Typer()
app.add_typer(migrate_app, name="migrate", help="Migrate legacy data to Timelink")
start_app = typer.Typer()
app.add_typer(start_app, name="start", help="Initiate new project, or the web interface.")


def cli_header():
    typer.echo("Timelink and MHK manager")
    typer.echo(f"{current_working_directory}")


# ================================================
# Project registry commands
# ================================================

project_app = typer.Typer()
app.add_typer(project_app, name="project", help="Project registry manager")


@project_app.command("add")
def project_add_cmd(
    path: str = typer.Argument(..., help="Path of the project directory"),  # noqa: B008
    name: str = typer.Option(None, help="Registry name (default: directory name)"),  # noqa: B008
):
    """Register a project in the machine registry (~/.timelink/projects.json)"""
    from timelink.api.projects import register_project

    entry = register_project(path, name=name)
    typer.echo(f"Registered {entry['name']} -> {entry['path']}")


@project_app.command("remove")
def project_remove_cmd(
    name_or_path: str = typer.Argument(..., help="Registry name or project path"),  # noqa: B008
):
    """Remove a project from the registry (the directory is untouched)"""
    from timelink.api.projects import unregister_project

    removed = unregister_project(name_or_path)
    if removed is None:
        typer.echo(f"No registered project matches '{name_or_path}'")
    else:
        typer.echo(f"Unregistered {removed['name']} ({removed['path']})")


@project_app.command("list")
def project_list_cmd():
    """List registered projects"""
    from timelink.api.projects import registered_projects

    projects = registered_projects()
    if not projects:
        typer.echo("No projects registered in ~/.timelink/projects.json")
        return
    for entry in projects:
        typer.echo(f" {entry['name']:<32} {entry['path']}")


# ================================================
# Version and update commands
# ================================================


@app.command("version")
def version_cmd(
    check: bool = typer.Option(False, "--check", help="Also ask PyPI for the latest release"),  # noqa: B008
):
    """Show the version of timelink, where it was installed from, and the Kleio server it uses"""
    from timelink import self_update
    from timelink.kleio.kleio_server import get_default_kleio_version

    self_update.suppress_notice()
    typer.echo(f"timelink {version}  (Python {platform.python_version()})")
    typer.echo(f"installed from: {self_update.describe_origin(self_update.install_origin())}")
    kleio = get_default_kleio_version()
    typer.echo(f"Kleio server: {kleio} (image timelinkserver/kleio-server:{kleio}; KLEIO_VERSION overrides it)")
    if check:
        typer.echo(self_update.latest_line(self_update.check_for_update(force=True)))


@app.command("update")
def update_cmd(
    check: bool = typer.Option(
        False, "--check", help="Say whether a new version is available; change nothing"
    ),  # noqa: B008
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the command to run; change nothing"),  # noqa: B008
    extras: Optional[str] = typer.Option(  # noqa: B008
        None, "--extras", help="Extras to install with timelink, comma-separated (default: those installed)"
    ),
):
    """Upgrade timelink to the latest release on PyPI"""
    from timelink import self_update

    self_update.suppress_notice()
    if check:
        typer.echo(self_update.latest_line(self_update.check_for_update(force=True)))
        return
    wanted = [name.strip() for name in extras.split(",") if name.strip()] if extras else None
    try:
        result = self_update.update(extras=wanted, dry_run=dry_run)
    except ValueError as exc:
        typer.echo(f"Error: {exc}", err=True)
        raise typer.Exit(code=1)
    typer.echo("Running: " + shlex.join(result["command"]))
    if dry_run:
        return
    if result["detached"]:
        typer.echo("pip is upgrading timelink in a process of its own; `timelink version` tells in a moment.")
        return
    if result["returncode"] != 0:
        typer.echo(result["output"], err=True)
        typer.echo(f"Error: pip could not upgrade timelink (exit code {result['returncode']}).", err=True)
        raise typer.Exit(code=1)
    if result["after"] is None:
        typer.echo(result["output"])
        typer.echo("The version could not be read after the upgrade; `timelink version` tells.")
        return
    if self_update.upgraded(result):
        typer.echo(f"timelink updated: {result['before'] or 'an unknown version'} -> {result['after']}")
        typer.echo(_after_update_lines(result["kleio"]))
    else:
        typer.echo(f"timelink is still {result['after']}: PyPI has nothing newer.")


def _after_update_lines(kleio: Optional[str]) -> str:
    """What else an upgrade can call for, which pip knows nothing of

    ``kleio`` is the Kleio server the new code asks for, as that code
    says it: the one running is the old one, which cannot know.
    """
    lines = []
    if kleio:
        lines.append(
            f"Kleio server for this version: timelinkserver/kleio-server:{kleio}"
            " (pulled when needed; a server already running keeps its image)."
        )
    lines.extend(
        [
            "If the web application is running, start it again: `timelink start web`.",
            "If this release changed the database schema, bring each database to it: `timelink db upgrade <url>`.",
        ]
    )
    return "\n".join(lines)


# ================================================
# Project setup related commands
# These are used to create and setup the environment for a timelinkk project.
# ================================================


def run_kserver_setup(timelink_path: str, timelink_port: int, database: str):

    # Timelink Information
    local_version = version
    last_version = get_latest_version()
    typer.echo(f"Local Timelink version: {local_version}, latest Timelink version: {last_version}")

    # Timelink Home and Server
    timelink_home = os.path.normpath(KleioServer.find_local_kleio_home(path=timelink_path))
    typer.echo("Timelink Home set to: " + timelink_home)
    env_dir = TIMELINK_ENV_PATH.parent
    env_dir.mkdir(parents=True, exist_ok=True)
    kserver = KleioServer.start(kleio_home=timelink_home, kleio_external_port=str(timelink_port))
    typer.echo("Kleio Server URL: " + kserver.get_url())
    typer.echo("Kleio Server Token: " + kserver.get_token()[0:6])
    typer.echo("Kleio Server Home: " + kserver.get_kleio_home())

    typer.echo(f"Starting Timelink project at: {kserver.get_kleio_home()} on port {kserver.get_url()[-4:]}")

    path_str = str(Path(timelink_home).resolve())
    if sys.platform.startswith("win"):
        path_str = path_str.replace("\\", "\\\\")

    with TIMELINK_ENV_PATH.open("w") as f:
        f.write(f'TIMELINK_HOME="{path_str}"\n')
        f.write(f'TIMELINK_SERVER_URL="{kserver.get_url()}"\n')
        f.write(f'TIMELINK_SERVER_TOKEN="{kserver.get_token()}"\n')
        f.write(f"TIMELINK_DB_TYPE={database}\n")


# ----------------- TIMELINK MULTI PROJECT SETUP (STUB) ------------------------- #


@create_app.command("multiproject")
def create_multiproject(path: Path = Path("timelink-multi-project")):
    typer.echo(f"Getting Timelink multi project structure at: {path}")
    typer.echo(f"Cloning Timelink project template into: {path}")
    try:
        subprocess.run(["git", "clone", MULTI_PROJECT_DIRECTORY_REPO, str(path)], check=True)
        typer.echo("File structure cloned successfully.")
    except subprocess.CalledProcessError:
        typer.echo("Failed to clone the project template.")


@start_app.command("multiproject")
def start_multiproject(path: Path = Path("."), port: Optional[int] = typer.Option(None, "-p", "--port")):
    port = port or 8000
    typer.echo(f"Starting Timelink multiproject at: {path} on port {port}")


# ----------------- TIMELINK SINGLE PROJECT SETUP ------------------------- #


@create_app.command("project")
def create_project(path: Path = Path("timelink-project")):
    typer.echo(f"Getting Timelink single project structure at: {path}")
    typer.echo(f"Cloning Timelink project template into: {path}")
    try:
        subprocess.run(["git", "clone", SINGLE_PROJECT_DIRECTORY_REPO, str(path)], check=True)
        typer.echo("File structure cloned successfully.")
    except subprocess.CalledProcessError:
        typer.echo("Failed to clone the project template.")


# ----------------- TIMELINK LOCAL PROJECT SCAFFOLD ------------------------- #


@create_app.command("local")
def create_local(
    name: str = typer.Argument(..., help="Name of the project"),  # noqa: B008
    home: Optional[Path] = None,
    force: bool = False,
):
    """Create a project locally in a timelink home, without downloading a template.

    Scaffolds <home>/projects/<name> with the standard project layout
    (sources, structures, database/sqlite, inferences, notebooks) and the
    marker files (.timelink-project, .timelink-home), so the result is
    discovered by timelink and found by the Kleio server. Works offline;
    `create project` instead clones a template from GitHub.
    """
    try:
        project = scaffold_project(name, home, force=force)
    except (ValueError, FileExistsError) as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Project {project['name']} created in {project['path']}")
    typer.echo("Project layout:")
    for sub, _, _ in CREATED_SUBDIRS:
        typer.echo(f"  {project['path']}/{sub}")


@create_app.command("upgrade")
def create_upgrade(
    path: Path = typer.Argument(..., help="Path to the existing project directory"),  # noqa: B008
):
    """Upgrade an existing project in place to the current layout.

    Creates the standard project subdirectories that are missing
    (sources, structures, database/sqlite, inferences, notebooks),
    with README placeholders in the ones newly created, and adds the
    .timelink-project marker if absent. Existing files are never
    touched. Works on any project layout timelink recognizes,
    including legacy MHK projects under <mhk-home>/sources/<project>.
    """
    try:
        project = upgrade_project(path)
    except ValueError as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(code=1)
    typer.echo(f"Project {project['name']} at {project['path']}")
    if project["created"]:
        typer.echo("Created:")
        for sub in project["created"]:
            typer.echo(f"  {project['path']}/{sub}")
    else:
        typer.echo("Already up to date.")


# ================================================
# Migration commands
# ================================================


def _files_line(label: str, files: dict) -> str:
    """``label: 12 files, all imported``, or what keeps them from being all imported"""
    count = files["files"]
    line = f"{label}: {count} file{'' if count == 1 else 's'}"
    if count == 0:
        return line
    if files["files_with_problems"] == 0:
        return f"{line}, all imported"
    return (
        f"{line}, {count - files['files_with_problems']} imported complete;"
        f" {files['needs_translation']} to translate, {files['translation_errors']} translated with errors"
        + (f" ({files['aborted']} given up by the Kleio server)" if files.get("aborted") else "")
        + f", {files['not_imported']} not imported, {files['import_errors']} imported with errors"
        + (f", {files['import_failed']} of those crashed on import" if files.get("import_failed") else "")
    )


def _problem_lines(files: dict) -> list[str]:
    """One line per Kleio file that is not in the database complete"""
    lines = []
    for problem in files["problems"]:
        detail = [problem["problem"]]
        if problem["errors"]:
            detail.append(f"{problem['errors']} translation errors")
        if problem["import_errors"]:
            detail.append(f"{problem['import_errors']} import errors")
        lines.append(f"      {problem['path']}: {', '.join(detail)}")
        if problem.get("import_error"):
            lines.append(f"        its import raised: {problem['import_error']}")
        if problem.get("aborted"):
            lines.append(
                "        the Kleio server gave up on it: all after the first error below was not translated."
                " Look there."
            )
            if problem["first_error"]:
                lines.append(f"        {problem['first_error']}")
    if files.get("imported_again"):
        lines.append(
            "      imported again, their real persons perhaps in a file that came later:"
            f" {len(files['imported_again'])}"
        )
    if files["files_with_problems"] > len(files["problems"]):
        more = files["files_with_problems"] - len(files["problems"])
        lines.append(f"      ... and {more} more")
    return lines


def _check_line(check: dict) -> str:
    """How the identifications of one MHK user stand in the migrated database"""
    where = f"MHK database {check['database']}, user {check['user']}"
    if "error" in check:
        return f"identifications in {where}: NOT COMPARED ({check['error']})"
    original, imported = check["original"], check["imported"]
    line = (
        f"identifications in {where}: real entities {imported['real_entities']}/{original['real_entities']},"
        f" links {imported['links']}/{original['links']} imported"
    )
    elsewhere = check["links_to_occurrences_not_in_database"]
    if elsewhere:
        from timelink.mhk.migrate import count_and_noun

        line += (
            f"; {count_and_noun(elsewhere, 'link')} to occurrences that are not in this database"
            f" ({check['links_dangling_in_mhk']} of them dangling in MHK too)"
        )
    if check["missing"]["real_entities"] or check["missing"]["links"]:
        line += "; some are missing, see below"
    return line


def _planned_project_lines(project: dict) -> str:
    from timelink.mhk.migrate import describe_origin, link_plan

    line = f"  {project['name']}  links: {project['link_strategy']}  ident exports: {len(project['ident_exports'])}"
    if project.get("work_files"):
        work = project["work_files"]
        line += "  notebooks: {} file{}, inferences: {}".format(
            work.get("notebooks", 0), "" if work.get("notebooks", 0) == 1 else "s", work.get("inferences", 0)
        )
    if project["users"]:
        line += f"  users: {','.join(project['users'])}"
    lines = [line + f"\n    {link_plan(project['link_strategy'], project)}"]
    for name, origin in project.get("ident_from", {}).items():
        note = f"    identification file {name}: generated from {describe_origin(origin)}"
        if not project["users"]:
            note += "; the project has no MHK user, so nothing is compared with it"
        elif name in project.get("ident_from_other", []):
            note += " — not a database and user of this project"
        lines.append(note)
    if project.get("registry_plan"):
        lines.append(_registry_plan_line(project["name"], project["registry_plan"]))
    return "\n".join(lines)


def _registry_plan_line(name: str, plan: dict) -> str:
    """What the registry has under a project's name, and what the migration does about it"""
    if plan["legacy_name"]:
        return (
            f"    registry: '{name}' is registered for {plan['path']}, a folder of this MHK home;"
            f" the migrated project takes the name and that entry becomes '{plan['legacy_name']}'"
        )
    return (
        f"    registry: '{name}' is registered for {plan['path']}, which is not in this MHK home:"
        " the migrated project will not be registered"
    )


def _migrated_project_lines(project: dict) -> str:
    lines = [f"  {project['name']}"]
    if project.get("already_migrated"):
        lines[0] += "  already migrated, kept"
    if project.get("continued"):
        left = project["continued"]
        parts = [f"{left['sources']} source{'s' if left['sources'] != 1 else ''}"]
        if left.get("identification_files") is not None:
            files = left["identification_files"]
            parts.append(f"{files} identification file{'s' if files != 1 else ''}")
        lines[0] += "  continued: " + ", ".join(parts) + " imported that an earlier run left out"
    copied = project.get("files_copied") or {}
    if copied:
        lines[0] += (
            f"  sources: {copied.get('sources', 0)}"
            f"  structures: {copied.get('structures', 0)}"
            f"  idents: {copied.get('identifications', 0)}"
            f"  notebooks: {copied.get('notebooks', 0)}"
            f"  inferences: {copied.get('inferences', 0)}"
        )
        if copied.get("extras"):
            lines[0] += f"  extras: {copied['extras']}"
    brought = project.get("brought_over")
    if brought and any(brought.get(key) for key in ("notebooks", "inferences", "extras", "kept")):
        line = "    brought over: notebooks {} file{}, inferences {}".format(
            brought.get("notebooks", 0),
            "" if brought.get("notebooks", 0) == 1 else "s",
            brought.get("inferences", 0),
        )
        if brought.get("extras"):
            line += f", extras {brought['extras']}"
        if brought.get("kept"):
            line += f"; {brought['kept']} already there, kept"
        lines.append(line)
    for key, label in (("sources", "sources"), ("identification_files", "identification files")):
        if key in project:
            lines.append("    " + _files_line(label, project[key]))
            lines.extend(_problem_lines(project[key]))
    if "entities" in project:
        lines.append(
            f"    entities: {project['entities']}  persons: {project['persons']}"
            f"  rentities: {project['rentities']}  links: {project['links']}"
        )
    for check in project.get("identifications_check") or []:
        lines.append("    " + _check_line(check))
    registry = project.get("registry")
    if registry and not registry["registered"]:
        lines.append(f"    registry: not registered ({registry['reason']})")
    elif registry and registry.get("legacy_name"):
        lines.append(
            f"    registry: registered as {project['name']}; the entry for the MHK folder"
            f" {registry['legacy_path']} is now '{registry['legacy_name']}'"
        )
    return "\n".join(lines)


def _someone_is_there_to_answer() -> bool:
    """Whether the command is being run from a terminal, and so can ask"""
    return sys.stdin.isatty()


def _imported_line(result: dict) -> str:
    if "error" in result:
        return f"ERROR importing: {result['error']}"
    after = result["after"]
    return (
        f"imported ({result['mode']}): {result['real_entities_created']} real entities created,"
        f" {result['real_entities_replaced']} replaced; {result['links_created']} links created,"
        f" {result['links_replaced']} replaced; now {after['imported']['links']}/{after['original']['links']} links"
    )


def _echo_identifications_offer(report: dict) -> None:
    offer = report.get("identifications_offer") or []
    if not offer:
        return
    typer.echo("")
    typer.echo("Identifications in the MHK database that were not migrated:")
    for entry in offer:
        lines = entry["message"].splitlines()
        if "imported" in entry:
            lines = lines[:1]  # what was missing; the ways to import it are past
        for line in lines:
            typer.echo(f"  {line}")
        if "imported" in entry:
            typer.echo(f"    {_imported_line(entry['imported'])}")


@migrate_app.command("mhk")
def migrate_mhk(
    from_home: Optional[Path] = typer.Option(  # noqa: B008
        None, "--from", help="The MHK home to migrate (default: the installed MHK home)"
    ),
    to_home: Path = typer.Option(DEFAULT_TIMELINK_HOME, "--to", help="The target Timelink home"),  # noqa: B008
    projects: Optional[str] = typer.Option(  # noqa: B008
        None, "--projects", help="Comma-separated project names; default all"
    ),
    dry_run: bool = typer.Option(False, "--dry-run", help="Show the migration plan and change nothing"),  # noqa: B008
    with_extras: bool = typer.Option(  # noqa: B008
        False,
        "--with-extras",
        help="Also copy the extras of each project (extras, etc, mappings); its notebooks and inferences always are",
    ),
    links_from: str = typer.Option(  # noqa: B008
        "auto",
        "--links-from",
        help=(
            "Where the identifications come from: auto = the identification files of each project, "
            "then a check against the MHK database; exports = the files only; none = no identifications"
        ),
    ),
    missing_identifications: str = typer.Option(  # noqa: B008
        "report",
        "--missing-identifications",
        help=(
            "For the identifications the MHK database has and the files did not bring over: "
            "report = say so, with the command to import them; "
            "add-missing = import them, adding only what is missing; "
            "replace = import them, also replacing what the files brought"
        ),
    ),
    skip_users: bool = typer.Option(False, "--skip-users", help="Do not migrate users"),  # noqa: B008
    skip_rebuild: bool = typer.Option(  # noqa: B008
        False, "--skip-rebuild", help="Copy files but do not rebuild databases"
    ),
    db_type: str = typer.Option(  # noqa: B008
        "sqlite", "--db-type", help="sqlite or postgres for the rebuilt databases"
    ),
    registry: Optional[str] = typer.Option(  # noqa: B008
        None,
        "--registry",
        help=(
            "Project registry file to register the migrated projects in (default: ~/.timelink/projects.json); "
            "'none' leaves the registry as it is"
        ),
    ),
):
    """Migrate an MHK home to a Timelink multi-project home.

    For each project under <from>/sources: scaffold it under <to>/projects
    with the standard layout, copy Kleio sources, structures, the
    identification files, notebooks and inferences, rebuild the database
    from the sources
    (Kleio server, Docker) and import the identification files, which
    restores the linking information (real entities and links). The
    result is then compared with the original MHK database: identifications
    there that the files did not bring over are reported, and can be
    imported directly from the database, with --missing-identifications
    or at the prompt.
    Users under <from>/users are migrated with their password hashes;
    MHK passwords keep working and are rehashed on first login.

    A project already migrated to <to> is kept as it is, so the command
    can be run again: what an earlier run left out is imported, the
    notebooks and inferences it has not yet are brought over, then the
    identifications are compared with the MHK database once more.
    The migrated projects are registered in the machine
    project registry under the names of the MHK projects, unless
    --registry none. Where a name is registered for the project's folder
    in the MHK home, that entry is renamed mhk-<name> and keeps pointing
    there; a name registered for any other folder is reported, and the
    project migrates all the same. The dry run shows what the registry
    has under each name.
    Use --dry-run first to review the plan.
    """
    from timelink.mhk.migrate import LINKS_FROM, import_offered_identifications, migrate_mhk_home

    if from_home is None:
        if not is_mhk_installed():
            typer.echo("Error: no --from given and MHK is not installed on this machine.", err=True)
            raise typer.Exit(code=1)
        mhk_env = get_mhk_env() or {}
        from_home = Path(mhk_env.get("HOST_MHK_HOME") or mhk_env.get("mhk_home_dir"))
        if from_home is None or not from_home.is_dir():
            typer.echo("Error: could not determine the installed MHK home; pass --from explicitly.", err=True)
            raise typer.Exit(code=1)
    if links_from not in LINKS_FROM:
        typer.echo(f"Error: --links-from must be {'|'.join(LINKS_FROM)}, got {links_from}", err=True)
        raise typer.Exit(code=1)

    registry_path: Optional[Path] = None
    register = True
    if registry is not None and registry.strip().lower() == "none":
        register = False
    elif registry is not None:
        registry_path = Path(registry).expanduser()

    try:
        report = migrate_mhk_home(
            from_home,
            to_home,
            projects=[p.strip() for p in projects.split(",") if p.strip()] if projects else None,
            dry_run=dry_run,
            with_extras=with_extras,
            links_from=links_from,
            missing_identifications=missing_identifications,
            registry_path=registry_path,
            register=register,
            skip_users=skip_users,
            skip_rebuild=skip_rebuild,
            db_type=db_type,
        )
    except ValueError as e:
        typer.echo(f"Error: {e}", err=True)
        raise typer.Exit(code=1)

    typer.echo(f"MHK home: {report['from_home']}")
    typer.echo(f"Timelink home: {report['to_home']}")
    typer.echo("")
    typer.echo("Projects:")
    for project in report["projects"]:
        if "error" in project:
            typer.echo(f"  {project['name']}: ERROR {project['error']}")
        elif dry_run:
            typer.echo(_planned_project_lines(project))
        else:
            typer.echo(_migrated_project_lines(project))
    for duplicate in report.get("duplicate_projects", []):
        typer.echo(
            f"  Note: {duplicate['name']} was also found in {duplicate['path']};"
            f" migrated from {duplicate['kept']} only."
        )
    if report["users"]:
        typer.echo("")
        if dry_run:
            typer.echo(f"Users ({len(report['users'])}):")
            for user in report["users"]:
                typer.echo(
                    f"  {user['name']}: level {user['level'] or '—'}"
                    f", db {user['dbname'] or '—'}"
                    f", password {'set' if user['password_hash'] else 'not set'}"
                )
        else:
            typer.echo(f"Users database: {report['users']['database']}")
            for user in report["users"]["users"]:
                typer.echo(
                    f"  {user['name']}: level {user['level']}"
                    f" -> {'admin' if user['is_admin'] else 'user'}"
                    f", password {'migrated' if user['password_migrated'] else 'not set'}"
                    f", projects: {','.join(user['projects']) or '—'}"
                )
    if not dry_run and links_from == "auto" and not report.get("mhk_database_checked"):
        typer.echo("")
        if skip_rebuild:
            typer.echo("No database was rebuilt (--skip-rebuild): the MHK databases were not compared.")
        else:
            typer.echo(
                "The MHK databases were not compared with the migrated identifications"
                " (MHK is not installed on this machine)."
            )
    _echo_identifications_offer(report)

    # the offer, taken on the spot when someone is there to take it
    if report.get("identifications_offer") and missing_identifications == "report" and _someone_is_there_to_answer():
        typer.echo("")
        if typer.confirm("Import them now, directly from the MHK database?", default=False):
            choice = typer.prompt(
                "How: (a) add only what is missing  (r) also replace what the identification files brought",
                default="a",
            )
            mode = "replace" if choice.strip().lower().startswith("r") else "add-missing"
            import_offered_identifications(report, to_home, mode, db_type=db_type)
            typer.echo("")
            _echo_identifications_offer(report)

    if report["errors"]:
        typer.echo("")
        typer.echo("Errors:")
        for error in report["errors"]:
            typer.echo(f"  {error}")
        raise typer.Exit(code=1)
    if dry_run:
        typer.echo("")
        typer.echo("Dry run: nothing was changed.")


# ================================================
# Startup related commands
# These are used to configure and launch a timelink project on a set directory, or launch the webapp.
# ================================================


@start_app.command("project")
def start_project(
    path: Path = Path("."),
    port: Optional[int] = typer.Option(None, "-p", "--port"),
    database: Optional[str] = typer.Option(
        "sqlite",
        "--database",
        "-d",
        help="Which database type to expect when launching the Web App. (Accepts sqlite, postgres)",
    ),
):
    """Start a timelink docker server on defined path and port.
    If none are given, the path defaults to current directory, and the port to the first available port after 8088
    """

    port = find_free_port(from_port=port or 8088, to_port=8099)

    path = os.path.normpath(path.resolve() if not path.is_absolute() else path)

    if database not in ("sqlite", "postgres"):
        typer.echo(f"Warning: '{database}' is not a supported database backend. Defaulting to 'sqlite'.", err=True)
        database = "sqlite"

    run_kserver_setup(path, port, database)


def find_website_port(from_port: int = 8088, to_port: int = 8099):
    for port in range(from_port, to_port + 1):
        with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
            try:
                typer.echo(f"Attempting to initialize on port {port}...")
                s.bind(("0.0.0.0", port))
                return port
            except OSError:
                pass
    raise OSError(f"No free ports available in the range {from_port}-{to_port}")


@start_app.command("web")
def start_webproject(
    port: Optional[int] = typer.Option(
        None, "-p", "--port", help="Port from which to launch the Web Application. Defaults to 8000"
    ),
    path: Optional[Path] = typer.Option(
        None, "-d", "--directory", help="Timelink project directory. Defaults to the current one."
    ),
    database: Optional[str] = typer.Option(
        "sqlite",
        "--database",
        "-db",
        help="Which database type to expect when launching the Web App. (Accepts sqlite, postgres)",
    ),
):
    """Start the webapp on the chosen port if set. If not, default to 8000."""

    # allow explicitly requested ports above the default search range
    from_port = port or 8000
    port = find_website_port(from_port=from_port, to_port=max(8020, from_port))

    web_app_path = Path(__file__).parent / "web/timelink_web.py"

    path_to_use = path or Path.cwd()

    if database not in ("sqlite", "postgres"):
        typer.echo(f"Warning: '{database}' is not a supported database backend. Defaulting to 'sqlite'.", err=True)
        database = "sqlite"

    typer.echo(f"Starting Timelink Web Interface at port {port} on {path_to_use}.")

    subprocess.run(
        [
            sys.executable,
            str(web_app_path),
            "--port",
            str(port),
            "--directory",
            str(path_to_use),
            "--database",
            database,
        ]
    )


# ================================================
# DB related commands
# These are used to manage the database migrations
# ================================================


db_index = {}
db_url = {}
avoid_db_patterns = ["_users"]


def create_db_index(avoid_patterns=None):
    """Create a dictionary of databases

    Args:
        avoid_patterns (list): list of patterns to avoid in the database name

    Returns:
        dict: dictionary of databases, key is an integer,
                    value is a tuple of the form:
                    (db_type, db_name, db_url)

    """
    pgsql_dbs = get_postgres_dbnames()
    postgres_list = [("postgres", db, get_postgres_url(db)) for db in sorted(pgsql_dbs)]
    sqlite_list = [
        ("sqlite", os.path.basename(db), get_sqlite_url(db))
        for db in sorted(get_sqlite_databases(current_working_directory, relative_path=False))
    ]
    all_dbs = postgres_list + sqlite_list
    if avoid_patterns:
        all_dbs = [db for db in all_dbs if all([pattern not in db[1] for pattern in avoid_patterns])]

    # make tuples of the form (int, db info) from postgres_list + sqlite_list
    enumeration = enumerate(sorted(all_dbs, key=lambda x: x[1]), 1)
    db_index = {i: db for i, db in enumeration}
    return db_index


def parse_db_url(db_url):
    # check if db_url is an integer
    if type(db_url) is int or db_url.isdigit():
        # TODO: in the future user databases may need migration too, need to refactor
        db_index = create_db_index(avoid_patterns=avoid_db_patterns)  # this is to avoid users databases
        key = int(db_url)
        db_url = (db_index[key])[2]
    return db_url


@db_app.command("list")
def db_database_list_cmd():
    """List all available databases (sqlite, postgresql, etc)"""
    global db_index
    db_index = create_db_index(avoid_patterns=avoid_db_patterns)
    typer.echo("Available data bases:")
    for i, db in db_index.items():
        db_url = db[2]
        db_version = migrations.heads(db_url)
        if len(db_version) == 0:
            db_version = ""
        else:
            db_version = f" ({db_version[0][:4]})"
        typer.echo(f" {i:>6}{db[0]:>9} {db_version:>8} {db[1]}: {db_url}")  # f-string
    typer.echo("\nList of revisions:")
    revisions = migrations.get_versions()
    nr = len(revisions)
    for i, revision in enumerate(revisions, 0):
        down = revision.down_revision or "None"
        typer.echo(f" {nr - i:>3} {revision.revision[:4]} {revision.doc} <- {down[:4]}")
    return db_index


@db_app.command("current")
def db_current_cmd(
    db_url: str,
    verbose: str = "--verbose",
):
    """Display current database revision"""
    db_url = parse_db_url(db_url)

    migrations.current(db_url, verbose)


@db_app.command("upgrade")
def db_upgrade_cmd(db_url: str, revision: str = "heads"):
    """Update database to (most recent) revision"""
    db_url = parse_db_url(db_url)
    TimelinkDatabase(db_url=db_url)
    migrations.upgrade(db_url, revision)
    typer.echo(f"Database {db_url} upgraded to revision {revision}")


@db_app.command("create")
def db_create_cmd(db_url: str = typer.Argument(..., help="Database URL")):  # noqa: B008
    """Create a new database"""
    TimelinkDatabase(db_url=db_url)
    typer.echo(f"Database {db_url} created")


@db_app.command("heads")
def db_heads(db_url: str):
    """Return the head(s) (current revision)

    see:
    https://alembic.sqlalchemy.org/en/latest/api/runtime.html#alembic.runtime.migration.MigrationContext.get_current_heads
    """
    db_url = parse_db_url(db_url)
    typer.echo(migrations.heads(db_url))


@db_app.command("revision")
def db_revision(db_url: str, message: str):
    """Create a new migration script"""
    db_url = parse_db_url(db_url)
    migrations.revision(db_url, message)


@db_app.command("autogenerate")
def db_autogenerate(db_url: str, message: str):
    """Create a new migration script using db_url as reference database

    The current ORM models will be compared to the database schema
    and a migration script will be generated to bring the database
    to the current state of the ORM

    A current database is kept at tests/db/reference_db/timelink_reference.sqlite


    """
    db_url = parse_db_url(db_url)
    migrations.autogenerate(db_url, message)


@db_app.command("history")
def db_history(verbose: bool = False):
    """Show the migration history"""
    migrations.history(verbose)


@db_app.command("stamp")
def db_stamp(db_url: str, revision: str):
    """Stamp the database to a given revision. Use 'heads' to mark the database as up-to-date"""
    db_url = parse_db_url(db_url)
    migrations.stamp(db_url, revision)


# ====================
# MHK related commands
# ====================


@mhk_app.command(name="version")
def mhk_version():
    """shows MHK manager version

    Demonstrates how to access MHK installation files and
    usage of Docker API
    """
    if is_mhk_installed():
        mhk_info = get_mhk_info()

        try:
            client = docker.from_env(version="auto")
            dv = client.version()
            mhkv = f"""    Manager version:  {mhk_info.mhk_version}
            Docker version:   {dv["Version"]}
            Host OS:          {platform.system()} {platform.release()}
            User home:        {mhk_info.user_home}
            mhk-home:         {mhk_info.mhk_home}
            mhk-home init:    {mhk_info.mhk_home_init}
            mhk-home update:  {mhk_info.mhk_home_update}
            mhk use-tag:      {mhk_info.mhk_app_env.get("TAG", "*none*")}
            mhk local host:   {mhk_info.mhk_host}
            MHK URL:          http://127.0.0.1:8080/mhk
            Kleio URL:        http://127.0.0.1:8088
            Portainer URL:    http://127.0.0.1:9000"""
            typer.echo(mhkv)
        except Exception as e:
            typer.echo(f"Could not access docker: {e}")
    else:
        typer.echo("Could not find a MHK instalation")
    return 0


@mhk_app.command(name="status")
def mhk_status():
    """shows docker status information"""
    client = docker.from_env()
    dinfo = client.info()
    typer.echo(f"""
    Containers  :{dinfo['Containers']}
       Running  :{dinfo['ContainersRunning']}
       Paused   :{dinfo['ContainersPaused']}
       Stopped  :{dinfo['ContainersStopped']}
    """)
    return 0


# ================
# Main
# ================


@app.callback()
def main():
    """
    This is the timelink/MHK manager on the command line
    """
    from timelink.self_update import register_notice

    register_notice()
    typer.echo(f"This is the timelink/MHK manager {version}")


if __name__ == "__main__":
    app()  # pragma: no cover
