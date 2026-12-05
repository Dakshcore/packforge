"""Routes 38-40 without a job queue: POST /ai/artwork, GET /jobs/:id, GET /exports/:id/download.

The first test is the TS e2e test "without REDIS_URL renders run inline and
/jobs is not available". The others are added. The queue itself (REDIS_URL)
is tested in test_jobs_redis.py; the queue's pure helpers at the end.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import Response

from app import ledger, worker
from app.db.models import Export
from app.engine import AiProviderError, GeneratedArtwork
from app.jobs import respond
from app.jobs.queue import _deserialize, _serialize, is_progress
from app.main import create_app
from app.services.storage import Storage
from tests.design_setup import audit_events, sessions_for
from tests.helpers import client_for, make_settings, who
from tests.s3stub import s3_stub

DIRECTION = {
    "id": "d1",
    "name": "Bold",
    "rationale": "r",
    "minimalism": 40,
    "seed": 7,
    "palette": ["#112233"],
    "motif": "stripe",
}
ARTWORK = {
    "direction": DIRECTION,
    "panelId": "front",
    "role": "front",
    "widthMm": 90,
    "heightMm": 150,
    "productName": "Masala",
}


async def ledger_of(api: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    res = await api.get("/billing/ledger", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


# --- the TS e2e test ---


async def test_without_redis_url_renders_run_inline_and_jobs_is_not_available(
    engine_api: httpx.AsyncClient,
) -> None:
    h = who("u-inline", "org-inline")
    art = await engine_api.post("/ai/artwork", headers=h, json=ARTWORK)
    assert art.status_code == 201, art.text
    assert art.json()["creditsRemaining"] == 28
    assert (await engine_api.get("/jobs/123", headers=h)).status_code == 404
    viewer = who("u-inline-v", "org-inline", "Viewer")
    small = {**ARTWORK, "panelId": "f", "role": "f", "widthMm": 1, "heightMm": 1, "productName": "x"}
    assert (await engine_api.post("/ai/artwork", headers=viewer, json=small)).status_code == 403


# --- POST /ai/artwork ---


async def test_artwork_answer_charge_and_audit(engine_api: httpx.AsyncClient) -> None:
    h = who("u-art", "org-art")
    # `async: true` changes nothing without a queue.
    art = await engine_api.post("/ai/artwork", headers=h, json={**ARTWORK, "async": True})
    assert art.status_code == 201, art.text
    body = art.json()
    assert list(body) == ["provider", "panelId", "svg", "creditsRemaining"]
    assert body["provider"] == "mock-procedural-v1"
    assert body["panelId"] == "front"
    assert body["svg"].startswith("<svg")
    spend = (await ledger_of(engine_api, h))[-1]
    assert (spend["debit"], spend["reason"], spend["refId"]) == (2, "render", "artwork:front:7")
    event = (await audit_events(engine_api, h))[0]
    assert (event["action"], event["entityType"], event["entityId"]) == ("ai.artwork", "Org", "org-art")
    assert event["data"] == {"provider": "mock-procedural-v1", "panelId": "front", "directionId": "d1"}


async def test_artwork_checks_in_the_ts_order(api: httpx.AsyncClient, tables_url: str) -> None:
    """Auth (401) before the body (400), then the role (403), then the credits (402)."""
    assert (await api.post("/ai/artwork", json={})).status_code == 401
    h = who("u-ord", "org-ord")
    bad = await api.post("/ai/artwork", headers=h, json={**ARTWORK, "direction": {**DIRECTION, "seed": 1.5}})
    assert bad.status_code == 400
    assert bad.json()["message"] == "validation failed"
    viewer = who("u-ord-v", "org-ord", "Viewer")
    assert (await api.post("/ai/artwork", headers=viewer, json={})).status_code == 400
    assert (await api.post("/ai/artwork", headers=viewer, json=ARTWORK)).status_code == 403
    # Spend the free plan's 30 credits, then ask for a render (2).
    poor = who("u-poor", "org-poor")
    assert (await api.get("/billing", headers=poor)).status_code == 200
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        for reason in ("generation", "generation", "export", "export"):
            await ledger.spend(session, "org-poor", reason, "x")  # type: ignore[arg-type]
    refused = await api.post("/ai/artwork", headers=poor, json=ARTWORK)
    assert refused.status_code == 402
    assert refused.json() == {"statusCode": 402, "message": "insufficient credits: have 0, need 2 for render"}


@pytest.mark.parametrize(
    ("change", "path"),
    [
        ({"direction": {**DIRECTION, "minimalism": 101}}, "direction.minimalism"),
        ({"direction": {**DIRECTION, "palette": []}}, "direction.palette"),
        ({"direction": {**DIRECTION, "motif": "plaid"}}, "direction.motif"),
        ({"direction": {**DIRECTION, "id": ""}}, "direction.id"),
        ({"widthMm": 0}, "widthMm"),
        ({"heightMm": -1}, "heightMm"),
        ({"productName": "x" * 121}, "productName"),
        ({"panelId": ""}, "panelId"),
        ({"async": "yes"}, "async"),
    ],
)
async def test_artwork_body_rules(api: httpx.AsyncClient, change: dict[str, Any], path: str) -> None:
    res = await api.post("/ai/artwork", headers=who("u-v", "org-v"), json={**ARTWORK, **change})
    assert res.status_code == 400, res.text
    assert [issue["path"] for issue in res.json()["issues"]] == [path]


async def test_a_provider_failure_is_a_502_and_spends_nothing(
    tables_url: str, engine_bridge_url: str
) -> None:
    app = create_app(
        make_settings(database_url=tables_url, auth_mode="dev-headers", engine_bridge_url=engine_bridge_url)
    )
    real = app.state.engine_client

    class Failing:
        def __getattr__(self, name: str) -> Any:
            return getattr(real, name)

        async def generate_panel_artwork(self, request: Any) -> GeneratedArtwork:
            raise AiProviderError("mock-procedural-v1", "model overloaded")

    app.state.jobs.engine = Failing()
    async with client_for(app) as api:
        h = who("u-502", "org-502")
        res = await api.post("/ai/artwork", headers=h, json=ARTWORK)
        assert res.status_code == 502
        assert res.json() == {
            "statusCode": 502,
            "message": "artwork provider mock-procedural-v1 failed: model overloaded",
        }
        assert "render" not in [e["reason"] for e in await ledger_of(api, h)]


# --- GET /jobs/:id ---


async def test_job_status_without_a_queue_is_404(api: httpx.AsyncClient) -> None:
    res = await api.get("/jobs/abc", headers=who("u-j", "org-j"))
    assert res.status_code == 404
    assert res.json() == {
        "message": "job queue is not configured (REDIS_URL); work runs inline",
        "error": "Not Found",
        "statusCode": 404,
    }
    assert (await api.get("/jobs/abc")).status_code == 401


# --- GET /exports/:id/download ---


@pytest.fixture
async def exports(tables_url: str) -> AsyncIterator[None]:
    """Two export rows for org-d: one stored on S3 (key exports/org-d/e1.svg), one not."""
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        for export_id, key in (("e1", "exports/org-d/e1.svg"), ("e2", None)):
            session.add(
                Export(
                    id=export_id,
                    design_id="d",
                    org_id="org-d",
                    design_version_hash="h",
                    kind="SVG",
                    watermarked=True,
                    content_hash="c",
                    storage_key=key,
                    created_by_id="u-d",
                )
            )
    yield


async def test_download_errors(api: httpx.AsyncClient, exports: None) -> None:
    h = who("u-d", "org-d")
    assert (await api.get("/exports/e1/download")).status_code == 401
    other = await api.get("/exports/e1/download", headers=who("u-x", "org-x"))
    assert other.status_code == 404
    assert other.json()["message"] == "export not found"
    not_stored = await api.get("/exports/e2/download", headers=h)
    assert not_stored.json() == {
        "message": "export e2 was not stored (S3 was not configured when it ran)",
        "error": "Not Found",
        "statusCode": 404,
    }
    # Stored once, but S3 is not configured now.
    off = await api.get("/exports/e1/download", headers=h)
    assert off.status_code == 503
    assert off.json() == {"statusCode": 503, "message": "S3 storage is not configured (S3_BUCKET)"}


async def test_download_gives_a_fresh_link(api_factory: Any, exports: None) -> None:
    with s3_stub() as stub:
        s3 = {
            "s3_bucket": "packforge-exports",
            "s3_endpoint": stub.url,
            "s3_force_path_style": "true",
            "s3_access_key_id": "test",
            "s3_secret_access_key": "test",
            "s3_url_ttl_seconds": 120,
        }
        await Storage(make_settings(**s3)).put("exports/org-d/e1.svg", b"<svg/>", "image/svg+xml")
        async with api_factory(**s3) as api:
            res = await api.get("/exports/e1/download", headers=who("u-d", "org-d", "Viewer"))
            assert res.status_code == 200, res.text
            body = res.json()
            assert list(body) == ["id", "url", "expiresInSeconds"]
            assert (body["id"], body["expiresInSeconds"]) == ("e1", 120)
        async with httpx.AsyncClient() as client:
            got = await client.get(body["url"])
        assert got.content == b"<svg/>"
        assert got.headers["content-disposition"] == 'attachment; filename="e1.svg"'


# --- the queue's pure helpers ---


def test_respond_gives_the_value_or_202_with_the_job_id() -> None:
    response = Response()
    assert respond(response, {"queued": False, "value": {"a": 1}}) == {"a": 1}
    assert response.status_code == 200  # untouched: the route's own status applies
    queued = respond(response, {"queued": True, "jobId": "j1", "state": "waiting"})
    assert queued == {"jobId": "j1", "state": "waiting", "statusUrl": "/jobs/j1"}
    assert response.status_code == 202


def test_job_records_travel_as_javascript_json() -> None:
    """What BullMQ's JSON.stringify/JSON.parse would make of a job's data and result."""
    record = {"a": [{"ctx": {"orgId": "o"}, "widthMm": float("inf"), "n": 45.0, "z": -0.0}], "r": None}
    assert _deserialize(_serialize(record)) == {
        "a": [{"ctx": {"orgId": "o"}, "widthMm": None, "n": 45, "z": 0}],
        "r": None,
    }
    # A crashed job's "result" is the exception: only its message is kept (failedReason).
    assert _deserialize(_serialize({"r": RuntimeError("boom"), "s": False})) == {"r": "boom", "s": False}


def test_is_progress() -> None:
    assert is_progress({"stage": "generating", "percent": 10})
    assert is_progress({"stage": "x", "percent": 1.5, "extra": True})
    for value in (0, None, {"stage": "x"}, {"stage": 1, "percent": 1}, {"stage": "x", "percent": True}, []):
        assert not is_progress(value), value


# --- the standalone worker's start-up checks (app/worker.py, apps/api/src/worker.ts) ---


@pytest.mark.parametrize(
    ("settings", "message"),
    [
        ({}, "the worker needs REDIS_URL"),
        (
            {"redis_url": "redis://localhost:6380", "queue_worker": "off"},
            "QUEUE_WORKER=off disables the worker",
        ),
    ],
)
def test_the_worker_refuses_to_start_without_a_queue_or_when_turned_off(
    settings: dict[str, str], message: str
) -> None:
    with pytest.raises(SystemExit, match=message):
        worker.check_settings(make_settings(**settings))


def test_the_worker_compares_queue_worker_exactly_as_the_ts_worker_does() -> None:
    # worker.ts: process.env.QUEUE_WORKER === "off". Anything else, even "off " or "OFF", runs.
    for value in ("off ", "OFF", "on", None):
        worker.check_settings(make_settings(redis_url="redis://localhost:6380", queue_worker=value))
