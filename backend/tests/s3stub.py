"""A tiny S3 stand-in for the tests: PUT stores an object, GET returns it.

The TS e2e test runs Adobe's S3Mock in Docker; this keeps the tests free of
Docker. It speaks only the two requests the API makes (path-style PutObject,
and GetObject through a presigned link) and checks no signatures. It records
each request so tests can see what boto3 sent.
"""

import threading
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any
from urllib.parse import parse_qs, unquote, urlsplit


@dataclass
class StoredObject:
    body: bytes
    content_type: str | None


@dataclass
class S3Stub:
    url: str
    objects: dict[str, StoredObject] = field(default_factory=dict)  # "bucket/key" -> object
    requests: list[tuple[str, str, dict[str, str]]] = field(default_factory=list)  # method, path, headers


def _read_body(handler: BaseHTTPRequestHandler) -> bytes:
    if handler.headers.get("transfer-encoding", "").lower() == "chunked":
        chunks = []
        while True:
            size = int(handler.rfile.readline().split(b";")[0], 16)
            if size == 0:
                while handler.rfile.readline() not in (b"\r\n", b""):  # trailers
                    pass
                break
            chunks.append(handler.rfile.read(size))
            handler.rfile.readline()
        body = b"".join(chunks)
    else:
        body = handler.rfile.read(int(handler.headers.get("content-length") or 0))
    if "aws-chunked" in handler.headers.get("content-encoding", ""):
        # botocore's streaming upload format: "<hex size>[;chunk-signature=...]\r\n<data>\r\n" ... "0\r\n"
        out, rest = [], body
        while rest:
            line, rest = rest.split(b"\r\n", 1)
            size = int(line.split(b";")[0], 16)
            if size == 0:
                break
            out.append(rest[:size])
            rest = rest[size + 2 :]
        body = b"".join(out)
    return body


@contextmanager
def s3_stub() -> Iterator[S3Stub]:
    stub: S3Stub

    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"  # boto3 sends "Expect: 100-continue" on PUT

        def log_message(self, format: str, *args: object) -> None:
            return None

        def _key(self) -> str:
            return unquote(urlsplit(self.path).path.lstrip("/"))

        def do_PUT(self) -> None:  # noqa: N802 (http.server's naming)
            stub.requests.append(("PUT", self.path, dict(self.headers.items())))
            stub.objects[self._key()] = StoredObject(_read_body(self), self.headers.get("content-type"))
            self.send_response(200)
            self.send_header("ETag", '"stub"')
            self.send_header("Content-Length", "0")
            self.end_headers()

        def do_GET(self) -> None:  # noqa: N802
            stub.requests.append(("GET", self.path, dict(self.headers.items())))
            found = stub.objects.get(self._key())
            if found is None:
                self.send_response(404)
                self.send_header("Content-Length", "0")
                self.end_headers()
                return
            query = parse_qs(urlsplit(self.path).query)
            self.send_response(200)
            self.send_header("Content-Type", found.content_type or "application/octet-stream")
            for disposition in query.get("response-content-disposition", []):
                self.send_header("Content-Disposition", disposition)
            self.send_header("Content-Length", str(len(found.body)))
            self.end_headers()
            self.wfile.write(found.body)

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    stub = S3Stub(url=f"http://127.0.0.1:{server.server_address[1]}")
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield stub
    finally:
        server.shutdown()
        server.server_close()


def s3_settings(stub: S3Stub) -> dict[str, Any]:
    """The S3_* settings that point the API at `stub`, as the TS queue test sets them."""
    return {
        "s3_bucket": "packforge-exports",
        "s3_endpoint": stub.url,
        "s3_force_path_style": "true",
        "s3_region": "us-east-1",
        "s3_access_key_id": "test",
        "s3_secret_access_key": "test",
    }
