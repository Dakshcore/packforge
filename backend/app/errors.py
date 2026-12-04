"""Error responses that match the TypeScript API.

The TypeScript API answers errors in three JSON shapes (CONTRACT.md section 2),
depending on how its code raised them. The frontend only reads `message`, but
parity means each route must use the same shape as before, so routes raise one
of these three classes:

    HttpError(404, "design not found")
        Shape A: {"message": "design not found", "error": "Not Found", "statusCode": 404}
    PlainHttpError(402, "insufficient credits: have 4, need 5 for export")
        Shape B: {"statusCode": 402, "message": "insufficient credits: ..."}
    BodyHttpError(422, {"message": "dieline failed validation", "issues": [...]})
        Shape C: the dict exactly as given.

CONTRACT.md says, route by route, which shape each error uses.

This module also replaces FastAPI's own error responses, which the TS API never
produces: 422 {"detail": [...]} for bad input, {"detail": "Not Found"} for
unknown URLs, 405 for a wrong method, and plain-text 500s.
"""

import inspect
from collections.abc import Callable
from typing import Any

import sentry_sdk
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException as StarletteHTTPException

from app.domain.shared.js import js_stringify


class JsonResponse(JSONResponse):
    """Every JSON response, written exactly as Express writes it (`res.json` = JSON.stringify).

    Starlette's own JSONResponse uses Python's json.dumps, which differs where
    clients can see it:
      - 80.0 becomes "80.0" (JavaScript: "80"), 1e16 becomes "1e+16" ("10000000000000000");
      - NaN and Infinity make the request fail with a 500 (JavaScript writes null);
      - -0.0 becomes "-0.0" (JavaScript: "0");
      - keys that look like array indexes ("10", "2") keep insertion order
        (JavaScript lists them first, in numeric order).
    js_stringify (app/domain/shared/js.py) reproduces JSON.stringify for the
    plain values FastAPI hands over: dict, list, str, int, float, bool, None.

    Dates must already be strings in JavaScript's format: use the Timestamp
    type in response models, `iso_ms()`, or `Model.to_row()` for database rows.
    A route without a response model that returns a raw datetime gets
    FastAPI's isoformat ("2026-12-05T09:30:00.123000"), which is wrong.
    """

    # Starlette only adds "; charset=utf-8" to text/* types.
    media_type = "application/json; charset=utf-8"

    def render(self, content: Any) -> bytes:
        return js_stringify(content).encode("utf-8")


# The `error` text NestJS's built-in exceptions put in shape A. These are the
# only statuses the TS API raises in shape A. Hard-coded rather than taken
# from http.HTTPStatus because Python renamed some phrases (422 became
# "Unprocessable Content" in Python 3.13).
_SHAPE_A_REASONS = {
    400: "Bad Request",
    401: "Unauthorized",
    403: "Forbidden",
    404: "Not Found",
    409: "Conflict",
    422: "Unprocessable Entity",
}


class ApiError(Exception):
    """An error whose HTTP status and JSON body are already decided."""

    def __init__(self, status: int, body: dict[str, Any]) -> None:
        super().__init__(str(body.get("message", "")))
        self.status = status
        self.body = body


class HttpError(ApiError):
    """Shape A: {"message", "error", "statusCode"}."""

    def __init__(self, status: int, message: str) -> None:
        if status not in _SHAPE_A_REASONS:
            # A guard against typos: in the TS API, every other status (402,
            # 501, 502, 503, ...) is raised as shape B. Use PlainHttpError.
            raise ValueError(f"status {status} never uses shape A in the TS API; use PlainHttpError")
        super().__init__(
            status, {"message": message, "error": _SHAPE_A_REASONS[status], "statusCode": status}
        )


class PlainHttpError(ApiError):
    """Shape B: {"statusCode", "message"}."""

    def __init__(self, status: int, message: str) -> None:
        super().__init__(status, {"statusCode": status, "message": message})


class BodyHttpError(ApiError):
    """Shape C: a custom body, sent exactly as given. It must contain a string `message`."""

    def __init__(self, status: int, body: dict[str, Any]) -> None:
        super().__init__(status, dict(body))


INTERNAL_ERROR_BODY = {"statusCode": 500, "message": "Internal server error"}


# --- turning domain failures into HTTP errors (invalid / transition / must in common.ts) ---
#
# The domain code (app/domain) raises DomainError where the TS packages
# `throw new Error(...)`. It does not know whether a failure is the caller's
# bad input or an illegal state change; the route decides, by wrapping the call:
#
#     plan = invalid(lambda: build_plan(body))           # failure -> 422
#     order = transition(lambda: advance(order, "ship"))  # failure -> 409
#     design = must(await session.get(Design, id), "design")  # None -> 404
#
# Like the TS code they catch every exception except one that already has an
# HTTP status (ApiError), not only DomainError: a TypeError inside domain code
# also becomes a 422 there. The message is str(exception) (JavaScript's
# `e.message`), so for Python's own exceptions it reads differently from what
# Node would have said (PORTING_NOTES.md, prompt 6).
#
# They take a function rather than being a `with` block on purpose: as in the
# TS code, only the domain call is covered. A database error in the same route
# must stay a 500, not turn into a 422.


def _domain_call[T](status: int, fn: Callable[[], T]) -> T:
    try:
        result = fn()
    except ApiError:
        raise
    except Exception as exc:
        raise HttpError(status, str(exc)) from exc
    if inspect.isawaitable(result):
        # An async function's errors would only appear when awaited, outside
        # the try above. The TS helpers have the same limit; refuse loudly.
        if inspect.iscoroutine(result):
            result.close()
        raise TypeError("invalid()/transition() take a plain function, not an async one")
    return result


def invalid[T](fn: Callable[[], T]) -> T:
    """Run domain code; any failure is the caller's bad input: 422 (shape A) with the error's message."""
    return _domain_call(422, fn)


def transition[T](fn: Callable[[], T]) -> T:
    """Run domain code; any failure is an illegal state change: 409 (shape A) with the error's message."""
    return _domain_call(409, fn)


def must[T](value: T | None, what: str) -> T:
    """`value`, or 404 "<what> not found" (shape A) when it is None (a row that does not exist)."""
    if value is None:
        raise HttpError(404, what + " not found")
    return value


def report_server_error(exc: BaseException) -> None:
    """Send a server-side failure to Sentry.

    Only 5xx errors are reported, never 4xx (the TS API's stated rule). This
    does nothing until Sentry is set up with SENTRY_DSN (prompt 10).
    """
    sentry_sdk.capture_exception(exc)


def original_url(request: Request) -> str:
    """The URL as the client sent it (path and query string, still percent-encoded)."""
    saved = getattr(request.state, "original_url", None)
    if saved is not None:
        return saved
    path = request.scope.get("raw_path") or request.url.path.encode()
    query = request.scope.get("query_string") or b""
    return path.decode("latin-1") + ("?" + query.decode("latin-1") if query else "")


async def _api_error(request: Request, exc: Exception) -> JsonResponse:
    assert isinstance(exc, ApiError)
    if exc.status >= 500:
        report_server_error(exc)
    return JsonResponse(exc.body, status_code=exc.status)


async def _validation_error(request: Request, exc: Exception) -> JsonResponse:
    """Bad input: 400 {"message": "validation failed", "issues": [{"path", "message"}]}.

    This is what the TS validation pipe (`Z` in common.ts) answers. FastAPI's
    error locations start with where the value came from ("body", "query",
    "path"); the TS paths don't, so that first part is dropped. The rest is
    joined with dots, list positions included: "panels.0.texts.1.role".
    The per-issue messages are Pydantic's wording, not zod's; the frontend only
    shows the top-level message.
    """
    assert isinstance(exc, RequestValidationError)
    errors = exc.errors()
    for err in errors:
        if err.get("type") == "json_invalid":
            # Normally caught earlier by ExpressCompatMiddleware; kept as a
            # safety net so a JSON syntax error is never reported as bad fields.
            detail = (err.get("ctx") or {}).get("error", "invalid JSON")
            return JsonResponse(HttpError(400, str(detail)).body, status_code=400)
    issues = [
        {"path": ".".join(str(part) for part in err["loc"][1:]), "message": err["msg"]} for err in errors
    ]
    return JsonResponse({"message": "validation failed", "issues": issues}, status_code=400)


async def _starlette_http_error(request: Request, exc: Exception) -> JsonResponse:
    """Errors raised by FastAPI's router itself.

    No route matches → 404 "Cannot GET /the/path", in shape A (that is NestJS's
    answer). A path that exists but not for this method (FastAPI's 405) gets
    the same 404, because Express does not distinguish the two.
    """
    assert isinstance(exc, StarletteHTTPException)
    if exc.status_code in (404, 405):
        body = HttpError(404, f"Cannot {request.method} {original_url(request)}").body
        return JsonResponse(body, status_code=404)
    # Our code never raises Starlette/FastAPI HTTPException (it raises the
    # classes above), so this only covers framework internals.
    if exc.status_code in _SHAPE_A_REASONS:
        return JsonResponse(HttpError(exc.status_code, str(exc.detail)).body, status_code=exc.status_code)
    if exc.status_code >= 500:
        report_server_error(exc)
    return JsonResponse(PlainHttpError(exc.status_code, str(exc.detail)).body, status_code=exc.status_code)


async def _unexpected_error(request: Request, exc: Exception) -> JsonResponse:
    """Any other exception: 500 with a generic body, never the error text.

    Starlette still re-raises the exception after this response is sent, so
    the server logs the traceback (the TS API logs it too).
    """
    report_server_error(exc)
    return JsonResponse(INTERNAL_ERROR_BODY, status_code=500)


def install_error_handlers(app: FastAPI) -> None:
    app.add_exception_handler(ApiError, _api_error)
    app.add_exception_handler(RequestValidationError, _validation_error)
    app.add_exception_handler(StarletteHTTPException, _starlette_http_error)
    app.add_exception_handler(Exception, _unexpected_error)
