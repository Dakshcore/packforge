"""Shared test setup.

Database tests need a Postgres database named by TEST_DATABASE_URL, e.g.
    TEST_DATABASE_URL=postgresql://packforge:packforge@localhost:5432/packforge_test
Without it they are skipped (CI always sets it). Everything else runs without
a database.
"""

import os
import secrets
import socket
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator
from contextlib import AbstractAsyncContextManager, asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from app.config import Settings, get_settings
from app.db.migrate import PRISMA_MIRRORED
from app.main import create_app
from tests.bridge import start_bridge
from tests.dbtools import REPO_ROOT, prisma_sql, run_script, with_schema
from tests.helpers import UNREACHABLE_ENGINE_URL, client_for, make_settings
from tests.s3stub import S3Stub, s3_stub
from tests.test_shared_fixtures import node_runs_typescript


@pytest.fixture(autouse=True)
def clean_env(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Hide the developer's own settings (AUTH_MODE, SENTRY_DSN, ...) from every test."""
    for name in Settings.model_fields:
        monkeypatch.delenv(name.upper(), raising=False)
    get_settings.cache_clear()
    yield
    get_settings.cache_clear()


@pytest.fixture
def database_url() -> str:
    url = os.environ.get("TEST_DATABASE_URL")
    if not url:
        pytest.skip("set TEST_DATABASE_URL to run the database tests")
    return url


@pytest.fixture
async def new_schema(database_url: str) -> AsyncIterator[Callable[[], Awaitable[str]]]:
    """Call `await new_schema()` for a URL pointing at a fresh, empty schema.

    Every schema made this way is dropped (with its tables) after the test.
    """
    made: list[str] = []

    async def make() -> str:
        name = "test_" + secrets.token_hex(6)
        await run_script(database_url, f'CREATE SCHEMA "{name}"')
        made.append(name)
        return with_schema(database_url, name)

    yield make
    for name in made:
        await run_script(database_url, f'DROP SCHEMA "{name}" CASCADE')


@pytest.fixture
async def tables_url(new_schema: Callable[[], Awaitable[str]]) -> str:
    """URL of a fresh schema holding every table, built from Prisma's migration SQL (as in production)."""
    url = await new_schema()
    for name in PRISMA_MIRRORED:
        await run_script(url, prisma_sql(name))
    return url


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    """Client for an app whose database is unreachable."""
    async with client_for(create_app(make_settings())) as c:
        yield c


@pytest.fixture
async def db_client(database_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """Client for an app connected to the test database."""
    async with client_for(create_app(make_settings(database_url=database_url))) as c:
        yield c


# --- the whole API, as apps/api/test/e2e.test.mjs runs it ---


@pytest.fixture(scope="session")
def engine_bridge_url() -> Iterator[str]:
    """One engine bridge (services/engine-bridge) for the whole test run. Skips without Node 22.18+."""
    if not (REPO_ROOT / "packages" / "dielines").exists():
        pytest.skip("needs the full repository (packages/dielines)")
    if not node_runs_typescript():
        pytest.skip("needs Node 22.18+ to run the engine bridge")
    bridge = start_bridge()
    yield bridge.url
    bridge.stop()


ApiFactory = Callable[..., AbstractAsyncContextManager[httpx.AsyncClient]]


@pytest.fixture
def api_factory(tables_url: str) -> ApiFactory:
    """Make clients for the full app on this test's fresh database.

    Set up like the TS e2e test: AUTH_MODE=dev-headers, ADMIN_USER_IDS=admin1,
    and no payment, queue, S3 or prepress settings. Keyword arguments change
    settings, the way the TS test changes process.env:

        async with api_factory(stripe_secret_key="sk_test_x") as api: ...

    Engine calls fail (an unreachable bridge) unless you pass
    `engine_bridge_url=engine_bridge_url` (the fixture), or use `engine_api`.
    """

    @asynccontextmanager
    async def make(**overrides: Any) -> AsyncIterator[httpx.AsyncClient]:
        values: dict[str, Any] = {
            "database_url": tables_url,
            "auth_mode": "dev-headers",
            "admin_user_ids": "admin1",
            "engine_bridge_url": UNREACHABLE_ENGINE_URL,
        }
        values.update(overrides)
        async with client_for(create_app(make_settings(**values))) as client:
            yield client

    return make


@pytest.fixture
async def api(api_factory: ApiFactory) -> AsyncIterator[httpx.AsyncClient]:
    """The full app with dev-header auth on a fresh database; no engine. Send `who(...)` as headers."""
    async with api_factory() as client:
        yield client


@pytest.fixture
async def engine_api(api_factory: ApiFactory, engine_bridge_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """Like `api`, with the engine bridge running (dielines, preflight, exports, AI mock)."""
    async with api_factory(engine_bridge_url=engine_bridge_url) as client:
        yield client


# --- Redis and S3, for the job queue tests (test_e2e.py, test_jobs_redis.py) ---

TEST_REDIS_URL = os.environ.get("TEST_REDIS_URL", "redis://localhost:6380")


def _reachable(url: str) -> bool:
    parts = urlsplit(url)
    try:
        socket.create_connection((parts.hostname or "localhost", parts.port or 6379), timeout=1).close()
    except OSError:
        return False
    return True


@pytest.fixture
def redis_url() -> str:
    """TEST_REDIS_URL (default redis://localhost:6380, docker-compose.yml's port).

    Skips the test when nothing answers there.
    """
    if not _reachable(TEST_REDIS_URL):
        pytest.skip(
            f"redis not running at {TEST_REDIS_URL} (set TEST_REDIS_URL, or docker compose up -d redis)"
        )
    return TEST_REDIS_URL


@pytest.fixture
def s3() -> Iterator[S3Stub]:
    """The S3 stand-in from tests/s3stub.py (the TS test uses S3Mock in Docker)."""
    with s3_stub() as stub:
        yield stub
