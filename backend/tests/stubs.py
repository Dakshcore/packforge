"""Small HTTP servers that stand in for outside services in the tests.

- PrepressStub plays services/prepress (the PDF/X-4 converter).
- SentryStub collects what the API sends to Sentry, so reporting is checked
  without a Sentry account (`sentryStub` in apps/api/test/e2e.test.mjs).

Both run http.server in a background thread, so they keep answering while the
test's event loop is busy waiting on the API.
"""

import gzip
import threading
import zlib
from collections.abc import Iterator
from contextlib import contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any


class _QuietHandler(BaseHTTPRequestHandler):
    def _answer(self, status: int, headers: dict[str, str], body: bytes) -> None:
        self.send_response(status)
        for name, value in headers.items():
            self.send_header(name, value)
        self.send_header("content-length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def _body(self) -> bytes:
        return self.rfile.read(int(self.headers.get("content-length") or 0))

    def log_message(self, format: str, *args: Any) -> None:
        pass  # keep the test output quiet


class _Server:
    def __init__(self, handler: type[BaseHTTPRequestHandler]) -> None:
        self.server = ThreadingHTTPServer(("127.0.0.1", 0), handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def port(self) -> int:
        return self.server.server_address[1]

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


# --- services/prepress ---


class PrepressStub(_Server):
    """An HTTP server on 127.0.0.1 playing services/prepress, as the TS test's `http.createServer` does.

    mode "ok": a converted PDF with the PDF/X-4 marker; "unmarked": the same
    without the marker; "down": 503 "ICC profile missing".
    """

    def __init__(self) -> None:
        self.mode = "ok"
        self.received: dict[str, Any] | None = None
        stub = self

        class Handler(_QuietHandler):
            def do_POST(self) -> None:  # noqa: N802 (http.server's name)
                body = self._body()
                stub.received = {
                    "url": self.path,
                    "body": body.decode("latin-1"),
                    "headers": dict(self.headers),
                }
                if stub.mode == "down":
                    self._answer(503, {}, b"ICC profile missing")
                    return
                headers = {
                    "content-type": "application/pdf",
                    "x-output-intent": "FOGRA39",
                    "x-press-standard": "true",
                }
                if stub.mode == "ok":
                    headers["x-pdfx-version"] = "PDF/X-4"
                self._answer(200, headers, b"%PDF-1.6 converted")

        super().__init__(Handler)


@contextmanager
def prepress_stub() -> Iterator[PrepressStub]:
    stub = PrepressStub()
    try:
        yield stub
    finally:
        stub.close()


# --- Sentry ---


def _decode(body: bytes, encoding: str) -> str:
    """The Python SDK compresses what it sends (gzip, or brotli when that package is installed)."""
    if encoding == "gzip":
        body = gzip.decompress(body)
    elif encoding == "deflate":
        body = zlib.decompress(body)
    elif encoding == "br":
        import brotli  # type: ignore[import-not-found]  # only present if the SDK could use it

        body = brotli.decompress(body)
    return body.decode("utf-8", errors="replace")


class SentryStub(_Server):
    """Accepts every envelope the SDK sends and keeps its text in `bodies`."""

    def __init__(self) -> None:
        self.bodies: list[str] = []
        stub = self

        class Handler(_QuietHandler):
            def do_POST(self) -> None:  # noqa: N802 (http.server's name)
                stub.bodies.append(_decode(self._body(), self.headers.get("content-encoding", "")))
                self._answer(200, {"content-type": "application/json"}, b"{}")

        super().__init__(Handler)

    @property
    def dsn(self) -> str:
        """A DSN that points the SDK at this server (project 1, any public key)."""
        return f"http://publickey@127.0.0.1:{self.port}/1"


@contextmanager
def sentry_stub() -> Iterator[SentryStub]:
    stub = SentryStub()
    try:
        yield stub
    finally:
        stub.close()
