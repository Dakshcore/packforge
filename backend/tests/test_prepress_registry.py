"""The prepress client (app/services/prepress.py), the registry lookup (app/services/registry.py)
and the inline job runner of app/routers/production.py, without a database.

The prepress tests answer with httpx.MockTransport, so every error path of
prepress.ts can be reached; tests/test_api_production.py talks to a real HTTP
stub instead.
"""

import asyncio
import re
from typing import Any

import httpx
import pytest

from app.errors import BodyHttpError, HttpError, PlainHttpError
from app.routers.production import run_inline
from app.services.prepress import (
    PdfX4Result,
    _js_slice,
    convert_to_pdf_x4,
    encode_uri_component,
    prepress_url,
)
from app.services.registry import NoRegistryLookup, StubRegistryLookup, registry_lookup
from tests.helpers import make_settings

PDF = b"%PDF-1.7 proof"
ISO_MS = re.compile(r"^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z$")


def answer(status: int = 200, body: bytes = b"%PDF-1.6 x", **headers: str) -> httpx.MockTransport:
    def handle(request: httpx.Request) -> httpx.Response:
        return httpx.Response(status, content=body, headers=headers)

    return httpx.MockTransport(handle)


X4 = {"x-pdfx-version": "PDF/X-4", "x-output-intent": "FOGRA39", "x-press-standard": "true"}


async def convert(transport: httpx.AsyncBaseTransport, **settings: Any) -> PdfX4Result:
    values: dict[str, Any] = {"prepress_url": "http://prepress.test"}
    values.update(settings)
    return await convert_to_pdf_x4(make_settings(**values), PDF, "packforge-d-h", transport=transport)


# --- PREPRESS_URL ---


@pytest.mark.parametrize(
    ("given", "expected"),
    [
        (None, None),
        ("", None),
        ("   ", None),
        ("http://p:8000", "http://p:8000"),
        (" http://p:8000/ ", "http://p:8000"),
        ("http://p:8000//", "http://p:8000/"),  # replace(/\/$/, ""): one slash only
        ("/", ""),  # empty, so "not configured" too
    ],
)
def test_prepress_url(given: str | None, expected: str | None) -> None:
    assert prepress_url(make_settings(prepress_url=given)) == expected


async def test_not_configured_is_501() -> None:
    for url in (None, "", "/"):
        with pytest.raises(PlainHttpError) as caught:
            await convert(answer(), prepress_url=url)
        assert caught.value.status == 501
        assert caught.value.body == {
            "statusCode": 501,
            "message": "PDF/X-4 export needs the prepress service: set PREPRESS_URL."
            " No metadata-only PDF/X is ever produced.",
        }


def test_encode_uri_component_matches_javascript() -> None:
    # encodeURIComponent("a b/c?d&e=f#g+h~i'j(k)l*m!n_o.p-q\u00e9\u20ac")
    text = "a b/c?d&e=f#g+h~i'j(k)l*m!n_o.p-q\u00e9\u20ac"
    expected = "a%20b%2Fc%3Fd%26e%3Df%23g%2Bh~i'j(k)l*m!n_o.p-q%C3%A9%E2%82%AC"
    assert encode_uri_component(text) == expected


def test_js_slice_counts_utf16_units() -> None:
    assert _js_slice("abc", 2) == "ab"
    assert _js_slice("abc", 5) == "abc"
    # An emoji is two UTF-16 units; cutting after the first leaves a lone surrogate, as in JS.
    assert _js_slice("a\U0001f600b", 2) == "a\ud83d"


# --- the request ---


async def test_request_shape() -> None:
    seen: dict[str, Any] = {}

    def handle(request: httpx.Request) -> httpx.Response:
        seen["method"], seen["url"] = request.method, str(request.url)
        seen["type"] = request.headers["content-type"]
        seen["body"] = request.read()
        return httpx.Response(200, content=b"%PDF-1.6 converted", headers=X4)

    result = await convert(httpx.MockTransport(handle), prepress_profile="my profile/1")
    assert result == PdfX4Result(pdf=b"%PDF-1.6 converted", output_intent="FOGRA39", press_standard=True)
    assert seen["method"] == "POST"
    assert seen["url"] == "http://prepress.test/pdfx?profile=my%20profile%2F1&title=packforge-d-h"
    assert seen["type"].startswith("multipart/form-data; boundary=")
    assert b'name="pdf_file"; filename="proof.pdf"' in seen["body"]
    assert b"Content-Type: application/pdf" in seen["body"]
    assert PDF in seen["body"]


async def test_empty_profile_means_the_default() -> None:
    seen: list[str] = []

    def handle(request: httpx.Request) -> httpx.Response:
        seen.append(str(request.url))
        return httpx.Response(200, content=b"%PDF-1.6", headers=X4)

    await convert(httpx.MockTransport(handle), prepress_profile="")
    assert seen == ["http://prepress.test/pdfx?profile=generic-fogra39&title=packforge-d-h"]


async def test_redirects_are_followed_like_fetch() -> None:
    def handle(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/pdfx":
            return httpx.Response(307, headers={"location": "http://prepress.test/v2/pdfx"})
        assert request.method == "POST" and PDF in request.read()
        return httpx.Response(200, content=b"%PDF-1.6 moved", headers=X4)

    assert (await convert(httpx.MockTransport(handle))).pdf == b"%PDF-1.6 moved"


async def test_missing_optional_headers() -> None:
    result = await convert(answer(**{"x-pdfx-version": "PDF/X-4", "x-press-standard": "TRUE"}))
    assert (result.output_intent, result.press_standard) == ("", False)


# --- failures ---


async def test_unreachable_is_502_with_nodes_words() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("Connection refused")

    with pytest.raises(PlainHttpError) as caught:
        await convert(httpx.MockTransport(refuse), prepress_url="http://prepress.test/")
    assert caught.value.body == {
        "statusCode": 502,
        "message": "prepress service unreachable at http://prepress.test: fetch failed",
    }


async def test_timeout_is_502_with_nodes_words() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(5)
        return httpx.Response(200)

    with pytest.raises(PlainHttpError) as caught:
        await convert(httpx.MockTransport(slow), prepress_timeout_ms=50)
    assert caught.value.body == {
        "statusCode": 502,
        "message": "prepress service unreachable at http://prepress.test:"
        " The operation was aborted due to timeout",
    }


@pytest.mark.parametrize(("status", "expected"), [(503, 503), (500, 502), (422, 502), (404, 502), (302, 502)])
async def test_service_errors(status: int, expected: int) -> None:
    with pytest.raises(PlainHttpError) as caught:
        await convert(answer(status, b"\xef\xbb\xbfgs failed: \xff"))
    assert caught.value.status == expected
    # The byte order mark is dropped and the bad byte becomes U+FFFD, as res.text() does.
    assert caught.value.body["message"] == f"prepress conversion failed (HTTP {status}): gs failed: \ufffd"


async def test_long_error_bodies_are_cut_to_2000_characters() -> None:
    with pytest.raises(PlainHttpError) as caught:
        await convert(answer(500, b"x" * 5000))
    assert caught.value.body["message"] == "prepress conversion failed (HTTP 500): " + "x" * 2000


@pytest.mark.parametrize("version", [None, "PDF/X-3", "pdf/x-4", " PDF/X-4x"])
async def test_a_missing_version_marker_is_502(version: str | None) -> None:
    headers = {} if version is None else {"x-pdfx-version": version}
    with pytest.raises(PlainHttpError) as caught:
        await convert(answer(**headers))
    assert caught.value.body == {
        "statusCode": 502,
        "message": "prepress service returned a PDF without the PDF/X-4 version marker",
    }


@pytest.mark.parametrize("body", [b"", b"%PDF", b"<html>%PDF-1.6", b"PDF-1.6"])
async def test_something_that_is_not_a_pdf_is_502(body: bytes) -> None:
    with pytest.raises(PlainHttpError) as caught:
        await convert(answer(200, body, **X4))
    assert caught.value.body == {
        "statusCode": 502,
        "message": "prepress service returned something that is not a PDF",
    }


# --- the registry lookup ---


@pytest.mark.parametrize(
    ("settings", "kind"),
    [
        ({}, NoRegistryLookup),
        ({"registry_lookup": "stub"}, StubRegistryLookup),
        ({"registry_lookup": "stub", "node_env": "production"}, NoRegistryLookup),
        ({"registry_lookup": "STUB"}, NoRegistryLookup),
        ({"registry_lookup": "live"}, NoRegistryLookup),
    ],
)
def test_registry_lookup_choice(settings: dict[str, Any], kind: type) -> None:
    assert isinstance(registry_lookup(make_settings(**settings)), kind)


class Reg:
    gstin, udyam_reg, legal_name = "07AAECC1234E1Z5", "UDYAM-DL-09-0012345", "Capital Cartons"


async def test_registry_answers() -> None:
    stub = await StubRegistryLookup().lookup(Reg())
    assert list(stub) == ["state", "source", "detail", "checkedAtIso"]
    assert stub["state"] == "CONFIRMED" and stub["source"] == "stub"
    assert stub["detail"] == "development stub - no government registry was contacted"
    assert ISO_MS.match(stub["checkedAtIso"])
    none = await NoRegistryLookup().lookup(Reg())
    assert (none["state"], none["source"], none["detail"]) == (
        "NOT_RUN",
        "none",
        "live GSTIN/Udyam lookup is not implemented",
    )
    assert ISO_MS.match(none["checkedAtIso"])


# --- the inline job runner ---


async def done() -> dict[str, Any]:
    return {"ok": True}


async def fail(error: Exception) -> dict[str, Any]:
    raise error


async def test_run_inline_passes_results_through() -> None:
    assert await run_inline(done()) == {"ok": True}


@pytest.mark.parametrize(
    "error",
    [
        HttpError(404, "plan not found"),
        PlainHttpError(402, "insufficient credits: have 0, need 5 for export"),
        BodyHttpError(503, {"message": "cannot verify: x", "registryLookup": {}}),
    ],
)
async def test_run_inline_turns_http_errors_into_shape_b(error: Exception) -> None:
    with pytest.raises(PlainHttpError) as caught:
        await run_inline(fail(error))
    status, message = error.status, error.body["message"]  # type: ignore[attr-defined]
    assert caught.value.status == status
    assert caught.value.body == {"statusCode": status, "message": message}


async def test_run_inline_lets_crashes_through() -> None:
    with pytest.raises(RuntimeError):
        await run_inline(fail(RuntimeError("engine exploded")))
