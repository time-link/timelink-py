"""The version of an installed timelink, what PyPI has, and upgrading it.

``timelink version`` and ``timelink update`` are built here, and the
notice that a new version is available. The notice is printed at the end
of a command run at a terminal, and PyPI is asked for it at most once
every :data:`CHECK_INTERVAL` days; it is never printed for a script, CI
or a checkout install (:func:`skip_reason`).

The upgrade is pip's, ``python -m pip install --upgrade timelink`` with
the Python of this install. A checkout install (``pip install -e``) is
refused: the upgrade would replace the checkout with the release.
"""

from __future__ import annotations

import atexit
import importlib.metadata as metadata
import json
import logging
import os
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from packaging.requirements import InvalidRequirement, Requirement
from packaging.version import InvalidVersion, Version

logger = logging.getLogger(__name__)

PACKAGE = "timelink"
#: PyPI is asked again when its last answer is older than this
CHECK_INTERVAL = timedelta(days=7)
#: where the last answer of PyPI is kept
STATE_FILE = Path("~/.timelink/version-check.json")
#: set to any value but 0, false, no or off to switch the notice off
ENV_NO_CHECK = "TIMELINK_NO_VERSION_CHECK"
#: set on continuous integration servers; the notice is not for them
CI_VARIABLES = ("CI", "GITHUB_ACTIONS", "TRAVIS")
#: seconds to wait for an answer of PyPI
PYPI_TIMEOUT = 3
_FALSE = ("", "0", "false", "no", "off")


# ------------------------------------------------------------------ versions


def installed_version() -> Version | None:
    """The version of this timelink, as its code says; None if it is not a version number"""
    from timelink import __version__

    try:
        return Version(__version__)
    except InvalidVersion:
        return None


def latest_version(timeout: float = PYPI_TIMEOUT) -> Version | None:
    """The newest release on PyPI; a pre-release only when there is no other

    None when PyPI cannot be reached, or answers something else.
    """
    try:
        response = requests.get(f"https://pypi.org/pypi/{PACKAGE}/json", timeout=timeout)
        response.raise_for_status()
        releases = response.json()["releases"]
    except (requests.RequestException, ValueError, KeyError, TypeError):
        logger.debug("PyPI did not answer", exc_info=True)
        return None
    versions = []
    for number, files in releases.items():
        try:
            version = Version(number)
        except InvalidVersion:
            continue
        # a version whose files were removed, or were all pulled back, cannot be installed
        if files and not all(entry.get("yanked") for entry in files):
            versions.append(version)
    stable = [version for version in versions if not version.is_prerelease]
    return max(stable or versions, default=None)


def update_available(installed: Version | None, latest: Version | None) -> bool:
    return installed is not None and latest is not None and latest > installed


# ---------------------------------------------------------- where it comes from


def install_origin() -> dict:
    """Where this timelink was installed from

    ``{'kind': 'pypi' | 'editable' | 'vcs' | 'local' | 'unknown', 'url': str}``,
    read from the record pip leaves (PEP 610 ``direct_url.json``). An
    install from a package index leaves none; a checkout installed with
    ``pip install -e`` says ``editable``.
    """
    try:
        dist = metadata.distribution(PACKAGE)
    except metadata.PackageNotFoundError:
        return {"kind": "unknown", "url": ""}
    record = dist.read_text("direct_url.json")
    if not record:
        return {"kind": "pypi", "url": ""}
    try:
        data = json.loads(record)
    except ValueError:
        data = {}
    url = data.get("url") or ""
    if data.get("dir_info", {}).get("editable"):
        kind = "editable"
    elif "vcs_info" in data:
        kind = "vcs"
    elif url.startswith("file:"):
        kind = "local"
    else:
        kind = "pypi"
    return {"kind": kind, "url": url}


def describe_origin(origin: dict) -> str:
    """``a package index (PyPI)``, ``a checkout installed with pip install -e (<path>)``, ..."""
    kind, url = origin["kind"], origin["url"]
    if kind == "editable":
        return f"a checkout installed with pip install -e ({url.removeprefix('file://')})"
    if kind == "local":
        return f"a local file ({url.removeprefix('file://')})"
    if kind == "vcs":
        return f"a repository ({url})"
    if kind == "pypi":
        return "a package index (PyPI)"
    return "unknown: timelink is not installed as a package"


# ------------------------------------------------------------ is there a new one


def _truthy(value: str | None) -> bool:
    return value is not None and value.strip().lower() not in _FALSE


def skip_reason(environ=None, stderr=None) -> str | None:
    """Why not to look for a new version on this run; None when to look

    The notice is for a person at a terminal using an installed release.
    Scripts and agents capture the output; CI has no one to tell; and for
    a checkout install ``timelink update`` would be the wrong advice.
    """
    environ = os.environ if environ is None else environ
    if _truthy(environ.get(ENV_NO_CHECK)):
        return f"{ENV_NO_CHECK} is set"
    for variable in CI_VARIABLES:
        if _truthy(environ.get(variable)):
            return f"{variable} is set"
    stream = sys.stderr if stderr is None else stderr
    if not (hasattr(stream, "isatty") and stream.isatty()):
        return "not at a terminal"
    if install_origin()["kind"] == "editable":
        return "a checkout install"
    return None


def _read_state(file: Path) -> dict:
    try:
        state = json.loads(file.expanduser().read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {}
    return state if isinstance(state, dict) else {}


def _write_state(file: Path, state: dict) -> None:
    file = file.expanduser()
    try:
        file.parent.mkdir(parents=True, exist_ok=True)
        temporary = file.with_suffix(".json.tmp")
        temporary.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
        os.replace(temporary, file)
    except OSError:  # a home one cannot write in: the notice is not worth an error
        logger.debug("Could not keep the answer of PyPI", exc_info=True)


def _version(number) -> Version | None:
    try:
        return Version(str(number))
    except InvalidVersion:
        return None


def _datetime(text) -> datetime | None:
    try:
        moment = datetime.fromisoformat(str(text))
    except ValueError:
        return None
    return moment if moment.tzinfo else moment.replace(tzinfo=timezone.utc)


def check_for_update(
    *,
    force: bool = False,
    now: datetime | None = None,
    state_file: Path | None = None,
    fetch=None,
) -> dict:
    """Is there a newer version on PyPI?

    PyPI is asked at most once every :data:`CHECK_INTERVAL` days; its
    answer is kept in ``state_file`` (:data:`STATE_FILE` by default), so
    that the usual call does not go to the network. A failed attempt
    counts as one: offline, the next try is not on every command.

    Returns ``{installed, latest, update, checked}``: ``installed`` and
    ``latest`` are versions (None when unknown), ``update`` whether the
    latest is newer, ``checked`` whether PyPI was asked this time.
    """
    now = now or datetime.now(timezone.utc)
    state_file = STATE_FILE if state_file is None else state_file
    fetch = fetch or latest_version
    state = _read_state(state_file)
    latest = _version(state.get("latest"))
    last = _datetime(state.get("checked_on"))
    checked = False
    if force or last is None or now - last > CHECK_INTERVAL:
        checked = True
        latest = fetch()
        _write_state(
            state_file,
            {"checked_on": now.isoformat(timespec="seconds"), "latest": None if latest is None else str(latest)},
        )
    installed = installed_version()
    return {"installed": installed, "latest": latest, "update": update_available(installed, latest), "checked": checked}


def notice_text(result: dict) -> str:
    """The notice of a new version, two lines"""
    return (
        f"A new version of timelink is available: {result['latest']} (installed: {result['installed']})\n"
        "Run `timelink update` to upgrade."
    )


def latest_line(result: dict) -> str:
    """What to say of the latest release, given a result of :func:`check_for_update`"""
    installed, latest = result["installed"], result["latest"]
    if latest is None:
        return "latest on PyPI: not known (PyPI did not answer)"
    if not result["update"]:
        if installed is not None and installed > latest:
            return f"latest on PyPI: {latest}; this one ({installed}) is newer"
        return f"latest on PyPI: {latest}; this one is up to date"
    if install_origin()["kind"] == "editable":
        return f"latest on PyPI: {latest}; this is a checkout install, which is updated through its checkout"
    return f"latest on PyPI: {latest}: run `timelink update` to upgrade"


# ------------------------------------------------------------------ the notice

_notice_registered = False
_notice_suppressed = False


def register_notice() -> None:
    """Have the notice of a new version printed when the command ends"""
    global _notice_registered
    if not _notice_registered:
        _notice_registered = True
        atexit.register(_print_notice)


def suppress_notice() -> None:
    """For a command that says all there is to say about versions itself"""
    global _notice_suppressed
    _notice_suppressed = True


def _print_notice() -> None:
    if _notice_suppressed or skip_reason() is not None:
        return
    try:
        result = check_for_update()
    except Exception:  # noqa: BLE001 - a notice must not fail the command it follows
        logger.debug("Looking for a new version failed", exc_info=True)
        return
    if result["update"]:
        print(notice_text(result), file=sys.stderr)


# ------------------------------------------------------------------ upgrading


def installed_extras() -> list[str]:
    """The extras of timelink whose requirements are all installed

    pip does not remember that an extra was asked for; the best sign of
    ``timelink[mcp]`` is that everything it requires is there.
    """
    try:
        dist = metadata.distribution(PACKAGE)
    except metadata.PackageNotFoundError:
        return []
    requirements = []
    for line in dist.metadata.get_all("Requires-Dist") or []:
        try:
            requirements.append(Requirement(line))
        except InvalidRequirement:
            continue
    extras = []
    for name in dist.metadata.get_all("Provides-Extra") or []:
        wanted = _requirements_of(requirements, name)
        if wanted and all(_satisfied(requirement) for requirement in wanted):
            extras.append(name)
    return sorted(extras)


def _requirements_of(requirements: list[Requirement], extra: str) -> list[Requirement]:
    """The requirements that an extra adds"""
    wanted = []
    for requirement in requirements:
        if requirement.marker is None:
            continue  # a requirement of the package itself
        try:
            if requirement.marker.evaluate({"extra": extra}):
                wanted.append(requirement)
        except Exception:  # noqa: BLE001 - a marker that cannot be evaluated is not one of this extra
            continue
    return wanted


def _satisfied(requirement: Requirement) -> bool:
    try:
        installed = metadata.version(requirement.name)
    except metadata.PackageNotFoundError:
        return False
    if requirement.url:
        return True
    return requirement.specifier.contains(installed, prereleases=True)


#: run by a new Python after an upgrade, to hear the new code: its version, and the Kleio server it asks for
PROBE = "\n".join(
    [
        "import json, timelink",
        "try:",
        "    from timelink.kleio.kleio_server import get_default_kleio_version",
        "    kleio = get_default_kleio_version()",
        "except Exception:",
        "    kleio = None",
        "print(json.dumps({'version': timelink.__version__, 'kleio': kleio}))",
    ]
)


def fresh_install() -> dict:
    """What a new Python process sees of timelink: the version after an upgrade, and its Kleio server

    ``{'version': Version | None, 'kleio': str | None}``, each None when
    the new code does not say. Run from a neutral folder, so that a
    checkout of timelink around the current one does not answer in its
    place.
    """
    nothing = {"version": None, "kleio": None}
    try:
        run = subprocess.run(
            [sys.executable, "-c", PROBE],
            cwd=tempfile.gettempdir(),
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
    except (OSError, subprocess.SubprocessError):
        logger.debug("Could not run Python after the upgrade", exc_info=True)
        return nothing
    if run.returncode != 0:
        logger.debug("Could not read the version after the upgrade: %s", run.stderr)
        return nothing
    try:
        answer = json.loads(run.stdout.strip().splitlines()[-1])  # the last line: in case of a banner
    except (ValueError, IndexError):
        answer = {}
    if not isinstance(answer, dict):
        answer = {}
    return {"version": _version(answer.get("version")), "kleio": answer.get("kleio")}


def update(*, extras: list[str] | None = None, dry_run: bool = False) -> dict:
    """Upgrade the installed timelink from PyPI, with the Python of this install

    ``extras`` None keeps the extras that are installed; a list upgrades
    ``timelink[...]`` with those.

    Returns ``{before, after, kleio, command, extras, output,
    returncode, detached}``. ``after`` is the version read from a fresh
    Python once pip is done, and ``kleio`` the Kleio server that new code
    asks for; both are None when pip did not run (``dry_run``) or its
    result could not be read. ``detached`` says that pip runs in a
    process of its own once this one has ended, as it must on Windows,
    where a running ``timelink.exe`` cannot be replaced.

    Raises:
        ValueError: for a checkout install, which the upgrade would
            replace with the release.
    """
    origin = install_origin()
    if origin["kind"] == "editable":
        raise ValueError(
            f"this timelink is a checkout install, of {origin['url'].removeprefix('file://')}: "
            "it is updated through that checkout (git pull, then pip install -e . there), not from PyPI"
        )
    if extras is None:
        extras = installed_extras()
    spec = f"{PACKAGE}[{','.join(extras)}]" if extras else PACKAGE
    command = [sys.executable, "-m", "pip", "install", "--upgrade", "--disable-pip-version-check", spec]
    result = {
        "before": installed_version(),
        "after": None,
        "kleio": None,
        "command": command,
        "extras": list(extras),
        "output": "",
        "returncode": None,
        "detached": False,
    }
    if dry_run:
        return result
    if sys.platform == "win32":
        # pip cannot replace a running timelink.exe: it runs once this one is gone
        detached = getattr(subprocess, "DETACHED_PROCESS", 0)
        own_group = getattr(subprocess, "CREATE_NEW_PROCESS_GROUP", 0)
        subprocess.Popen(command, creationflags=detached | own_group, close_fds=True)  # pragma: no cover - Windows
        result["detached"] = True
        return result
    run = subprocess.run(command, capture_output=True, text=True, check=False)
    result["output"] = f"{run.stdout}\n{run.stderr}".strip()
    result["returncode"] = run.returncode
    fresh = fresh_install()
    result["after"], result["kleio"] = fresh["version"], fresh["kleio"]
    return result


def upgraded(result: dict) -> bool:
    """Whether an upgrade changed the version"""
    before, after = result["before"], result["after"]
    return after is not None and (before is None or after > before)
