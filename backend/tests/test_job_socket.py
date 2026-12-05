"""The job progress socket at /ws (app/jobs/socket.py, CONTRACT.md section 7), on a real server.

The first test is the TS e2e test "job socket: auth is required and inline
mode has no jobs to follow". The others check the protocol rules one by one.
None needs Redis: where a test needs jobs, it replaces `Jobs.status` and
sends job events itself (`Jobs._emit`, which the Redis listener calls).
The tests that follow real queued jobs are in test_jobs_redis.py.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from fastapi import FastAPI
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

import app.jobs.socket as job_socket
from app.errors import HttpError
from app.main import create_app
from tests.helpers import UNREACHABLE_ENGINE_URL, make_settings, who
from tests.server import Socket, open_socket, serve


@pytest.fixture
async def server(tables_url: str) -> AsyncIterator[tuple[str, FastAPI]]:
    """The full app on a real port, dev-header auth, no Redis: (base URL, app)."""
    app = create_app(
        make_settings(
            database_url=tables_url, auth_mode="dev-headers", engine_bridge_url=UNREACHABLE_ENGINE_URL
        )
    )
    async with serve(app) as url:
        yield url, app


async def upgrade_status(url: str, path: str) -> int | str:
    """The HTTP status an upgrade request on `path` gets (or "open" when it is accepted)."""
    try:
        async with connect(url.replace("http", "ws", 1) + path, open_timeout=5):
            return "open"
    except InvalidStatus as exc:
        return exc.response.status_code


async def ready(socket: Socket, headers: dict[str, str]) -> None:
    await socket.send({"type": "auth", "headers": headers})
    await socket.next(lambda m: m["type"] == "ready")


# --- the TS e2e test ---


async def test_auth_is_required_and_inline_mode_has_no_jobs_to_follow(server: tuple[str, FastAPI]) -> None:
    url, _ = server
    async with open_socket(url) as anon:
        await anon.send({"type": "subscribe", "channel": "job:1"})
        assert "authenticate first" in (await anon.next(lambda m: m["type"] == "error"))["message"]
        await anon.send({"type": "auth", "headers": {"x-user-id": "bad id!", "x-org-id": "o"}})
        assert (await anon.closed())[0] == 4401

    # Clients can authenticate on the upgrade request itself. A subscribe sent at
    # once is handled after that auth, because messages are processed in order.
    async with open_socket(url, who("u-ws-h", "org-ws-h")) as via_headers:
        await via_headers.send({"type": "subscribe", "channel": "job:7"})
        await via_headers.next(lambda m: m["type"] == "error")
        assert [m["type"] for m in via_headers.msgs] == ["ready", "error"]
        assert via_headers.msgs[0]["orgId"] == "org-ws-h"
        assert "REDIS_URL" in via_headers.msgs[1]["message"]

    # Other paths are refused with 404 at once, not left open until a timeout.
    started = asyncio.get_running_loop().time()
    assert await upgrade_status(url, "/not-ws") == 404
    assert asyncio.get_running_loop().time() - started < 5

    async with open_socket(url) as s:
        await s.send({"type": "auth", "headers": who("u-ws", "org-ws")})
        assert (await s.next(lambda m: m["type"] == "ready"))["orgId"] == "org-ws"
        await s.send("not json")  # valid JSON (a string), but not a message
        await s.ws.send("{oops")
        message = await s.next(lambda m: m["type"] == "error" and "JSON" in m["message"])
        assert message["message"] == "messages must be JSON text"
        await s.send({"type": "subscribe", "channel": "design:1"})
        assert "job:<id>" in (await s.next(lambda m: m.get("channel") == "design:1"))["message"]
        await s.send({"type": "subscribe", "channel": "job:1"})
        assert "REDIS_URL" in (await s.next(lambda m: m.get("channel") == "job:1"))["message"]


# --- connection ---


async def test_upgrades_on_any_other_path_get_404(server: tuple[str, FastAPI]) -> None:
    url, _ = server
    # The path is compared as sent: a trailing slash or an encoded letter is another path.
    for path in ("/ws/", "/w%73", "/jobs", "/ws/x"):
        assert await upgrade_status(url, path) == 404, path
    assert await upgrade_status(url, "/ws?token=1") == "open"  # the query string is not part of the path
    async with httpx.AsyncClient() as client:  # a plain GET /ws is an ordinary unknown route
        plain = await client.get(url + "/ws")
    assert plain.status_code == 404
    assert plain.json()["message"] == "Cannot GET /ws"


async def test_a_message_over_16_kb_closes_the_socket_with_1009(server: tuple[str, FastAPI]) -> None:
    url, _ = server
    async with open_socket(url, who("u-big", "org-big")) as s:
        await s.next(lambda m: m["type"] == "ready")
        padding = 16 * 1024 - len('{"type":"x","pad":""}')
        await s.ws.send('{"type":"x","pad":"' + "a" * padding + '"}')  # exactly 16 KB: accepted
        assert (await s.next(lambda m: m["type"] == "error"))["message"] == "unknown message type"
        await s.ws.send('{"type":"x","pad":"' + "a" * (padding + 1) + '"}')
        assert (await s.closed())[0] == 1009


async def test_no_auth_within_the_time_limit_closes_with_4401(
    server: tuple[str, FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, _ = server
    monkeypatch.setattr(job_socket, "AUTH_TIMEOUT_S", 0.3)  # 10 s in production
    async with open_socket(url) as s:
        assert await s.closed() == (4401, "authentication timeout")
    async with open_socket(url, who("u-t", "org-t")) as s:  # authenticated in time: stays open
        await s.next(lambda m: m["type"] == "ready")
        await asyncio.sleep(0.6)
        await s.send({"type": "unknown"})
        await s.next(lambda m: m["type"] == "error")


# --- authentication ---


async def test_failed_auth_sends_the_reason_then_closes_with_4401(server: tuple[str, FastAPI]) -> None:
    url, _ = server
    async with open_socket(url, {"x-user-id": "bad id!", "x-org-id": "o"}) as s:
        assert await s.closed() == (4401, "unauthorized")
        assert [m["type"] for m in s.msgs] == ["error"]
        assert s.msgs[0]["message"] != "internal error"


async def test_an_internal_error_during_auth_closes_with_1011_and_is_reported(
    server: tuple[str, FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, _ = server
    reported: list[BaseException] = []

    async def broken(*args: Any) -> Any:
        raise RuntimeError("database down")

    monkeypatch.setattr(job_socket, "authenticate", broken)
    monkeypatch.setattr(job_socket, "report_server_error", reported.append)
    async with open_socket(url) as s:
        await s.send({"type": "auth", "headers": who("u-x", "org-x")})
        assert await s.closed() == (1011, "internal error")
        assert s.msgs == [{"type": "error", "message": "internal error"}]
    assert [str(e) for e in reported] == ["database down"]


async def test_only_the_four_identity_headers_are_read(server: tuple[str, FastAPI]) -> None:
    url, _ = server
    async with open_socket(url) as s:
        # Header names are read exactly as written: "X-User-Id" is not "x-user-id".
        await s.send({"type": "auth", "headers": {"X-User-Id": "u", "X-Org-Id": "o"}})
        assert await s.closed() == (4401, "unauthorized")
    async with open_socket(url) as s:
        # Values that are not strings are ignored; `headers` that is not an object counts as none.
        await s.send({"type": "auth", "headers": {"x-user-id": "u-h", "x-org-id": "org-h", "x-role": 5}})
        assert (await s.next(lambda m: m["type"] == "ready"))["orgId"] == "org-h"
        await s.send({"type": "auth", "headers": {}})
        assert (await s.next(lambda m: m["type"] == "error"))["message"] == "already authenticated"


# --- messages ---


async def test_messages_that_are_not_objects(server: tuple[str, FastAPI]) -> None:
    url, _ = server
    async with open_socket(url) as s:
        await s.ws.send(b'{"type":"auth"}')  # binary frames are not JSON text
        assert (await s.next(lambda m: m["type"] == "error"))["message"] == "messages must be JSON text"
        await s.send(5)  # JSON, but `(5).type` is undefined in JavaScript
        assert "authenticate first" in (await s.next(lambda m: m["type"] == "error", after=1))["message"]
        await ready(s, who("u-m", "org-m"))
        for value in (5, "subscribe", [], True, {}):
            count = len(s.msgs)
            await s.send(value)
            assert (await s.next(lambda m: m["type"] == "error", after=count))[
                "message"
            ] == "unknown message type"


async def test_null_crashes_the_handler_and_closes_with_1011(server: tuple[str, FastAPI]) -> None:
    """`JSON.parse("null").type` throws in the TS code, which closes the socket. Ported as is."""
    url, _ = server
    async with open_socket(url, who("u-n", "org-n")) as s:
        await s.next(lambda m: m["type"] == "ready")
        await s.ws.send("null")
        assert await s.closed() == (1011, "internal error")


async def test_channel_names(server: tuple[str, FastAPI]) -> None:
    url, _ = server
    async with open_socket(url, who("u-c", "org-c")) as s:
        await s.next(lambda m: m["type"] == "ready")
        bad = ["job:", "job:" + "a" * 65, "job:a b", "job:a\n", "Job:1", "job:é", 5]
        for channel in bad:
            count = len(s.msgs)
            await s.send({"type": "subscribe", "channel": channel})
            reply = await s.next(lambda m: m["type"] == "error", after=count)
            # A channel that is not a string is reported as "".
            assert reply == {"type": "error", "channel": channel if isinstance(channel, str) else "",
                             "message": "channel must be job:<id>"}  # fmt: skip
        count = len(s.msgs)
        await s.send({"type": "subscribe", "channel": "job:" + "a" * 64})  # 64 is the longest id
        assert "REDIS_URL" in (await s.next(lambda m: m["type"] == "error", after=count))["message"]


# --- subscriptions and job events (Jobs.status replaced, events sent by hand) ---


class FakeStatus:
    """Stands in for Jobs.status: answers from `states`, for org-a only.

    A list of states gives one per call, the last one repeating.
    """

    def __init__(self) -> None:
        self.states: dict[str, str | list[str]] = {}
        self.calls: list[str] = []
        self.called = asyncio.Event()
        self.gate: asyncio.Event | None = None

    async def __call__(self, job_id: str, org_id: str) -> dict[str, Any]:
        self.calls.append(job_id)
        self.called.set()
        if self.gate is not None:
            await self.gate.wait()
        if org_id != "org-a" or job_id not in self.states:
            raise HttpError(404, "job not found")
        state = self.states[job_id]
        if isinstance(state, list):
            state = state.pop(0) if len(state) > 1 else state[0]
        return {"id": job_id, "name": "export", "state": state}


@pytest.fixture
def fake_status(server: tuple[str, FastAPI], monkeypatch: pytest.MonkeyPatch) -> FakeStatus:
    fake = FakeStatus()
    monkeypatch.setattr(server[1].state.jobs, "status", fake)
    return fake


def emit(app: FastAPI, job_id: str, kind: str, progress: dict[str, Any] | None = None) -> None:
    event: dict[str, Any] = {"jobId": job_id, "kind": kind}
    if progress is not None:
        event["progress"] = progress
    app.state.jobs._emit(event)


async def test_snapshot_then_progress_then_one_final_message(
    server: tuple[str, FastAPI], fake_status: FakeStatus
) -> None:
    url, app = server
    fake_status.states["j1"] = "active"
    async with open_socket(url, who("u-a", "org-a")) as s, open_socket(url, who("u-b", "org-b")) as other:
        await s.next(lambda m: m["type"] == "ready")
        await other.next(lambda m: m["type"] == "ready")
        await s.send({"type": "subscribe", "channel": "job:j1"})
        snapshot = await s.next(lambda m: m["type"] == "snapshot")
        assert snapshot == {
            "type": "snapshot",
            "channel": "job:j1",
            "data": {"id": "j1", "name": "export", "state": "active"},
        }
        # Another org learns nothing about the job, and gets none of its events.
        await other.send({"type": "subscribe", "channel": "job:j1"})
        assert (await other.next(lambda m: m.get("channel") == "job:j1")) == {
            "type": "error", "channel": "job:j1", "message": "job not found"
        }  # fmt: skip

        emit(app, "j1", "progress", {"stage": "rendering", "percent": 40})
        assert (await s.next(lambda m: m["type"] == "progress"))["data"] == {
            "stage": "rendering",
            "percent": 40,
        }
        fake_status.states["j1"] = "completed"
        emit(app, "j1", "completed")
        done = await s.next(lambda m: m["type"] == "completed")
        assert done["data"]["state"] == "completed"
        # The subscription is gone: later events send nothing.
        emit(app, "j1", "progress", {"stage": "late", "percent": 99})
        emit(app, "j1", "failed")
        await s.send({"type": "nope"})
        await s.next(lambda m: m["type"] == "error")
        assert [m["type"] for m in s.msgs] == ["ready", "snapshot", "progress", "completed", "error"]
        assert [m["type"] for m in other.msgs] == ["ready", "error"]


async def test_the_final_type_follows_the_status_not_the_event(
    server: tuple[str, FastAPI], fake_status: FakeStatus
) -> None:
    """A job whose outcome was an HTTP error completes in the queue but reads as "failed"."""
    url, app = server
    fake_status.states["j2"] = "waiting"
    async with open_socket(url, who("u-a", "org-a")) as s:
        await s.next(lambda m: m["type"] == "ready")
        await s.send({"type": "subscribe", "channel": "job:j2"})
        await s.next(lambda m: m["type"] == "snapshot")
        fake_status.states["j2"] = "failed"
        emit(app, "j2", "completed")
        assert (await s.next(lambda m: m["type"] in ("completed", "failed")))["type"] == "failed"


async def test_subscribing_to_a_finished_job_sends_the_snapshot_and_the_final_message(
    server: tuple[str, FastAPI], fake_status: FakeStatus
) -> None:
    url, _ = server
    fake_status.states["j3"] = "completed"
    async with open_socket(url, who("u-a", "org-a")) as s:
        await s.next(lambda m: m["type"] == "ready")
        await s.send({"type": "subscribe", "channel": "job:j3"})
        await s.next(lambda m: m["type"] == "completed")
        assert [m["type"] for m in s.msgs] == ["ready", "snapshot", "completed"]
        assert fake_status.calls == ["j3"]  # the final message reuses the snapshot


async def test_a_job_that_ends_during_the_org_check_still_gets_its_final_message(
    server: tuple[str, FastAPI], fake_status: FakeStatus
) -> None:
    url, app = server
    fake_status.states["j4"] = ["active", "completed"]  # the snapshot, then the fresh read
    fake_status.gate = asyncio.Event()
    async with open_socket(url, who("u-a", "org-a")) as s:
        await s.next(lambda m: m["type"] == "ready")
        await s.send({"type": "subscribe", "channel": "job:j4"})
        await fake_status.called.wait()
        # Not verified yet: progress is dropped, the terminal event is remembered.
        emit(app, "j4", "progress", {"stage": "rendering", "percent": 50})
        emit(app, "j4", "completed")
        fake_status.gate.set()
        await s.next(lambda m: m["type"] == "completed")
        await asyncio.sleep(0.1)  # nothing else follows
        assert [m["type"] for m in s.msgs] == ["ready", "snapshot", "completed"]
        assert s.msgs[1]["data"]["state"] == "active"


async def test_subscription_limits_repeats_and_unsubscribe(
    server: tuple[str, FastAPI], fake_status: FakeStatus
) -> None:
    url, app = server
    for n in range(51):
        fake_status.states[f"j{n}"] = "waiting"
    async with open_socket(url, who("u-a", "org-a")) as s:
        await s.next(lambda m: m["type"] == "ready")
        for n in range(50):
            await s.send({"type": "subscribe", "channel": f"job:j{n}"})
        await s.next(lambda m: m.get("channel") == "job:j49")
        await s.send({"type": "subscribe", "channel": "job:j0"})  # already subscribed: ignored
        await s.send({"type": "subscribe", "channel": "job:j50"})
        assert (await s.next(lambda m: m["type"] == "error")) == {
            "type": "error", "channel": "job:j50", "message": "too many subscriptions"
        }  # fmt: skip
        assert len([m for m in s.msgs if m["type"] == "snapshot"]) == 50
        # Unsubscribing is silent (unknown channels too) and frees a place.
        await s.send({"type": "unsubscribe", "channel": "job:nothing"})
        await s.send({"type": "unsubscribe", "channel": "job:j0"})
        count = len(s.msgs)
        await s.send({"type": "ping"})  # a reply proves the unsubscribes were handled
        await s.next(lambda m: m["type"] == "error", after=count)
        emit(app, "j0", "progress", {"stage": "x", "percent": 1})
        await s.send({"type": "subscribe", "channel": "job:j50"})
        await s.next(lambda m: m["type"] == "snapshot" and m["channel"] == "job:j50")
        assert not [m for m in s.msgs if m["type"] == "progress"]


async def test_a_server_error_reading_the_job_is_internal_error_and_reported(
    server: tuple[str, FastAPI], monkeypatch: pytest.MonkeyPatch
) -> None:
    url, app = server
    reported: list[BaseException] = []

    async def broken(job_id: str, org_id: str) -> dict[str, Any]:
        raise ConnectionError("redis went away")

    monkeypatch.setattr(app.state.jobs, "status", broken)
    monkeypatch.setattr(job_socket, "report_server_error", reported.append)
    async with open_socket(url, who("u-e", "org-e")) as s:
        await s.next(lambda m: m["type"] == "ready")
        await s.send({"type": "subscribe", "channel": "job:1"})
        assert (await s.next(lambda m: m["type"] == "error")) == {
            "type": "error", "channel": "job:1", "message": "internal error"
        }  # fmt: skip
    assert [str(e) for e in reported] == ["redis went away"]
