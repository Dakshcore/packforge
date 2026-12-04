"""GET /health and startup. Ported from e2e.test.mjs "health is public"."""

import httpx
import pytest

from app.main import create_app
from tests.helpers import make_settings


async def test_health_answers_ok_without_any_login(db_client: httpx.AsyncClient) -> None:
    response = await db_client.get("/health")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}
    assert response.headers["content-type"] == "application/json; charset=utf-8"


async def test_health_accepts_a_trailing_slash(db_client: httpx.AsyncClient) -> None:
    response = await db_client.get("/health/")
    assert response.status_code == 200
    assert response.json() == {"status": "ok", "db": "ok"}


async def test_health_is_a_generic_500_when_the_database_is_down(client: httpx.AsyncClient) -> None:
    response = await client.get("/health")
    assert response.status_code == 500
    assert response.json() == {"statusCode": 500, "message": "Internal server error"}


async def test_startup_succeeds_and_logs_the_modes(database_url: str, capsys: pytest.CaptureFixture) -> None:
    app = create_app(make_settings(database_url=database_url, auth_mode="dev-headers"))
    async with app.router.lifespan_context(app):
        pass
    assert (
        "PackForge API listening on http://localhost:4000"
        " (auth: dev-headers, ai: mock, queue: inline, storage: inline)"
    ) in capsys.readouterr().out


async def test_startup_fails_without_a_reachable_database() -> None:
    app = create_app(make_settings())
    with pytest.raises(OSError):
        async with app.router.lifespan_context(app):
            pass


@pytest.mark.parametrize(
    ("overrides", "message"),
    [
        ({"ai_provider": "magic"}, "AI_PROVIDER must be mock or remote, got magic"),
        ({"ai_provider": "remote"}, "AI_PROVIDER=remote needs REPLICATE_API_TOKEN or OPENAI_API_KEY"),
    ],
)
async def test_startup_refuses_a_misconfigured_ai_provider(overrides: dict, message: str) -> None:
    app = create_app(make_settings(**overrides))
    with pytest.raises(RuntimeError, match=message):
        async with app.router.lifespan_context(app):
            pass
    await app.state.engine.dispose()
