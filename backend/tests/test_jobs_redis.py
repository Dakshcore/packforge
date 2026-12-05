"""The job queue with REDIS_URL (app/jobs/queue.py), on a real server and a real Redis.

The first two tests are the TS e2e tests "job queue (BullMQ) and S3 storage
for exports and renders" and "job progress over WebSocket, with the work done
by a separate worker process". The rest are added.

Needs Redis at TEST_REDIS_URL (default redis://localhost:6380, the port
docker-compose.yml gives it); skipped when nothing answers there, as the TS
test is. S3 is the stub in tests/s3stub.py instead of S3Mock in Docker.
Each test uses its own QUEUE_PREFIX, so a dev API or worker on the same Redis
never takes these jobs.
"""

import asyncio
import base64
import os
import socket
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest
from arq.constants import result_key_prefix
from fastapi import FastAPI

from app import worker
from app.config import Settings
from app.engine import AiProviderError
from app.main import create_app
from tests.design_setup import COMPLIANCE, make_design
from tests.helpers import make_settings, who
from tests.s3stub import S3Stub, s3_stub
from tests.server import open_socket, serve

REDIS = os.environ.get("TEST_REDIS_URL", "redis://localhost:6380")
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


def _reachable(url: str) -> bool:
    parts = urlsplit(url)
    try:
        socket.create_connection((parts.hostname or "localhost", parts.port or 6379), timeout=1).close()
    except OSError:
        return False
    return True


@pytest.fixture
def redis_url() -> str:
    if not _reachable(REDIS):
        pytest.skip(f"redis not running at {REDIS} (set TEST_REDIS_URL, or docker compose up -d redis)")
    return REDIS


@pytest.fixture
def prefix() -> str:
    return f"pf-test-{os.getpid()}-{time.time_ns()}"


@pytest.fixture
def s3() -> Iterator[S3Stub]:
    with s3_stub() as stub:
        yield stub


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


def s3_settings(stub: S3Stub) -> dict[str, Any]:
    return {
        "s3_bucket": "packforge-exports",
        "s3_endpoint": stub.url,
        "s3_force_path_style": "true",
        "s3_region": "us-east-1",
        "s3_access_key_id": "test",
        "s3_secret_access_key": "test",
    }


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


# --- the TS e2e tests ---


async def test_job_queue_and_s3_storage_for_exports_and_renders(
    tables_url: str, engine_bridge_url: str, redis_url: str, prefix: str, s3: S3Stub
) -> None:
    app = create_app(queue_settings(tables_url, engine_bridge_url, redis_url, prefix, **s3_settings(s3)))
    async with running(app) as api, httpx.AsyncClient() as outside:
        h = who("u-q", "org-q")
        d = await make_design(api, h)
        rep = await api.post(f"/designs/{d.design_id}/compliance", headers=h, json=COMPLIANCE)
        assert (await api.post(f"/compliance/{rep.json()['id']}/approve", headers=h)).status_code == 200
        assert (await api.post(f"/designs/{d.design_id}/preflight", headers=h)).status_code == 201

        # Waiting export: same response as inline, plus the stored copy.
        svg = await api.post(f"/designs/{d.design_id}/exports", headers=h, json={"kind": "SVG"})
        assert svg.status_code == 201, svg.text
        assert "PackForge Free plan" in svg.json()["content"]
        assert svg.json()["storageKey"].startswith("exports/org-q/") and svg.json()["storageKey"].endswith(
            ".svg"
        )
        stored = await outside.get(svg.json()["downloadUrl"])
        assert stored.status_code == 200
        assert stored.text == svg.json()["content"]

        # async: 202 and a job id; the result is fetched from /jobs/:id by the same org only.
        pdf = await api.post(
            f"/designs/{d.design_id}/exports", headers=h, json={"kind": "PROOF_PDF", "async": True}
        )
        assert pdf.status_code == 202, pdf.text
        job_id = pdf.json()["jobId"]
        assert pdf.json() == {"jobId": job_id, "state": pdf.json()["state"], "statusUrl": "/jobs/" + job_id}
        assert (await api.get("/jobs/" + job_id, headers=who("u-q2", "org-q2"))).status_code == 404
        done = await poll(api, job_id, h)
        assert done["state"] == "completed", done
        assert base64.b64decode(done["result"]["content"])[:5] == b"%PDF-"
        link = await api.get(f"/exports/{done['result']['id']}/download", headers=h)
        assert link.status_code == 200
        assert (await outside.get(link.json()["url"])).content[:5] == b"%PDF-"
        other = await api.get(f"/exports/{done['result']['id']}/download", headers=who("u-q2", "org-q2"))
        assert other.status_code == 404

        # Artwork render job spends "render" credits (2). Balance: 30 - 5 - 5 = 20 before it.
        art = await api.post(
            "/ai/artwork", headers=h, json={**ARTWORK, "productName": "Masala", "async": True}
        )
        assert art.status_code == 202, art.text
        art_done = await poll(api, art.json()["jobId"], h)
        assert art_done["state"] == "completed", art_done
        assert "<svg" in art_done["result"]["svg"]
        assert art_done["result"]["creditsRemaining"] == 18

        # Not enough credits: refused before queueing.
        broke = who("u-q3", "org-q3")
        for _ in range(3):
            directions = {"productName": "x", "category": "food", "minimalism": 50}
            assert (await api.post("/ai/directions", headers=broke, json=directions)).status_code == 200
        refused = await api.post("/ai/artwork", headers=broke, json={**ARTWORK, "productName": "Masala"})
        assert refused.status_code == 402


async def test_job_progress_over_websocket_with_a_separate_worker(
    tables_url: str, engine_bridge_url: str, redis_url: str, prefix: str
) -> None:
    # The API serves HTTP and the socket, and runs no jobs.
    settings = queue_settings(
        tables_url, engine_bridge_url, redis_url, prefix, queue_worker="off", queue_wait_ms=300
    )
    app = create_app(settings)
    stop = asyncio.Event()
    worker_task: asyncio.Task[None] | None = None
    async with running(app) as api:
        url = str(api.base_url).rstrip("/")
        h = who("u-ws2", "org-ws2")
        # Nothing consumes the queue yet: async answers 202,
        # and a waiting request gives up after QUEUE_WAIT_MS.
        dirs = await api.post(
            "/ai/directions",
            headers=h,
            json={"productName": "Chai", "category": "food", "minimalism": 30, "async": True},
        )
        assert dirs.status_code == 202, dirs.text
        assert dirs.json()["statusUrl"] == "/jobs/" + dirs.json()["jobId"]
        direction = {**DIRECTION, "palette": ["#112233"], "motif": "organic"}
        art = await api.post(
            "/ai/artwork", headers=h, json={**ARTWORK, "direction": direction, "productName": "Chai"}
        )
        assert art.status_code == 202, art.text
        assert art.json()["state"] == "waiting"

        async with open_socket(url) as s, open_socket(url) as other:
            await s.send({"type": "auth", "headers": h})
            await other.send({"type": "auth", "headers": who("u-ws3", "org-ws3")})
            await s.next(lambda m: m["type"] == "ready")
            await other.next(lambda m: m["type"] == "ready")
            ch_dirs, ch_art = "job:" + dirs.json()["jobId"], "job:" + art.json()["jobId"]
            await s.send({"type": "subscribe", "channel": ch_dirs})
            await s.send({"type": "subscribe", "channel": ch_art})
            await other.send({"type": "subscribe", "channel": ch_dirs})
            snap = await s.next(lambda m: m["type"] == "snapshot" and m["channel"] == ch_dirs)
            assert snap["data"] == {"id": dirs.json()["jobId"], "name": "directions", "state": "waiting"}
            assert (await s.next(lambda m: m["type"] == "snapshot" and m["channel"] == ch_art))["data"][
                "state"
            ] == "waiting"
            # Another org cannot follow the job, and learns nothing about it.
            assert (await other.next(lambda m: m.get("channel") == ch_dirs))["message"] == "job not found"

            # The credit gate checks the balance when a job is queued; the job spends when it runs.
            # A FREE org (30 credits) can queue 4 direction sets (10 each) while nothing runs: the
            # fourth fails in the worker with 402, and the socket reports that status.
            poor = who("u-ws4", "org-ws4")
            poor_ids = []
            for i in range(4):
                body = {
                    "productName": "x",
                    "category": "food",
                    "minimalism": 50,
                    "baseSeed": i,
                    "async": True,
                }
                r = await api.post("/ai/directions", headers=poor, json=body)
                assert r.status_code == 202, r.text
                poor_ids.append(r.json()["jobId"])
            async with open_socket(url, poor) as p:
                await p.next(lambda m: m["type"] == "ready")
                for job_id in poor_ids:
                    await p.send({"type": "subscribe", "channel": "job:" + job_id})

                # Start the worker: progress and the result arrive through Redis on the API's socket.
                worker_settings = settings.model_copy(update={"queue_worker": None})
                worker_task = asyncio.create_task(worker.run(worker_settings, stop))
                final = ("completed", "failed")
                done_dirs = await s.next(lambda m: m.get("channel") == ch_dirs and m["type"] in final)
                assert done_dirs["type"] == "completed", done_dirs
                assert len(done_dirs["data"]["result"]["directions"]) == 6
                done_art = await s.next(lambda m: m.get("channel") == ch_art and m["type"] in final)
                assert done_art["type"] == "completed", done_art
                assert "<svg" in done_art["data"]["result"]["svg"]
                # 30 credits, minus 10 for directions and 2 for artwork; the jobs may finish in either order.
                remaining = [
                    done_dirs["data"]["result"]["creditsRemaining"],
                    done_art["data"]["result"]["creditsRemaining"],
                ]
                assert min(remaining) == 18

                # Progress came before the terminal message, in order, ending at the "saving" stage.
                steps = [m["data"] for m in s.msgs if m["type"] == "progress" and m["channel"] == ch_dirs]
                assert [step["stage"] for step in steps] == ["generating", "saving"]
                assert all(b["percent"] > a["percent"] for a, b in zip(steps, steps[1:], strict=False))
                last_progress = max(
                    i for i, m in enumerate(s.msgs) if m["type"] == "progress" and m["channel"] == ch_dirs
                )
                assert s.msgs.index(done_dirs) > last_progress
                assert not [m for m in other.msgs if m["type"] in ("progress", "completed")]

                # Subscribing after the job finished gives the snapshot and the terminal message at once.
                count = len(s.msgs)
                await s.send({"type": "subscribe", "channel": ch_dirs})
                late = await s.next(
                    lambda m: m["type"] == "completed" and m["channel"] == ch_dirs, after=count
                )
                assert len(late["data"]["result"]["directions"]) == 6
                assert late["data"]["progress"]["stage"] == "saving"

                ends = []
                for job_id in poor_ids:
                    ends.append(
                        await p.next(
                            lambda m, c="job:" + job_id: m.get("channel") == c and m["type"] in final
                        )
                    )
                assert sorted(m["type"] for m in ends) == ["completed", "completed", "completed", "failed"]
                failed = next(m for m in ends if m["type"] == "failed")
                assert failed["data"]["error"]["status"] == 402, failed
                assert "insufficient credits" in failed["data"]["error"]["message"]
                assert failed["data"]["state"] == "failed"
    stop.set()
    if worker_task is not None:
        await worker_task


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
