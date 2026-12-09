from nicegui import ui, app
from timelink.web import timelink_web_utils
import os
import secrets
import sys
import threading
import time
from pathlib import Path
from apscheduler.schedulers.asyncio import AsyncIOScheduler
from fastapi.responses import HTMLResponse, JSONResponse, RedirectResponse
from starlette.middleware.base import BaseHTTPMiddleware


# --- Pages ---
from timelink.web.pages import login, homepage, github_login
from timelink.web.pages import admin_users_page as admin_users

port = 8000
kserver = None
database = None
project_path = Path.cwd()
database_type = "sqlite"
job_scheduler = AsyncIOScheduler()


# --- Decision D6: public databases, no registration, bot protection ---

# read-only routes an anonymous visitor may open while some project is
# public_read (writes, /api and admin always require authentication)
PUBLIC_READ_ROUTES = (
    "/id/", "/tables/", "/all_tables/", "/search", "/search_tables",
    "/search_names", "/search_tables_sql", "/freeform_search",
    "/explore", "/people", "/families", "/calendar", "/sources",
)

RATE_LIMIT_PER_MINUTE = int(os.environ.get("TIMELINK_RATE_LIMIT_PER_MINUTE", "60"))
RATE_LIMIT_EXEMPT_PREFIXES = ("/_nicegui",)


class RateLimiter:
    """Per-IP token bucket (D6.1). Single-process, in-memory."""

    def __init__(self, per_minute: int = RATE_LIMIT_PER_MINUTE):
        self.per_minute = per_minute
        self.capacity = max(per_minute, 1)  # burst = one minute's worth
        self._buckets = {}
        self._lock = threading.Lock()

    def allow(self, client_ip: str) -> bool:
        now = time.monotonic()
        with self._lock:
            tokens, last = self._buckets.get(client_ip, (self.capacity, now))
            tokens = min(self.capacity, tokens + (now - last) * self.per_minute / 60.0)
            if tokens < 1:
                self._buckets[client_ip] = (tokens, now)
                return False
            self._buckets[client_ip] = (tokens - 1, now)
            return True

    def retry_after(self, client_ip: str) -> int:
        """Seconds until a token is available again."""
        tokens, last = self._buckets.get(client_ip, (self.capacity, time.monotonic()))
        deficit = 1 - tokens
        return max(1, int(deficit * 60.0 / self.per_minute)) if deficit > 0 else 1


rate_limiter = RateLimiter()


def _public_project_exists() -> bool:
    """True while at least one project is marked public_read (cached 30s)."""
    from timelink.web.models.project import Project

    now = time.monotonic()
    cache = getattr(_public_project_exists, "_cache", None)
    if cache and now - cache[0] < 5:
        return cache[1]
    result = False
    try:
        db = app.state.webapp.users_db
        with db.session() as session:
            result = session.query(Project).filter(Project.public_read.is_(True)).count() > 0
    except Exception as e:
        # users database not ready yet: fail closed, no public access
        print(f"public project check failed: {e}")
        result = False
    _public_project_exists._cache = (now, result)
    return result


class AuthMiddleware(BaseHTTPMiddleware):
    async def dispatch(self, request, call_next):
        path = request.url.path
        authenticated = app.storage.user.get('authenticated', False)

        # rate limiting (D6.1): anonymous visitors only; assets exempt
        if not authenticated and not path.startswith(RATE_LIMIT_EXEMPT_PREFIXES):
            client_ip = request.client.host if request.client else "unknown"
            if not rate_limiter.allow(client_ip):
                headers = {"Retry-After": str(rate_limiter.retry_after(client_ip))}
                if path.startswith("/api"):
                    return JSONResponse(
                        {"detail": "Rate limit exceeded"}, status_code=429,
                        headers=headers)
                return HTMLResponse(
                    "<h1>429 Too Many Requests</h1>"
                    "<p>Too many requests from your address. Try again shortly.</p>",
                    status_code=429, headers=headers)

        if authenticated:
            if path.startswith("/admin") and not app.storage.user.get("is_admin", False):
                return RedirectResponse("/")
            return await call_next(request)

        # anonymous requests
        if path in {'/login', '/github/login', '/github/callback'}:
            return await call_next(request)
        if path.startswith('/_nicegui'):
            # nicegui static assets and websockets must load for the
            # login page itself to render (regression guard: without
            # this the anonymous redirect breaks the login page)
            return await call_next(request)
        if path.startswith('/api'):
            # API callers get a 401, not a login-page redirect
            return JSONResponse({'detail': 'Not authenticated'}, status_code=401)
        if path.startswith('/admin'):
            return RedirectResponse("/")
        if (
            path.startswith(PUBLIC_READ_ROUTES)
            and request.method in ("GET", "HEAD")
            and _public_project_exists()
        ):
            return await call_next(request)
        return RedirectResponse(f'/login?redirect_to={path}')


async def initial_setup():
    """Connect to the Kleio Server and load settings found on the .env"""

    timelink_app_settings = await timelink_web_utils.run_setup(
        home_path=project_path,
        job_scheduler=job_scheduler,
        database_type=database_type
    )
    app.state.webapp = timelink_app_settings

    from timelink.web.api import router as api_router
    app.include_router(api_router, prefix="/api")

    login.Login(timelink_app=timelink_app_settings)
    admin_users.AdminUsersPage(timelink_app=timelink_app_settings)
    github_login.GithubLoginPage(timelink_app=timelink_app_settings)
    homepage.HomePage(timelink_app=timelink_app_settings)
    timelink_app_settings.job_scheduler.start()


if "--port" in sys.argv:
    idx = sys.argv.index("--port") + 1
    if idx < len(sys.argv):
        port = int(sys.argv[idx])

if "--directory" in sys.argv:
    idx = sys.argv.index("--directory") + 1
    if idx < len(sys.argv):
        project_path = Path(sys.argv[idx]).resolve()

if "--database" in sys.argv:
    idx = sys.argv.index("--database") + 1
    if idx < len(sys.argv):
        database_type = sys.argv[idx]

app.add_middleware(AuthMiddleware)
app.on_startup(initial_setup)

if __name__ in {'__main__', '__mp_main__'}:
    storage_secret = os.environ.get("TIMELINK_STORAGE_SECRET")
    if not storage_secret:
        # without a stable secret, browser storage is invalidated on restart
        storage_secret = secrets.token_urlsafe(32)
        print("WARNING: TIMELINK_STORAGE_SECRET not set; using an ephemeral "
              "secret — user storage will not survive restarts.")
    # Real-sized project databases make some page builds take longer
    # than the 3s default (e.g. search results); allow up to a minute.
    response_timeout = float(os.environ.get("TIMELINK_RESPONSE_TIMEOUT", "60"))
    ui.run(title='Timelink Web Interface', port=int(port), storage_secret=storage_secret,
           response_timeout=response_timeout)
