"""Helpers shared by the tests (fixtures live in conftest.py)."""

import json
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx
from fastapi import FastAPI

from app.config import Settings

# Port 9 ("discard") has nothing listening, so connecting fails at once.
UNREACHABLE_DATABASE_URL = "postgresql://packforge:packforge@127.0.0.1:9/packforge"
UNREACHABLE_ENGINE_URL = "http://127.0.0.1:9"


def make_settings(**overrides: object) -> Settings:
    values: dict[str, object] = {"database_url": UNREACHABLE_DATABASE_URL}
    values.update(overrides)
    return Settings(**values)  # type: ignore[arg-type]


@asynccontextmanager
async def client_for(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """An HTTP client that calls the app in-process (no server, no network).

    raise_app_exceptions=False: a crashing route gives the 500 response a real
    client would see, instead of raising inside the test.
    """
    transport = httpx.ASGITransport(app=app, raise_app_exceptions=False)
    try:
        async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
            yield client
    finally:
        # The app's lifespan (which closes these) does not run under ASGITransport.
        await app.state.engine.dispose()
        await app.state.engine_client.aclose()


FIXTURES = Path(__file__).parent / "fixtures"


def load_fixture(name: str) -> Any:
    """A JSON file from tests/fixtures (written by tools/dump_shared_fixtures.mjs)."""
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def who(user_id: str, org_id: str, role: str | None = None) -> dict[str, str]:
    """Dev-header credentials, as `who()` in apps/api/test/e2e.test.mjs."""
    headers = {"x-user-id": user_id, "x-org-id": org_id}
    if role is not None:
        headers["x-role"] = role
    return headers
