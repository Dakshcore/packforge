"""The job queue with REDIS_URL (app/jobs/queue.py), on a real server and a real Redis.

Checks the TS e2e test does not make: a crash inside a job, how long results
are kept, QUEUE_PREFIX isolation, and an HTTP error inside a job. The two TS
queue tests themselves are in tests/test_e2e.py with the rest of that file.

Needs Redis at TEST_REDIS_URL (default redis://localhost:6380, the port
docker-compose.yml gives it); skipped when nothing answers there (the
`redis_url` fixture in conftest.py). Each test uses its own QUEUE_PREFIX, so a
dev API or worker on the same Redis never takes these jobs.
"""

import asyncio
import os
import time
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

import httpx
import pytest
from arq.constants import result_key_prefix
from fastapi import FastAPI

from app.config import Settings
from app.engine import AiProviderError
from app.main import create_app
from tests.helpers import make_settings, who
from tests.server import serve

DIRECTION = {
    "id": "d1",
    "name": "Bold",
    "rationale": "r",
    "minimalism": 40,
    "seed": 7,
    "palette": ["#112233", "#ffcc00"],
    "motif": "geometric",
}
ARTWORK = {"direction": DIRECTION, "panelId": "front", "role": "front", "widthMm": 90, "heightMm": 150}


@pytest.fixture
def prefix() -> str:
    return f"pf-test-{os.getpid()}-{time.time_ns()}"


def queue_settings(
    tables_url: str, engine_bridge_url: str, redis_url: str, prefix: str, **more: Any
) -> Settings:
    return make_settings(
        database_url=tables_url,
        auth_mode="dev-headers",
        admin_user_ids="admin1",
        engine_bridge_url=engine_bridge_url,
        redis_url=redis_url,
        queue_prefix=prefix,
        **more,
    )


@asynccontextmanager
async def running(app: FastAPI) -> AsyncIterator[httpx.AsyncClient]:
    """The app on a real port (its lifespan connects to Redis), and a client for it."""
    async with serve(app) as url, httpx.AsyncClient(base_url=url, timeout=60) as client:
        yield client


async def poll(api: httpx.AsyncClient, job_id: str, headers: dict[str, str]) -> dict[str, Any]:
    for _ in range(300):
        status = await api.get("/jobs/" + job_id, headers=headers)
        if status.json().get("state") in ("completed", "failed"):
            return status.json()
        await asyncio.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish")


# --- added ---


async def test_a_crash_in_a_job_is_a_500_and_a_failed_job_kept_for_7_days(
    tables_url: str, engine_bridge_url: str, redis_url: str, prefix: str
) -> None:
    app = create_app(queue_settings(tables_url, engine_bridge_url, redis_url, prefix))
    real = app.state.engine_client

    class Crashing:
        def __getattr__(self, name: str) -> Any:
            return getattr(real, name)

        async def generate_panel_artwork(self, request: Any) -> Any:
            raise RuntimeError("renderer exploded")

    app.state.jobs.engine = Crashing()
    async with running(app) as api:
        h = who("u-crash", "org-crash")
        waited = await api.post("/ai/artwork", headers=h, json={**ARTWORK, "productName": "x"})
        assert waited.status_code == 500
        assert waited.json() == {"statusCode": 500, "message": "render job failed: renderer exploded"}

        queued = await api.post("/ai/artwork", headers=h, json={**ARTWORK, "productName": "x", "async": True})
        job_id = queued.json()["jobId"]
        status = await poll(api, job_id, h)
        assert status == {
            "id": job_id,
            "name": "render",
            "state": "failed",
            "progress": {"stage": "generating", "percent": 10},
            "error": {"status": 500, "message": "renderer exploded"},
        }
        redis = app.state.jobs._redis
        assert 6 * 86400 < await redis.ttl(result_key_prefix + job_id) <= 7 * 86400


async def test_a_completed_job_is_kept_24_hours_and_other_stacks_cannot_see_it(
    tables_url: str, engine_bridge_url: str, redis_url: str, prefix: str
) -> None:
    app = create_app(queue_settings(tables_url, engine_bridge_url, redis_url, prefix))
    other_stack = create_app(queue_settings(tables_url, engine_bridge_url, redis_url, prefix + "-other"))
    async with running(app) as api, running(other_stack) as other_api:
        h = who("u-keep", "org-keep")
        queued = await api.post("/ai/artwork", headers=h, json={**ARTWORK, "productName": "x", "async": True})
        job_id = queued.json()["jobId"]
        status = await poll(api, job_id, h)
        assert list(status) == ["id", "name", "state", "progress", "result"]
        assert status["progress"] == {"stage": "saving", "percent": 90}
        assert 23 * 3600 < await app.state.jobs._redis.ttl(result_key_prefix + job_id) <= 24 * 3600
        # Same org, same Redis, another QUEUE_PREFIX: not this stack's job.
        assert (await other_api.get("/jobs/" + job_id, headers=h)).json()["message"] == "job not found"
        assert (await api.get("/jobs/nope", headers=h)).json()["message"] == "job not found"


async def test_an_http_error_inside_a_job_keeps_its_status(
    tables_url: str, engine_bridge_url: str, redis_url: str, prefix: str
) -> None:
    """The job completes with the error as its outcome; waiting callers get it back in shape B."""
    app = create_app(queue_settings(tables_url, engine_bridge_url, redis_url, prefix))
    real = app.state.engine_client

    class Overloaded:
        def __getattr__(self, name: str) -> Any:
            return getattr(real, name)

        async def generate_panel_artwork(self, request: Any) -> Any:
            raise AiProviderError("mock-procedural-v1", "model overloaded")

    app.state.jobs.engine = Overloaded()
    async with running(app) as api:
        h = who("u-502", "org-502")
        waited = await api.post("/ai/artwork", headers=h, json={**ARTWORK, "productName": "x"})
        assert waited.status_code == 502
        message = "artwork provider mock-procedural-v1 failed: model overloaded"
        assert waited.json() == {"statusCode": 502, "message": message}
        queued = await api.post("/ai/artwork", headers=h, json={**ARTWORK, "productName": "x", "async": True})
        status = await poll(api, queued.json()["jobId"], h)
        assert (status["state"], status["error"]) == ("failed", {"status": 502, "message": message})
        # Completed in the queue's terms, so it is kept 24 hours, not 7 days.
        ttl = await app.state.jobs._redis.ttl(result_key_prefix + queued.json()["jobId"])
        assert ttl <= 24 * 3600
