import os
from contextlib import contextmanager
from unittest.mock import MagicMock

import pytest

import tests as test_settings
from timelink.kleio.kleio_server import KleioServer

# A command of the CLI run at a terminal ends by looking for a newer
# version on PyPI (timelink.self_update). Never from the test suite: the
# process ends at a terminal of the developer, and with the real home.
os.environ.setdefault("TIMELINK_NO_VERSION_CHECK", "1")


def _disable_nicegui_module_purge() -> None:
    """Stop NiceGUI >= 3 test teardown from evicting timelink modules.

    nicegui_reset_globals' teardown removes every module that registered a page
    (plus all parent packages) from sys.modules, but leaves sibling submodules
    cached. Re-imported parents then no longer see those siblings, which breaks
    string-target monkeypatch.setattr("timelink.web....") in later tests. The
    purge loop iterates Client.page_routes; the setup side of the same context
    manager already clears that dict, so clearing it before teardown exits
    simply keeps modules cached across tests (NiceGUI 2.x behaviour).
    """
    import importlib

    from nicegui.client import Client
    from nicegui.testing.general import nicegui_reset_globals as original_reset

    user_simulation_module = importlib.import_module("nicegui.testing.user_simulation")

    @contextmanager
    def reset_without_module_purge():
        with original_reset():
            yield
            Client.page_routes.clear()

    user_simulation_module.nicegui_reset_globals = reset_without_module_purge


def _use_local_kleio_server() -> bool:
    """Read execution mode from tests package shared settings.

    Keeping this lookup in one place makes the dependency on tests.__init__
    explicit and easier to maintain.
    """
    return test_settings.kleio_server_mode == test_settings.KleioServerTestMode.LOCAL


# The web test suite needs the `web` extra (nicegui and friends).
# Skip those tests instead of erroring when it is not installed.
try:
    import nicegui  # noqa: F401
except ImportError:
    collect_ignore_glob = ["test_web_*.py"]
else:
    _disable_nicegui_module_purge()


@pytest.fixture(scope="session")
def kleio_server():
    """setup kleio server for tests

    Configuration for this fixture is defined in tests.__init__.py.

    The kleio_server local mode does not start a new Kleio Server in docker.
    Instead it will attach to a running kleio server at a specific
    url with a specific token (setup above). This is usefull to
    have the server running in swil prolog and debug interactively.

    To run tests with a local Kleio Server outside docker:
    1) set tests.kleio_server_mode in tests.__init__.py to
       KleioServerTestMode.LOCAL
    2)Run the server in Prolog loading serverStart.pl and then:

        setenv('KLEIO_ADMIN_TOKEN','mytoken').
        % PATH_TO_KLEIO_HOME_TEST_PROJECT e.g.:
        % /Users/jrc/develop/timelink-py-worktree/main/tests/timelink-home/
        setenv('KLEIO_HOME_DIR', 'PATH_TO_KLEIO_HOME_TEST_PROJECT').

        setup_and_run_server(run_debug_server,[port(8089)]).

    Or run run_test_server in serverStart.pl and use
    token=mytoken and port 8088. Make sure the port
    is not in use by docker.

    Then use tpsy(predicate) in the Prolog console to debug
    requests comming from the tests in this suite.

    """
    # The fixture behavior is controlled by values defined in tests.__init__.py.
    local = _use_local_kleio_server()

    # Image/version come from tests.__init__.py (single source of truth for
    # the test suite). To test a pre-release local kleio-server build, set
    # use_kleio_image = "kleio-server" and use_kleio_version = "12.9.591"
    # there (or edit these variables locally for ad-hoc runs).
    kleio_image = test_settings.use_kleio_image
    kleio_version = test_settings.use_kleio_version
    timeout_secs = 300

    if local:
        token = "mytoken"
        url = "http://localhost:8089"
        server = KleioServer.attach(url, token)
        print("Kleio server attached", server.get_url())
        print("Kleio server version", server.get_version_info())
    else:
        # No pinned external port: KleioServer.start picks a free one, so
        # the suite does not collide with Kleio servers already running
        # for other work on the machine (a long-lived container on the
        # previously fixed 8089 once broke the whole session fixture).
        server = KleioServer.start(
            # KLEIO_HOME comes from tests/__init__.py shared test configuration.
            kleio_home=test_settings.KLEIO_HOME,
            kleio_image=kleio_image,
            kleio_version=kleio_version,
            # Single worker for deterministic tests: with the default of 3
            # workers, requests are routed to any of them and a worker that
            # is still (re)loading its RPC methods answers -32601 Method not
            # found, which made CI flaky (issue #98).
            kleio_server_workers="1",
            # The full suite runs ~20 min and the last Kleio consumer
            # (test_140) comes after a long idle stretch (test_110-130 do
            # not use the server); the default 900 s idle timeout let the
            # server exit mid-suite and every late consumer failed with
            # connection errors.
            kleio_idle_timeout=3600,
            kleio_debug="true",
        )
        print("Kleio server started in Docker", server.container.name)
        print("Kleio server version", server.get_version_info())
    server.set_call_timeout(timeout_secs)

    yield server

    if not local:
        try:
            print("Stopping kleio server", server.container.name)
            server.stop()
        except Exception as e:
            print("Error stopping server", e)
            pass


@pytest.fixture
async def scratch_page(user):
    """Provide an empty NiceGUI page for calling UI-building code directly.

    NiceGUI 2.x attached elements created outside a page to a shared auto-index
    client; NiceGUI 3.x removed that, so tests must build inside an explicit
    page context. Usage: ``with scratch_page(): page._some_render_method()``.
    """
    from nicegui import ui

    @ui.page('/test-scratch')
    def _scratch():
        pass

    await user.open('/test-scratch')

    @contextmanager
    def _page_slot():
        with user.current_layout:
            yield

    return _page_slot


@pytest.fixture
def fake_db():
    mock_db = MagicMock()
    mock_db.session.return_value.__enter__.return_value.execute.return_value = []
    return mock_db


@pytest.fixture
def fake_kserver():
    fake_kserver = MagicMock()
    return fake_kserver


@pytest.fixture
def fake_timelink_app(fake_db, fake_kserver):
    mock_app = MagicMock()
    mock_app.database = fake_db
    mock_app.kleio_server = fake_kserver
    mock_app.storage = MagicMock()
    mock_app.storage.user = {"is_admin": False}
    return mock_app


@pytest.fixture
def fake_user(monkeypatch):
    """Fake logged in user."""

    from nicegui import app

    monkeypatch.setattr(
        type(app.storage),
        "user",
        property(lambda self: {"username": "test_user", "user_id": 1, "is_admin": False, "projects_loaded": True}),
    )
    return app.storage.user


@pytest.fixture
def fake_admin(monkeypatch):
    """Fake logged in user."""

    from nicegui import app

    monkeypatch.setattr(
        type(app.storage),
        "user",
        property(lambda self: {"username": "admin_test_user", "user_id": 2, "is_admin": True, "projects_loaded": True}),
    )
    return app.storage.user


@pytest.fixture(autouse=True)
def _isolated_mcp_project_registry(tmp_path, monkeypatch):
    """Keep the machine project registry out of the test suite.

    The MCP database index unions the project registry
    (~/.timelink/projects.json); without this isolation, projects
    registered on the development machine leak into tests that build
    synthetic homes. An explicit ``registry`` setting is still honored.

    The library default goes to the same file: a test that registers a
    project without saying where (a command of the CLI has no registry
    option) must not write into the registry of the developer either.
    """
    from pathlib import Path

    from timelink.api import projects
    from timelink.mcp.config import McpSettings

    isolated = tmp_path / "projects.json"
    monkeypatch.setattr(
        McpSettings,
        "resolved_registry",
        lambda self: Path(self.registry).expanduser() if self.registry else isolated,
    )
    monkeypatch.setattr(projects, "DEFAULT_REGISTRY", isolated)


@pytest.fixture
def empty_db(request):
    """An empty database for a test that imports generated Kleio translations

    Parametrize it indirectly with ``tests.kleio_import_helpers.test_set``
    to run the test on SQLite and on PostgreSQL.
    """
    from timelink.api.database import TimelinkDatabase
    from timelink.api.database_postgres import start_postgres_server

    from tests.kleio_import_helpers import db_path, wait_for_postgres_server

    db_type, db_name = request.param

    if db_type == "postgres":
        # in case this test is the one that starts the server
        start_postgres_server(db_name)
        wait_for_postgres_server()

    database = TimelinkDatabase(db_name=db_name, db_type=db_type, db_path=db_path, drop_if_exists=True)

    try:
        yield database
    finally:
        database.session().close()
        database.drop_db()
