"""The version of an installed timelink, what PyPI has, and upgrading it.

``timelink.version``, ``timelink.update`` and the notice of a new version
(``timelink.self_update``). PyPI and pip are replaced here: no test goes
to the network or installs anything.
"""

import json
import os
import platform
import shlex
import subprocess
import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path
from types import SimpleNamespace

import pytest
from packaging.version import Version
from typer.testing import CliRunner

import timelink
from timelink import self_update
from timelink.cli import app
from timelink.self_update import update_available

NOW = datetime(2026, 12, 25, 12, 0, tzinfo=timezone.utc)
INSTALLED = Version(timelink.__version__)
NEWER = f"{INSTALLED.major}.{INSTALLED.minor}.{INSTALLED.micro + 1}"
#: what the new release could pin its Kleio server to; not what this one's code knows
NEW_KLEIO = "99.1.1"
UPGRADE = ["-m", "pip", "install", "--upgrade", "--disable-pip-version-check"]
# as the CLI prints it: a shell would take the extras quoted
RUNNING = f"Running: {shlex.join([sys.executable, *UPGRADE, 'timelink[mcp]'])}"

runner = CliRunner()


class Terminal:
    """A stderr that is, or is not, a terminal"""

    def __init__(self, isatty=True):
        self._isatty = isatty

    def isatty(self):
        return self._isatty


def _refuse(*args, **kwargs):
    raise AssertionError("nothing should reach the network or pip here")


@pytest.fixture()
def isolated(tmp_path, monkeypatch):
    """PyPI's answer is kept in the test's folder; nothing reaches PyPI or pip unless replaced"""
    state = tmp_path / "version-check.json"
    monkeypatch.setattr(self_update, "STATE_FILE", state)
    monkeypatch.setattr(self_update, "latest_version", lambda timeout=self_update.PYPI_TIMEOUT: None)
    monkeypatch.setattr(
        self_update,
        "subprocess",
        SimpleNamespace(run=_refuse, Popen=_refuse, SubprocessError=subprocess.SubprocessError),
    )
    return state


# ------------------------------------------------------------------ versions


def test_update_available():
    assert update_available(Version("1.4.0"), Version("1.4.1"))
    assert not update_available(Version("1.4.1"), Version("1.4.1"))
    assert not update_available(Version("1.4.1"), Version("1.4.0"))
    assert not update_available(Version("1.4.0"), None), "PyPI did not answer"
    assert not update_available(None, Version("1.4.1")), "not a version number"
    assert self_update.installed_version() == INSTALLED


class FakePyPI:
    """What ``requests.get`` answers with the record of a package"""

    def __init__(self, releases):
        self.releases = releases
        self.timeouts = []

    def __call__(self, url, timeout=None):
        assert url == "https://pypi.org/pypi/timelink/json"
        self.timeouts.append(timeout)
        return SimpleNamespace(raise_for_status=lambda: None, json=lambda: {"releases": self.releases})


def test_the_latest_release_on_pypi(monkeypatch):
    """A pre-release counts only when there is nothing else; a version that cannot be installed is none"""
    pypi = FakePyPI({"1.4.1rc1": [{}], "1.4.0": [{}], "1.3.0": [], "not.a.version": [{}]})
    monkeypatch.setattr(self_update.requests, "get", pypi)

    assert self_update.latest_version() == Version("1.4.0")
    assert pypi.timeouts == [self_update.PYPI_TIMEOUT], "PyPI is waited for only so long"

    pypi.releases = {"1.4.2": [{"yanked": True}], "1.4.1": [{"yanked": True}, {}]}
    assert self_update.latest_version() == Version("1.4.1"), "one pulled back entirely, one half way"

    pypi.releases = {"1.5.0b1": [{}]}
    assert self_update.latest_version() == Version("1.5.0b1")

    def down(url, timeout=None):
        raise self_update.requests.ConnectionError("no network")

    monkeypatch.setattr(self_update.requests, "get", down)
    assert self_update.latest_version() is None, "unreachable is not an error"


def test_pypi_is_asked_once_a_week(isolated):
    asked = []
    latest = Version(NEWER)

    def fetch():
        asked.append(1)
        return latest

    def check(**kwargs):
        return self_update.check_for_update(fetch=fetch, **kwargs)

    first = check(now=NOW)
    assert (first["installed"], first["latest"], first["update"], first["checked"]) == (INSTALLED, latest, True, True)
    assert len(asked) == 1
    assert json.loads(isolated.read_text()) == {"checked_on": "2026-12-25T12:00:00+00:00", "latest": NEWER}

    # within the week the answer comes from the file
    later = check(now=NOW + timedelta(days=6, hours=23))
    assert (later["latest"], later["update"], later["checked"]) == (latest, True, False)
    assert len(asked) == 1

    after_the_week = check(now=NOW + timedelta(days=7, hours=1))
    assert (after_the_week["latest"], after_the_week["checked"]) == (latest, True)
    assert len(asked) == 2

    assert check(now=NOW, force=True)["checked"] is True, "asked on purpose"
    assert len(asked) == 3


def test_a_failed_attempt_is_not_repeated_on_every_command(isolated):
    """Offline, every command would otherwise wait for PyPI all over again"""
    asked = []

    def fetch():
        asked.append(1)
        return None

    first = self_update.check_for_update(now=NOW, fetch=fetch)
    assert (first["latest"], first["update"], first["checked"]) == (None, False, True)
    again = self_update.check_for_update(now=NOW + timedelta(days=1), fetch=fetch)
    assert (again["latest"], again["checked"]) == (None, False)
    assert len(asked) == 1


def test_an_answer_that_cannot_be_read_is_asked_for_again(isolated):
    isolated.write_text("{not json", encoding="utf-8")

    result = self_update.check_for_update(now=NOW, fetch=lambda: Version(NEWER))

    assert (result["checked"], result["update"]) == (True, True)
    isolated.write_text('{"checked_on": "yesterday", "latest": "1.4.1"}', encoding="utf-8")
    result = self_update.check_for_update(now=NOW, fetch=lambda: None)
    assert result["checked"] is True, "a date that cannot be read is no answer"


def test_what_to_say_of_the_latest_release(monkeypatch):
    def line(installed, latest):
        return self_update.latest_line(
            {"installed": installed, "latest": latest, "update": update_available(installed, latest)}
        )

    assert line(INSTALLED, Version(NEWER)) == f"latest on PyPI: {NEWER}: run `timelink update` to upgrade"
    assert line(INSTALLED, INSTALLED) == f"latest on PyPI: {INSTALLED}; this one is up to date"
    assert line(Version(NEWER), INSTALLED) == f"latest on PyPI: {INSTALLED}; this one ({NEWER}) is newer"
    assert line(INSTALLED, None) == "latest on PyPI: not known (PyPI did not answer)"

    monkeypatch.setattr(self_update, "install_origin", lambda: {"kind": "editable", "url": ""})
    assert line(INSTALLED, Version(NEWER)) == (
        f"latest on PyPI: {NEWER}; this is a checkout install, which is updated through its checkout"
    )


# ------------------------------------------------------------------ the notice


def test_when_there_is_no_notice(monkeypatch):
    """The notice is for a person at a terminal using an installed release"""
    monkeypatch.setattr(self_update, "install_origin", lambda: {"kind": "pypi", "url": ""})
    assert self_update.skip_reason({}, stderr=Terminal(True)) is None
    assert self_update.skip_reason({"TIMELINK_NO_VERSION_CHECK": "0"}, stderr=Terminal(True)) is None

    for reason, environ in [
        ("TIMELINK_NO_VERSION_CHECK is set", {"TIMELINK_NO_VERSION_CHECK": "1"}),
        ("TIMELINK_NO_VERSION_CHECK is set", {"TIMELINK_NO_VERSION_CHECK": "TRUE"}),
        ("CI is set", {"CI": "true"}),
        ("GITHUB_ACTIONS is set", {"GITHUB_ACTIONS": "true"}),
        ("TRAVIS is set", {"TRAVIS": "true"}),
    ]:
        assert self_update.skip_reason(environ, stderr=Terminal(True)) == reason, environ
    assert self_update.skip_reason({}, stderr=Terminal(False)) == "not at a terminal"
    assert self_update.skip_reason({}, stderr=None) == "not at a terminal", "no stderr at all"

    monkeypatch.setattr(self_update, "install_origin", lambda: {"kind": "editable", "url": "file:///x"})
    assert self_update.skip_reason({}, stderr=Terminal(True)) == "a checkout install"


def test_the_test_suite_never_asks_pypi():
    assert self_update.skip_reason().startswith("TIMELINK_NO_VERSION_CHECK"), "set by tests/conftest.py"


def test_the_notice_at_the_end_of_a_command(monkeypatch, capsys):
    monkeypatch.setattr(self_update, "_notice_suppressed", False)
    monkeypatch.setattr(self_update, "skip_reason", lambda *args, **kwargs: None)
    monkeypatch.setattr(
        self_update, "check_for_update", lambda: {"installed": INSTALLED, "latest": Version(NEWER), "update": True}
    )

    self_update._print_notice()

    assert capsys.readouterr().err == (
        f"A new version of timelink is available: {NEWER} (installed: {INSTALLED})\nRun `timelink update` to upgrade.\n"
    )

    self_update.suppress_notice()
    self_update._print_notice()
    assert capsys.readouterr().err == "", "a command that tells about versions itself is not told again"

    monkeypatch.setattr(self_update, "_notice_suppressed", False)
    monkeypatch.setattr(
        self_update, "check_for_update", lambda: {"installed": INSTALLED, "latest": INSTALLED, "update": False}
    )
    self_update._print_notice()
    assert capsys.readouterr().err == "", "nothing to tell"


def test_nothing_is_printed_when_a_lookup_fails(monkeypatch, capsys):
    def broken():
        raise RuntimeError("no DNS today")

    monkeypatch.setattr(self_update, "skip_reason", lambda *args, **kwargs: None)
    monkeypatch.setattr(self_update, "check_for_update", broken)

    self_update._print_notice()

    assert capsys.readouterr().err == "", "a notice must not fail the command it follows"


def test_the_notice_is_registered_once(monkeypatch):
    registered = []
    monkeypatch.setattr(self_update, "_notice_registered", False)
    monkeypatch.setattr(self_update.atexit, "register", registered.append)

    self_update.register_notice()
    self_update.register_notice()

    assert registered == [self_update._print_notice]


# ---------------------------------------------------------- where it comes from


class FakeDistribution:
    """What pip recorded of an install"""

    def __init__(self, record=None, requires=(), provides=()):
        self.record = record
        self.metadata = SimpleNamespace(
            get_all=lambda name: {"Requires-Dist": list(requires), "Provides-Extra": list(provides)}.get(name)
        )

    def read_text(self, name):
        return self.record if name == "direct_url.json" else None


def test_where_timelink_was_installed_from(monkeypatch):
    def installed(record):
        monkeypatch.setattr(self_update.metadata, "distribution", lambda name: FakeDistribution(record))

    installed(None)
    assert self_update.install_origin() == {"kind": "pypi", "url": ""}
    assert self_update.describe_origin({"kind": "pypi", "url": ""}) == "a package index (PyPI)"

    installed(json.dumps({"url": "file:///opt/src/timelink", "dir_info": {"editable": True}}))
    origin = self_update.install_origin()
    assert origin == {"kind": "editable", "url": "file:///opt/src/timelink"}
    assert self_update.describe_origin(origin) == "a checkout installed with pip install -e (/opt/src/timelink)"

    vcs = json.dumps({"url": "git+https://github.com/time-link/timelink-py", "vcs_info": {"vcs": "git"}})
    installed(vcs)
    assert self_update.install_origin()["kind"] == "vcs"
    assert self_update.describe_origin({"kind": "vcs", "url": "git+x"}).startswith("a repository (git+x)")
    installed(json.dumps({"url": "file:///dist/timelink-1.4.0-py3-none-any.whl"}))
    assert self_update.install_origin()["kind"] == "local"
    assert self_update.describe_origin({"kind": "local", "url": "file:///d"}).startswith("a local file (/d)")
    installed("{not json")
    assert self_update.install_origin() == {"kind": "pypi", "url": ""}

    def not_installed(name):
        raise self_update.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(self_update.metadata, "distribution", not_installed)
    assert self_update.install_origin() == {"kind": "unknown", "url": ""}
    assert self_update.describe_origin({"kind": "unknown", "url": ""}).startswith("unknown")


# ------------------------------------------------------------------ upgrading


def test_the_extras_that_are_installed(monkeypatch):
    """pip does not remember the extras asked for: those whose requirements are all there are the sign"""
    dist = FakeDistribution(
        requires=[
            "requests>=2.32",
            'typer>=0.9; extra == "mcp"',
            'pytest>=8; extra == "test"',
            'something-new; extra == "dev"',
            'nonsense that is not a requirement; extra == "broken"',
        ],
        provides=["web", "mcp", "test", "dev", "broken"],
    )
    real_distribution = self_update.metadata.distribution

    def distribution_of(name):
        # metadata.version() asks the distribution too: only timelink's is replaced
        return dist if name == "timelink" else real_distribution(name)

    monkeypatch.setattr(self_update.metadata, "distribution", distribution_of)

    assert self_update.installed_extras() == ["mcp", "test"], "web has no requirements, dev lacks one"


def test_no_extras_when_timelink_is_not_installed(monkeypatch):
    def not_installed(name):
        raise self_update.metadata.PackageNotFoundError(name)

    monkeypatch.setattr(self_update.metadata, "distribution", not_installed)

    assert self_update.installed_extras() == []


class FakePip:
    """pip, then the Python that tells what the new code says"""

    def __init__(self, after=NEWER, kleio=NEW_KLEIO, code=0):
        self.after = after
        self.kleio = kleio
        self.code = code
        self.commands = []

    def __call__(self, command, **kwargs):
        self.commands.append(command)
        if command[1:6] == UPGRADE:
            return subprocess.CompletedProcess(command, self.code, stdout="Looking in indexes\n", stderr="WARNING")
        assert command[1:] == ["-c", self_update.PROBE], f"unexpected command: {command}"
        assert Path(kwargs["cwd"]) != Path.cwd(), "heard from a neutral folder, not from a checkout of timelink"
        answer = json.dumps({"version": self.after, "kleio": self.kleio})
        return subprocess.CompletedProcess(command, 0, stdout=f"{answer}\n", stderr="")


@pytest.fixture()
def from_pypi(monkeypatch):
    monkeypatch.setattr(self_update, "install_origin", lambda: {"kind": "pypi", "url": ""})
    monkeypatch.setattr(self_update, "installed_extras", lambda: ["mcp"])


def test_update_runs_pip_and_hears_the_new_code(monkeypatch, from_pypi):
    pip = FakePip()
    monkeypatch.setattr(self_update.subprocess, "run", pip)

    result = self_update.update()

    assert (result["before"], result["after"]) == (INSTALLED, Version(NEWER))
    assert result["kleio"] == NEW_KLEIO, "the Kleio server the new code asks for, which this code cannot know"
    assert (result["returncode"], result["detached"], result["extras"]) == (0, False, ["mcp"])
    assert pip.commands == [
        [sys.executable, *UPGRADE, "timelink[mcp]"],  # the Python of this install, with the extras it has
        [sys.executable, "-c", self_update.PROBE],  # what a new Python sees
    ]
    assert self_update.upgraded(result) is True

    monkeypatch.setattr(self_update.subprocess, "run", FakePip(after=str(INSTALLED)))
    same = self_update.update(extras=["web"])
    assert same["after"] == INSTALLED and same["extras"] == ["web"]
    assert self_update.upgraded(same) is False, "pip found nothing newer"


def test_the_probe_hears_the_new_code(tmp_path):
    """With the real Python, once: the new release is stood in for by a small package of its own

    timelink need not be installed in the environment (it is not where
    the suite runs on its own), so the package is put on the path of the
    new process.
    """
    release = tmp_path / "site" / "timelink"
    (release / "kleio").mkdir(parents=True)
    (release / "__init__.py").write_text("__version__ = '9.9.9'\n", encoding="utf-8")
    (release / "kleio" / "__init__.py").write_text("", encoding="utf-8")
    server = release / "kleio" / "kleio_server.py"
    server.write_text("def get_default_kleio_version():\n    return '99.9.9'\n", encoding="utf-8")

    def hear():
        run = subprocess.run(
            [sys.executable, "-c", self_update.PROBE],
            cwd=tmp_path,
            env={**os.environ, "PYTHONPATH": str(tmp_path / "site")},
            capture_output=True,
            text=True,
            check=False,
            timeout=120,
        )
        assert run.returncode == 0, run.stderr
        return json.loads(run.stdout)

    assert hear() == {"version": "9.9.9", "kleio": "99.9.9"}

    server.unlink()

    assert hear() == {"version": "9.9.9", "kleio": None}, "a release that does not say which Kleio server"


def test_when_the_new_code_does_not_answer(monkeypatch, from_pypi):
    def pip_then_a_python_that_fails(command, **kwargs):
        if command[1:6] == UPGRADE:
            return subprocess.CompletedProcess(command, 0, stdout="", stderr="")
        return subprocess.CompletedProcess(command, 1, stdout="", stderr="Traceback (most recent call last)")

    monkeypatch.setattr(self_update.subprocess, "run", pip_then_a_python_that_fails)

    result = self_update.update()

    assert result["returncode"] == 0, "pip did its part"
    assert (result["after"], result["kleio"]) == (None, None)
    assert self_update.upgraded(result) is False

    monkeypatch.setattr(
        self_update.subprocess,
        "run",
        lambda command, **kwargs: subprocess.CompletedProcess(command, 0, stdout="not json\n", stderr=""),
    )

    assert self_update.update()["after"] is None


def test_update_dry_run_changes_nothing(isolated, from_pypi):
    result = self_update.update(dry_run=True)

    assert (result["after"], result["returncode"], result["detached"]) == (None, None, False)
    assert result["command"] == [sys.executable, *UPGRADE, "timelink[mcp]"]


def test_update_installs_the_extras_asked_for(isolated, from_pypi):
    assert self_update.update(extras=["mcp", "web"], dry_run=True)["command"][-1] == "timelink[mcp,web]"
    assert self_update.update(extras=[], dry_run=True)["command"][-1] == "timelink"


def test_update_refuses_a_checkout_install(isolated, monkeypatch):
    """The upgrade would replace the checkout with the release"""
    monkeypatch.setattr(self_update, "install_origin", lambda: {"kind": "editable", "url": "file:///opt/src/timelink"})

    with pytest.raises(ValueError, match="checkout install, of /opt/src/timelink"):
        self_update.update()


# ------------------------------------------------------------------------- the CLI


def test_cli_shows_the_version(isolated, monkeypatch):
    from timelink.kleio.kleio_server import DEFAULT_KLEIO_VERSION

    monkeypatch.delenv("KLEIO_VERSION", raising=False)

    result = runner.invoke(app, ["version"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[1:] == [
        f"timelink {INSTALLED}  (Python {platform.python_version()})",
        f"installed from: {self_update.describe_origin(self_update.install_origin())}",
        f"Kleio server: {DEFAULT_KLEIO_VERSION} (image timelinkserver/kleio-server:{DEFAULT_KLEIO_VERSION};"
        " KLEIO_VERSION overrides it)",
    ], "no network without --check"


def test_cli_version_check(isolated, monkeypatch):
    monkeypatch.setattr(self_update, "latest_version", lambda timeout=None: Version(NEWER))

    result = runner.invoke(app, ["version", "--check"])

    assert result.exit_code == 0, result.output
    assert result.output.rstrip().endswith(f"latest on PyPI: {NEWER}: run `timelink update` to upgrade")
    assert json.loads(isolated.read_text())["latest"] == NEWER, "the answer is kept, for the notice"


def test_cli_update_check_says_and_changes_nothing(isolated, monkeypatch):
    monkeypatch.setattr(self_update, "latest_version", lambda timeout=None: Version(NEWER))

    result = runner.invoke(app, ["update", "--check"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[1:] == [f"latest on PyPI: {NEWER}: run `timelink update` to upgrade"]


def test_cli_update_dry_run(isolated, from_pypi):
    result = runner.invoke(app, ["update", "--dry-run"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[1:] == [RUNNING]


def test_cli_update(isolated, monkeypatch, from_pypi):
    monkeypatch.setattr(self_update.subprocess, "run", FakePip())

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[1:] == [
        RUNNING,
        f"timelink updated: {INSTALLED} -> {NEWER}",
        f"Kleio server for this version: timelinkserver/kleio-server:{NEW_KLEIO}"
        " (pulled when needed; a server already running keeps its image).",
        "If the web application is running, start it again: `timelink start web`.",
        "If this release changed the database schema, bring each database to it: `timelink db upgrade <url>`.",
    ], "the Kleio server of the new release, not the one the code still running knows"

    monkeypatch.setattr(self_update.subprocess, "run", FakePip(kleio=None))

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert "Kleio server" not in result.output, "not known is not said"
    assert "If the web application is running, start it again: `timelink start web`." in result.output

    monkeypatch.setattr(self_update.subprocess, "run", FakePip(after=str(INSTALLED)))

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert result.output.splitlines()[-2:] == [RUNNING, f"timelink is still {INSTALLED}: PyPI has nothing newer."]


def test_cli_update_when_pip_fails(isolated, monkeypatch, from_pypi):
    monkeypatch.setattr(self_update.subprocess, "run", FakePip(after=str(INSTALLED), code=1))

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 1
    assert "WARNING" in result.output, "what pip said"
    assert "Error: pip could not upgrade timelink (exit code 1)." in result.output


def test_cli_update_when_the_version_cannot_be_read(isolated, monkeypatch, from_pypi):
    monkeypatch.setattr(self_update.subprocess, "run", FakePip(after=None))

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 0, result.output
    assert "The version could not be read after the upgrade; `timelink version` tells." in result.output


def test_cli_update_refuses_a_checkout(isolated, monkeypatch):
    monkeypatch.setattr(self_update, "install_origin", lambda: {"kind": "editable", "url": "file:///opt/src/timelink"})

    result = runner.invoke(app, ["update"])

    assert result.exit_code == 1
    assert "Error: this timelink is a checkout install, of /opt/src/timelink" in result.output


def test_every_command_registers_the_notice(monkeypatch):
    """The callback of the CLI registers it; ``--help`` and an unknown command do not get that far"""
    registered = []
    monkeypatch.setattr(self_update, "_notice_registered", False)
    monkeypatch.setattr(self_update.atexit, "register", registered.append)

    assert runner.invoke(app, ["version"]).exit_code == 0
    assert registered == [self_update._print_notice]

    assert runner.invoke(app, ["version"]).exit_code == 0
    assert len(registered) == 1, "once per process"


def test_the_old_pypi_check_waits_only_so_long(monkeypatch):
    asked = []

    def get(url, timeout=None):
        asked.append(timeout)
        return SimpleNamespace(status_code=200, json=lambda: {"info": {"version": NEWER}})

    monkeypatch.setattr(timelink.requests, "get", get)
    assert timelink.get_latest_version() == NEWER
    assert asked == [10]

    def down(url, timeout=None):
        raise timelink.requests.ConnectionError("no network")

    monkeypatch.setattr(timelink.requests, "get", down)
    assert timelink.get_latest_version() is None
