"""Request handling copied from Express, the web server under the TS API.

This middleware runs before routing, on every HTTP request, the way Express's
app-wide middleware does. It does three things:

1. Remembers the URL exactly as the client sent it, for the
   "Cannot GET /the/path" message on unknown routes.
2. Accepts one trailing slash, so /health/ is served as /health. Express does
   this; FastAPI would answer with a redirect instead.
3. Reads the request body the way Express's JSON body parser does:
   - Only `Content-Type: application/json` bodies are read. Any other body is
     ignored and the route sees `{}`. An empty JSON body is also `{}`.
     (The TS validation pipe treats a missing body as `{}`, so a route whose
     fields are all optional accepts an empty POST.)
   - Bad JSON → 400 in shape A, before routing and before authentication.
   - The body must start with `{` or `[` (Express's "strict" mode).
     NaN and Infinity are refused, as JavaScript's JSON.parse refuses them.
   - Integers are read as JavaScript reads them: as doubles. Past 15 digits
     they are rounded (9007199254740993 becomes 9007199254740992), and one
     too big for a double is Infinity. Python would keep them exact, and
     refuse (with a 500) one of more than 4,300 digits.
   - Over the size limit → 413 `{"statusCode": 413, "message": "request entity too large"}`.
   - A charset other than utf-* → 415 `unsupported charset "LATIN1"`.
   The exact bytes received are kept in `request.state.raw_body` (None when
   the body was not JSON), because payment webhooks check signatures over the
   raw bytes. After that, the route receives the parsed value re-encoded as
   plain UTF-8 JSON, so FastAPI's normal body handling sees the same value
   Express would have produced.

Known differences from Express are listed in PORTING_NOTES.md (prompt 1).
"""

import codecs
import json
from typing import Any
from urllib.parse import quote

from starlette.datastructures import Headers
from starlette.types import ASGIApp, Message, Receive, Scope, Send

from app.domain.shared.js import js_json_integer
from app.errors import ApiError, HttpError, JsonResponse, PlainHttpError
from app.jobs.socket import SOCKET_PATH

# JSON's whitespace characters, the ones Express skips before checking the first character.
_JSON_WHITESPACE = " \t\n\r"


class JsonBodyError(ValueError):
    """The request body is not acceptable JSON."""


def parse_json_body(text: str) -> Any:
    """Parse a request body like Express's JSON parser in strict mode."""
    if text == "":
        return {}
    stripped = text.lstrip(_JSON_WHITESPACE)
    if not stripped:
        raise JsonBodyError("Unexpected end of JSON input")
    if stripped[0] not in "{[":
        raise JsonBodyError(f"Unexpected token '{stripped[0]}', the body must be a JSON object or array")
    try:
        return json.loads(text, parse_constant=_reject_constant, parse_int=js_json_integer)
    except json.JSONDecodeError as exc:
        raise JsonBodyError(
            f"{exc.msg} in JSON at position {exc.pos} (line {exc.lineno} column {exc.colno})"
        ) from None
    except RecursionError:
        # Python's parser has a nesting limit that JavaScript's does not.
        raise JsonBodyError("JSON is nested too deeply") from None


def _reject_constant(name: str) -> Any:
    raise JsonBodyError(f"Unexpected token '{name[0]}', {name} is not valid JSON")


class ExpressCompatMiddleware:
    def __init__(self, app: ASGIApp, json_limit_bytes: int) -> None:
        self.app = app
        self.json_limit_bytes = json_limit_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "websocket" and _websocket_path(scope) != SOCKET_PATH:
            await _refuse_upgrade(scope, send)
            return
        if scope["type"] != "http":  # the job socket (/ws) and lifespan events pass straight through
            await self.app(scope, receive, send)
            return

        state = scope.setdefault("state", {})
        state["original_url"] = _url_as_sent(scope)
        _strip_one_trailing_slash(scope)

        headers = Headers(scope=scope)
        content_type = headers.get("content-type", "")
        if _media_type(content_type) != "application/json":
            state["raw_body"] = None
            await self._forward(scope, receive, send, b"{}")
            return

        try:
            raw = await self._read_json_body(receive, headers, content_type)
            if raw is None:  # the client hung up while sending
                return
            value = parse_json_body(_decode(raw, content_type))
        except JsonBodyError as exc:
            await _respond(scope, receive, send, HttpError(400, str(exc)))
            return
        except ApiError as exc:
            await _respond(scope, receive, send, exc)
            return

        state["raw_body"] = raw
        # ensure_ascii keeps odd input (such as lone surrogate escapes) encodable.
        await self._forward(scope, receive, send, json.dumps(value).encode("ascii"))

    async def _read_json_body(self, receive: Receive, headers: Headers, content_type: str) -> bytes | None:
        # The checks run in the same order as Express's body parser.
        charset = _charset(content_type) or "utf-8"
        if not charset.startswith("utf-") or not _codec_exists(charset):
            raise PlainHttpError(415, f'unsupported charset "{charset.upper()}"')
        encoding = headers.get("content-encoding", "identity").lower()
        if encoding != "identity":
            # Express also inflates gzip/deflate/br bodies; this port does not (see PORTING_NOTES.md).
            raise PlainHttpError(415, f'unsupported content encoding "{encoding}"')
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > self.json_limit_bytes:
            raise PlainHttpError(413, "request entity too large")

        chunks: list[bytes] = []
        size = 0
        while True:
            message = await receive()
            if message["type"] == "http.disconnect":
                return None
            chunk = message.get("body", b"")
            size += len(chunk)
            if size > self.json_limit_bytes:
                raise PlainHttpError(413, "request entity too large")
            chunks.append(chunk)
            if not message.get("more_body", False):
                return b"".join(chunks)

    async def _forward(self, scope: Scope, receive: Receive, send: Send, body: bytes) -> None:
        """Pass the request on with `body` as its JSON body."""
        replaced = {b"content-type", b"content-length", b"transfer-encoding"}
        scope["headers"] = [(k, v) for k, v in scope["headers"] if k not in replaced] + [
            (b"content-type", b"application/json"),
            (b"content-length", str(len(body)).encode()),
        ]
        delivered = False

        async def replay() -> Message:
            nonlocal delivered
            if not delivered:
                delivered = True
                return {"type": "http.request", "body": body, "more_body": False}
            return await receive()  # later calls wait for the client to disconnect

        await self.app(scope, replay, send)


async def _respond(scope: Scope, receive: Receive, send: Send, error: ApiError) -> None:
    await JsonResponse(error.body, status_code=error.status)(scope, receive, send)


def _url_as_sent(scope: Scope) -> str:
    raw_path = scope.get("raw_path")
    path = raw_path.decode("latin-1") if raw_path else quote(scope["path"])
    query = scope.get("query_string", b"").decode("latin-1")
    return path + ("?" + query if query else "")


def _strip_one_trailing_slash(scope: Scope) -> None:
    path: str = scope["path"]
    if len(path) > 1 and path.endswith("/"):
        scope["path"] = path[:-1]
        raw_path = scope.get("raw_path")
        if raw_path and raw_path.endswith(b"/"):
            scope["raw_path"] = raw_path[:-1]


def _media_type(content_type: str) -> str:
    return content_type.split(";", 1)[0].strip().lower()


def _charset(content_type: str) -> str | None:
    for param in content_type.split(";")[1:]:
        key, _, value = param.partition("=")
        if key.strip().lower() == "charset":
            return value.strip().strip('"').lower()
    return None


def _codec_exists(charset: str) -> bool:
    try:
        codecs.lookup(charset)
    except LookupError:
        return False
    return True


def _decode(raw: bytes, content_type: str) -> str:
    charset = _charset(content_type) or "utf-8"
    # Express drops a leading byte-order mark; Python's "utf-8-sig" does the same.
    codec = "utf-8-sig" if codecs.lookup(charset).name == "utf-8" else charset
    # Invalid bytes become U+FFFD instead of failing, as in Express.
    return raw.decode(codec, errors="replace")


# --- WebSocket upgrades ---


def _websocket_path(scope: Scope) -> str:
    """The path as sent, still percent-encoded.

    Node compares `new URL(req.url).pathname`, so /w%73 is not /ws there either.
    """
    raw = scope.get("raw_path")
    return raw.decode("latin-1") if raw else scope["path"]


async def _refuse_upgrade(scope: Scope, send: Send) -> None:
    """Answer an upgrade on any path but /ws with a plain 404, as the TS server does.

    Starlette would refuse it with 403 instead. The 404 needs the ASGI
    "websocket.http.response" extension, which uvicorn has; a server without
    it can only refuse the upgrade (it then answers 403).
    """
    if "websocket.http.response" in scope.get("extensions", {}):
        headers = [(b"connection", b"close"), (b"content-length", b"0")]
        await send({"type": "websocket.http.response.start", "status": 404, "headers": headers})
        await send({"type": "websocket.http.response.body", "body": b""})
    else:
        await send({"type": "websocket.close", "code": 1000, "reason": ""})
