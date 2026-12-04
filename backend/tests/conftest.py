"""Shared test setup.

Database tests need a Postgres database named by TEST_DATABASE_URL, e.g.
    TEST_DATABASE_URL=postgresql://packforge:packforge@localhost:5432/packforge_test
Without it they are skipped (CI always sets it). Everything else runs without
a database.
"""

import os
import secrets
from collections.abc import AsyncIterator, Awaitable, Callable, Iterator

import httpx
import pytest

from app.config import Settings, get_settings
from app.db.migrate import PRISMA_MIRRORED
from app.main import create_app
from tests.dbtools import prisma_sql, run_script, with_schema
from tests.helpers import client_for, make_settings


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
