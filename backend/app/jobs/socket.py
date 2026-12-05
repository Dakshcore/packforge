"""Job progress over WebSocket at /ws (apps/api/src/jobs.socket.ts, CONTRACT.md section 7).

Clients connect to /ws, authenticate with the same identity the HTTP API
accepts, and subscribe to job:<id> channels.

Protocol (JSON text frames):
    client -> {"type":"auth","headers":{"authorization":"Bearer ..."}}   (or x-user-id / x-org-id / x-role
              in dev-headers mode; not needed when the upgrade request already carries them)
    server -> {"type":"ready","orgId":"..."}
    client -> {"type":"subscribe","channel":"job:<id>"} | {"type":"unsubscribe","channel":"job:<id>"}
    server -> {"type":"snapshot","channel","data":<GET /jobs/:id body>}   current state, sent first
              {"type":"progress","channel","data":{"stage","percent"}}
              {"type":"completed"|"failed","channel","data":<GET /jobs/:id body>}   then unsubscribed
              {"type":"error","channel"?,"message"}
A job belongs to the org that queued it; other orgs get "job not found".

What lives elsewhere: the 16 KB frame limit and the 30 s pings are uvicorn
settings (app/__main__.py), and the 404 for upgrades on other paths is in
app/middleware.py.

How the Node version's pieces map here. Node's `ws` calls back for every
message; here one task reads the messages and handles them one at a time,
which gives the same order (the TS code chains promises for that). Sends go
through a per-client queue drained by one writer task, so messages leave in
the order they were produced, whether they come from the reader, a job event,
or the auth timer.
"""

import asyncio
import contextlib
import re
from dataclasses import dataclass, field
from typing import Any

from fastapi import APIRouter, WebSocket
from starlette.websockets import WebSocketDisconnect

from app.auth import RequestCtx, authenticate
from app.auth.identity import node_headers
from app.domain.shared.js import JsonSyntaxError, js_json_parse, js_stringify
from app.errors import ApiError, report_server_error
from app.jobs.queue import JobEvent, Jobs

SOCKET_PATH = "/ws"
AUTH_TIMEOUT_S = 10
PING_INTERVAL_S = 30
MAX_SUBSCRIPTIONS = 50
MAX_FRAME_BYTES = 16 * 1024
AUTH_HEADERS = ("authorization", "x-user-id", "x-org-id", "x-role")
# fullmatch, not ^...$: Python's $ also matches before a final newline, JavaScript's does not.
CHANNEL_RE = re.compile(r"job:([A-Za-z0-9_-]{1,64})")


@dataclass
class _Sub:
    """One subscription. `verified`: the job's org was checked. Until then nothing is
    forwarded; a terminal event that arrives meanwhile is remembered and resolved after the check."""

    verified: bool = False
    terminal: bool = False
    missed_terminal: bool = False


@dataclass(eq=False)  # compared and hashed by identity: clients live in a set
class _Client:
    ws: WebSocket
    ctx: RequestCtx | None = None
    subs: dict[str, _Sub] = field(default_factory=dict)
    # ("text", json) or ("close", code, reason); drained by the writer task.
    outbox: asyncio.Queue[tuple[Any, ...]] = field(default_factory=asyncio.Queue)
    # True once a close was queued or the client went away: like `ws.readyState
    # !== OPEN` in Node, later sends are dropped.
    closing: bool = False


def pick_auth(headers: Any) -> dict[str, str]:
    """`pickAuth`: only the four identity headers, and only string values."""
    if not isinstance(headers, dict):
        return {}
    return {name: headers[name] for name in AUTH_HEADERS if isinstance(headers.get(name), str)}


def has_auth(headers: dict[str, str]) -> bool:
    return bool(headers.get("authorization") or headers.get("x-user-id"))


def error_message(exc: BaseException) -> str:
    """Only HTTP errors below 500 are meant for clients; anything else (database, Redis)
    is reported to Sentry and answered with a generic message, as the HTTP handlers do."""
    if isinstance(exc, ApiError) and exc.status < 500:
        return str(exc)
    report_server_error(exc)
    return "internal error"


def _is_terminal(status: dict[str, Any]) -> bool:
    return status.get("state") in ("completed", "failed")


class JobSocket:
    """The /ws endpoint's shared state: the connected clients and the job event feed."""

    def __init__(self, jobs: Jobs) -> None:
        self.jobs = jobs
        self.clients: set[_Client] = set()
        self._tasks: set[asyncio.Task[None]] = set()
        self._off_events = jobs.on_event(self.dispatch)

    def close(self) -> None:
        self._off_events()
        for task in self._tasks:
            task.cancel()

    # --- one connection ---

    async def serve(self, ws: WebSocket) -> None:
        await ws.accept()
        client = _Client(ws)
        self.clients.add(client)
        writer = asyncio.create_task(self._write(client))
        timer = asyncio.create_task(self._auth_timeout(client))
        try:
            headers = pick_auth(node_headers(ws.scope["headers"]))
            if has_auth(headers):
                await self._auth(client, headers)
            while True:
                message = await ws.receive()
                if message["type"] == "websocket.disconnect":
                    break
                if client.closing:  # Node drops whatever the handlers would send now
                    continue
                try:
                    # A binary frame has no "text": handled as "" (not JSON).
                    await self._handle(client, message.get("text"))
                except Exception:
                    self._close(client, 1011, "internal error")
        except WebSocketDisconnect:
            pass
        finally:
            self.clients.discard(client)
            timer.cancel()
            if client.closing:
                # Let the writer send what is queued, then the close frame.
                with contextlib.suppress(Exception):
                    await asyncio.wait_for(writer, 5)
            else:
                client.closing = True
                writer.cancel()

    async def _write(self, client: _Client) -> None:
        while True:
            item = await client.outbox.get()
            try:
                if item[0] == "text":
                    await client.ws.send_text(item[1])
                else:
                    await client.ws.close(item[1], item[2])
                    return
            except Exception:  # the client went away
                client.closing = True
                return

    async def _auth_timeout(self, client: _Client) -> None:
        await asyncio.sleep(AUTH_TIMEOUT_S)
        if client.ctx is None:
            self._close(client, 4401, "authentication timeout")

    def _send(self, client: _Client, message: dict[str, Any]) -> None:
        if not client.closing:
            client.outbox.put_nowait(("text", js_stringify(message)))

    def _close(self, client: _Client, code: int, reason: str) -> None:
        if not client.closing:
            client.closing = True
            client.outbox.put_nowait(("close", code, reason))

    async def _auth(self, client: _Client, headers: dict[str, str]) -> None:
        state = client.ws.app.state
        try:
            client.ctx = await authenticate(state.sessionmaker, headers, state.settings, state.token_verifier)
            self._send(client, {"type": "ready", "orgId": client.ctx.org_id})
        except Exception as exc:
            unauthorized = isinstance(exc, ApiError) and exc.status < 500
            self._send(client, {"type": "error", "message": error_message(exc)})
            self._close(
                client, 4401 if unauthorized else 1011, "unauthorized" if unauthorized else "internal error"
            )

    async def _handle(self, client: _Client, text: str | None) -> None:
        try:
            message = js_json_parse(text or "")
        except JsonSyntaxError:
            return self._send(client, {"type": "error", "message": "messages must be JSON text"})
        if message is None:
            # `msg.type` on null throws a TypeError in the TS code; the
            # promise chain's catch then closes with 1011 (done by serve()).
            raise TypeError("Cannot read properties of null (reading 'type')")
        # Numbers, strings, booleans and arrays have no such fields in JavaScript
        # either (`(5).type` is undefined): treat them as an empty object.
        fields: dict[str, Any] = message if isinstance(message, dict) else {}
        kind = fields.get("type")
        if kind == "auth":
            if client.ctx is not None:
                return self._send(client, {"type": "error", "message": "already authenticated"})
            return await self._auth(client, pick_auth(fields.get("headers")))
        if client.ctx is None:
            return self._send(
                client, {"type": "error", "message": 'authenticate first: {"type":"auth","headers":{...}}'}
            )
        channel = fields["channel"] if isinstance(fields.get("channel"), str) else ""
        if kind == "unsubscribe":
            client.subs.pop(channel, None)
            return None
        if kind != "subscribe":
            return self._send(client, {"type": "error", "message": "unknown message type"})
        match = CHANNEL_RE.fullmatch(channel)
        if match is None:
            return self._send(
                client, {"type": "error", "channel": channel, "message": "channel must be job:<id>"}
            )
        if channel in client.subs:
            return None
        if len(client.subs) >= MAX_SUBSCRIPTIONS:
            return self._send(
                client, {"type": "error", "channel": channel, "message": "too many subscriptions"}
            )
        # Register before reading the state so a terminal event that lands meanwhile is not lost.
        sub = _Sub()
        client.subs[channel] = sub
        try:
            snapshot = await self.jobs.status(match.group(1), client.ctx.org_id)
        except Exception as exc:
            client.subs.pop(channel, None)
            return self._send(client, {"type": "error", "channel": channel, "message": error_message(exc)})
        sub.verified = True
        self._send(client, {"type": "snapshot", "channel": channel, "data": snapshot})
        if _is_terminal(snapshot):
            return await self._finish(client, channel, sub, snapshot)
        if sub.missed_terminal:
            await self._finish(client, channel, sub, None)
        return None

    async def _finish(self, client: _Client, channel: str, sub: _Sub, status: dict[str, Any] | None) -> None:
        """Send the terminal message once, from the given status or a fresh read."""
        if self._claim_final(client, channel, sub):
            await self._send_final(client, channel, status)

    def _claim_final(self, client: _Client, channel: str, sub: _Sub) -> bool:
        """Mark the subscription finished. False when its final message was already claimed."""
        if sub.terminal or client.ctx is None:
            return False
        sub.terminal = True
        client.subs.pop(channel, None)
        return True

    async def _send_final(self, client: _Client, channel: str, status: dict[str, Any] | None) -> None:
        assert client.ctx is not None
        try:
            data = status if status is not None else await self.jobs.status(channel[4:], client.ctx.org_id)
            kind = "completed" if data.get("state") == "completed" else "failed"
            self._send(client, {"type": kind, "channel": channel, "data": data})
        except Exception as exc:
            self._send(client, {"type": "error", "channel": channel, "message": error_message(exc)})

    # --- job events, from any worker ---

    def dispatch(self, event: JobEvent) -> None:
        channel = "job:" + event["jobId"]
        for client in list(self.clients):
            sub = client.subs.get(channel)
            if sub is None or sub.terminal or client.ctx is None:
                continue
            if not sub.verified:
                if event["kind"] != "progress":
                    sub.missed_terminal = True
                continue
            if event["kind"] == "progress":
                self._send(client, {"type": "progress", "channel": channel, "data": event.get("progress")})
            elif self._claim_final(client, channel, sub):
                # The final message needs a fresh status read: run it alongside.
                # The subscription is already marked finished, so a second
                # terminal event cannot send another final message.
                task = asyncio.create_task(self._send_final(client, channel, None))
                self._tasks.add(task)
                task.add_done_callback(self._tasks.discard)


router = APIRouter()


@router.websocket(SOCKET_PATH)
async def job_socket(websocket: WebSocket) -> None:
    await websocket.app.state.job_socket.serve(websocket)
