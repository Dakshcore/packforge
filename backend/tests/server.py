"""Run the app on a real port, the way the TS e2e test calls `app.listen(0)`.

The in-process httpx client (tests/helpers.py client_for) cannot open
WebSockets and does not run the app's lifespan, which is where the job queue
connects to Redis. These tests need both, so they run uvicorn inside the
test's event loop, with the same socket options as `python -m app`.
"""

import asyncio
import contextlib
import json
from collections.abc import AsyncIterator, Callable
from contextlib import asynccontextmanager
from typing import Any

import uvicorn
from fastapi import FastAPI
from websockets.asyncio.client import ClientConnection, connect
from websockets.exceptions import ConnectionClosed

from app.__main__ import SOCKET_OPTIONS


@asynccontextmanager
async def serve(app: FastAPI) -> AsyncIterator[str]:
    """Start the app (lifespan included) on a free port; yields "http://127.0.0.1:<port>"."""
    config = uvicorn.Config(
        app, host="127.0.0.1", port=0, log_level="warning", lifespan="on", **SOCKET_OPTIONS
    )
    server = uvicorn.Server(config)
    # uvicorn would otherwise take over Ctrl-C for the whole test run.
    server.capture_signals = contextlib.nullcontext  # type: ignore[method-assign]
    task = asyncio.create_task(server.serve())
    while not server.started:
        if task.done():
            # A failed lifespan makes uvicorn call sys.exit; its log has the reason.
            raise RuntimeError(f"the server did not start: {task.exception()!r}")
        await asyncio.sleep(0.01)
    port = server.servers[0].sockets[0].getsockname()[1]
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.should_exit = True
        await task


class Socket:
    """A /ws client that keeps every message and can wait for one (`openSocket` in the TS e2e test)."""

    def __init__(self, ws: ClientConnection) -> None:
        self.ws = ws
        self.msgs: list[Any] = []
        self._changed = asyncio.Event()
        self._reader = asyncio.create_task(self._read())

    async def _read(self) -> None:
        try:
            async for raw in self.ws:
                self.msgs.append(json.loads(raw))
                self._changed.set()
        except ConnectionClosed:
            pass
        finally:
            self._changed.set()

    async def next(self, pred: Callable[[Any], bool], after: int = 0) -> Any:
        """The first message from position `after` on that matches `pred`, waiting up to 20 s for it."""
        async with asyncio.timeout(20):
            while True:
                for message in self.msgs[after:]:
                    if pred(message):
                        return message
                if self._reader.done():
                    raise AssertionError(f"socket closed ({self.ws.close_code}); messages: {self.msgs}")
                self._changed.clear()
                await self._changed.wait()

    async def send(self, message: Any) -> None:
        await self.ws.send(json.dumps(message))

    async def closed(self) -> tuple[int | None, str | None]:
        """Wait (up to 20 s) for the server to close the socket: (code, reason)."""
        async with asyncio.timeout(20):
            await self._reader
        return self.ws.close_code, self.ws.close_reason

    async def close(self) -> None:
        await self.ws.close()
        await self._reader


@asynccontextmanager
async def open_socket(url: str, headers: dict[str, str] | None = None) -> AsyncIterator[Socket]:
    """Connect to <url>/ws, optionally authenticating on the upgrade request itself."""
    async with connect(url.replace("http", "ws", 1) + "/ws", additional_headers=headers, max_size=None) as ws:
        socket = Socket(ws)
        try:
            yield socket
        finally:
            await socket.close()
