"""Tests for decision D6: public read access, rate limiting, admin users."""

# pylint: disable=import-error
from nicegui import app as nicegui_app
import pytest

from timelink.web.timelink_web import (
    PUBLIC_READ_ROUTES,
    AuthMiddleware,
    RateLimiter,
    _public_project_exists,
)

pytest_plugins = ['nicegui.testing.plugin', 'nicegui.testing.user_plugin']


class TestRateLimiter:
    def test_allows_within_limit(self):
        limiter = RateLimiter(per_minute=60)
        assert all(limiter.allow("1.2.3.4") for _ in range(60))

    def test_blocks_over_limit_and_recovers(self):
        limiter = RateLimiter(per_minute=60)
        for _ in range(60):
            assert limiter.allow("1.2.3.4")
        assert not limiter.allow("1.2.3.4")
        assert 1 <= limiter.retry_after("1.2.3.4") <= 60

    def test_buckets_are_per_ip(self):
        limiter = RateLimiter(per_minute=5)
        for _ in range(5):
            assert limiter.allow("10.0.0.1")
        assert not limiter.allow("10.0.0.1")
        assert limiter.allow("10.0.0.2")


class FakeRequest:
    def __init__(self, path, method="GET"):
        from types import SimpleNamespace
        self.url = SimpleNamespace(path=path)
        self.method = method
        self.client = SimpleNamespace(host="10.0.0.9")


class FakeResponse:
    def __init__(self, status_code=200):
        self.status_code = status_code


async def call_middleware(monkeypatch, path, method="GET",
                          authenticated=False, is_admin=False,
                          public_project=True):
    """Run AuthMiddleware.dispatch against a stubbed environment."""
    monkeypatch.setattr(type(nicegui_app.storage), "user",
                        property(lambda self: {
                            "authenticated": authenticated,
                            "is_admin": is_admin,
                        }))
    monkeypatch.setattr(
        "timelink.web.timelink_web._public_project_exists",
        lambda: public_project)

    passed = {}

    async def call_next(request):
        passed["path"] = request.url.path
        return FakeResponse(200)

    middleware = AuthMiddleware(app=None)
    response = await middleware.dispatch(FakeRequest(path, method), call_next)
    return response, passed


@pytest.mark.asyncio
async def test_anonymous_public_read_allowed_when_project_public(monkeypatch):
    response, passed = await call_middleware(
        monkeypatch, "/id/some-person", public_project=True)
    assert response.status_code == 200
    assert passed["path"] == "/id/some-person"


@pytest.mark.asyncio
async def test_anonymous_redirected_when_no_public_project(monkeypatch):
    response, passed = await call_middleware(
        monkeypatch, "/id/some-person", public_project=False)
    assert passed == {}
    assert response.status_code in (302, 307)
    assert "login" in response.headers["location"]


@pytest.mark.asyncio
async def test_anonymous_public_read_rejects_writes(monkeypatch):
    response, passed = await call_middleware(
        monkeypatch, "/id/some-person", method="POST", public_project=True)
    assert passed == {}
    assert response.status_code in (302, 307)


@pytest.mark.asyncio
async def test_anonymous_non_public_route_redirects(monkeypatch):
    response, passed = await call_middleware(
        monkeypatch, "/project_admin", public_project=True)
    assert passed == {}
    assert "login" in response.headers["location"]


@pytest.mark.asyncio
async def test_anonymous_api_gets_401(monkeypatch):
    response, passed = await call_middleware(monkeypatch, "/api/get/x")
    assert passed == {}
    assert response.status_code == 401


@pytest.mark.asyncio
async def test_authenticated_bypasses_public_gate(monkeypatch):
    response, passed = await call_middleware(
        monkeypatch, "/project_admin", authenticated=True,
        is_admin=True, public_project=False)
    assert response.status_code == 200
    assert passed["path"] == "/project_admin"


@pytest.mark.asyncio
async def test_rate_limit_throttles_anonymous(monkeypatch):
    from timelink.web.timelink_web import rate_limiter

    monkeypatch.setattr(
        "timelink.web.timelink_web.RATE_LIMIT_EXEMPT_PREFIXES", ("/_nicegui",))
    # exhaust the bucket for the fake request's client IP (10.0.0.9)
    rate_limiter._buckets["10.0.0.9"] = (0.0, __import__("time").monotonic())
    response, passed = await call_middleware(
        monkeypatch, "/id/some-person", public_project=True)
    assert passed == {}
    assert response.status_code == 429
    assert "Retry-After" in response.headers


def test_public_read_routes_are_read_only_paths():
    for route in PUBLIC_READ_ROUTES:
        assert route.startswith("/") and "admin" not in route


def test_public_project_check_real_db(monkeypatch):
    """The cached check answers against a real users database."""
    from timelink.api.database import TimelinkDatabase  # noqa: F401
    from timelink.web.models.user_database import UserDatabase
    from timelink.web.models.project import Project
    from timelink.web.models.user import UserBase
    from pathlib import Path
    from tests import TEST_DIR

    db = UserDatabase(db_name="public_read_test", db_type="sqlite",
                      db_path=Path(TEST_DIR, "sqlite"))
    UserBase.metadata.create_all(db.engine)

    class FakeUsersDB:
        session = db.session

    class FakeWebapp:
        users_db = FakeUsersDB()

    monkeypatch.setattr(nicegui_app.state, "webapp", FakeWebapp(),
                        raising=False)
    # clear the cache so the check runs against the real db
    monkeypatch.delattr(_public_project_exists, "_cache", raising=False)
    assert _public_project_exists() is False

    with db.session() as session:
        session.add(Project(name="public proj", public_read=True))
        session.commit()

    monkeypatch.delattr(_public_project_exists, "_cache", raising=False)
    assert _public_project_exists() is True

    with db.session() as session:
        session.query(Project).delete()
        session.commit()
    db.drop_db()
