"""The payment gateway code (app/services/payments.py), without a database.

Most cases replay tests/fixtures/payments.json, recorded by running the real
apps/api/src/payments.ts under Node (tools/dump_payments_fixtures.mjs):
signature verdicts for ~570 headers, event parsing, and every checkout's
request and answer. The explicit tests after them spell out the
security-relevant rules one by one, so a reader does not need the fixture to
see what is accepted.

No test reaches Stripe or Razorpay: checkouts go through httpx.MockTransport,
and `no_real_gateway_calls` fails any test that tries the real network.
"""

import asyncio
import hashlib
import hmac
import math
import time
from collections.abc import AsyncIterator, Iterator
from typing import Any

import httpx
import pytest

from app.domain.collab import checkout_item
from app.domain.shared.js import js_number_to_string, js_stringify
from app.errors import PlainHttpError
from app.services import payments
from app.services.payments import (
    Gateways,
    JsonSyntaxError,
    js_buffer_to_string,
    js_is_integer,
    js_json_parse,
    js_number,
    parse_razorpay,
    parse_stripe,
    razorpay_checkout,
    same_hex,
    stripe_checkout,
    url_search_params,
    verify_razorpay,
    verify_stripe,
    webhook_secret,
)
from tests.helpers import load_fixture, make_settings

FIXTURE = load_fixture("payments.json")


@pytest.fixture(autouse=True)
def no_real_gateway_calls(monkeypatch: pytest.MonkeyPatch) -> Iterator[None]:
    """Fail the test if anything tries to open a real HTTP connection (Stripe, Razorpay)."""
    attempts: list[str] = []

    async def refuse(self: httpx.AsyncHTTPTransport, request: httpx.Request) -> httpx.Response:
        attempts.append(str(request.url))
        raise httpx.ConnectError("tests must not reach the network", request=request)

    monkeypatch.setattr(httpx.AsyncHTTPTransport, "handle_async_request", refuse)
    yield
    assert attempts == [], f"a test tried to reach {attempts}"


def show(value: Any) -> str:
    """The fixture's `show()`: JSON.stringify, with NaN and Infinity written as {"$number": ...}."""

    def mark(v: Any) -> Any:
        if isinstance(v, float) and not math.isfinite(v):
            return {"$number": js_number_to_string(v)}
        if isinstance(v, dict):
            return {key: mark(item) for key, item in v.items()}
        if isinstance(v, list):
            return [mark(item) for item in v]
        return v

    return js_stringify(mark(value))


# ------------------------------------------------------------- fixtures from payments.ts ---


@pytest.mark.parametrize("case", FIXTURE["numbers"], ids=lambda c: repr(c["text"]))
def test_number_matches_javascript(case: dict[str, Any]) -> None:
    number = js_number(case["text"])
    assert show(number) == case["number"]
    assert js_is_integer(number) == case["isInteger"]
    assert js_number_to_string(number) == case["string"]


def test_buffer_to_string_matches_node() -> None:
    wrong = [
        case["hex"]
        for case in FIXTURE["utf8"]
        if js_buffer_to_string(bytes.fromhex(case["hex"])) != case["text"]
    ]
    assert wrong == []


@pytest.mark.parametrize("case", FIXTURE["json"], ids=lambda c: c["hex"][:40] or "empty")
def test_json_parse_matches_javascript(case: dict[str, Any]) -> None:
    text = js_buffer_to_string(bytes.fromhex(case["hex"]))
    if case["ok"]:
        assert show(js_json_parse(text)) == case["value"]
    else:
        with pytest.raises(JsonSyntaxError):
            js_json_parse(text)


@pytest.mark.parametrize("case", FIXTURE["webhookSecrets"], ids=lambda c: f"{c['provider']}-{c['value']!r}")
def test_webhook_secret_is_trimmed_like_typescript(case: dict[str, Any]) -> None:
    name = case["provider"] + "_webhook_secret"
    settings = make_settings(**({} if case["value"] is None else {name: case["value"]}))
    assert webhook_secret(settings, case["provider"]) == case["result"]


@pytest.mark.parametrize("case", FIXTURE["verifyStripe"], ids=lambda c: c["label"])
def test_verify_stripe_matches_typescript(case: dict[str, Any]) -> None:
    raw = bytes.fromhex(case["rawHex"])
    assert verify_stripe(raw, case["header"], case["secret"], case["now"]) == case["result"]


@pytest.mark.parametrize("case", FIXTURE["verifyRazorpay"], ids=lambda c: c["label"])
def test_verify_razorpay_matches_typescript(case: dict[str, Any]) -> None:
    raw = bytes.fromhex(case["rawHex"])
    assert verify_razorpay(raw, case["header"], case["secret"]) == case["result"]


def _check_parse(case: dict[str, Any], parse: Any) -> None:
    body = js_json_parse(case["body"])
    if "throws" in case:
        kind, _, message = case["throws"].partition(": ")
        assert kind == "TypeError"
        with pytest.raises(TypeError) as caught:
            parse(body)
        assert str(caught.value) == message
    else:
        assert show(parse(body)) == case["result"]


@pytest.mark.parametrize("case", FIXTURE["parseStripe"], ids=lambda c: c["body"][:80])
def test_parse_stripe_matches_typescript(case: dict[str, Any]) -> None:
    _check_parse(case, parse_stripe)


@pytest.mark.parametrize("case", FIXTURE["parseRazorpay"], ids=lambda c: c["body"][:80])
def test_parse_razorpay_matches_typescript(case: dict[str, Any]) -> None:
    _check_parse(case, lambda body: parse_razorpay(body, case["eventId"]))


class StallingBody(httpx.AsyncByteStream):
    """A response body that starts and never finishes."""

    async def __aiter__(self) -> AsyncIterator[bytes]:
        yield b'{"id":"cs_partial"'
        await asyncio.sleep(3600)


def fixture_transport(respond: dict[str, Any], sent: list[httpx.Request]) -> httpx.MockTransport:
    """Answers like the fixture's stand-in for fetch did."""

    async def handler(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        if respond.get("network"):
            raise httpx.ConnectError("connection refused", request=request)
        if respond.get("timeout"):
            await asyncio.sleep(3600)
        headers = {"content-type": "application/json"}
        if respond.get("stallBody"):
            return httpx.Response(200, headers=headers, stream=StallingBody())
        if "contentType" in respond:
            headers = {} if respond["contentType"] is None else {"content-type": respond["contentType"]}
        body = respond.get("body")
        return httpx.Response(respond["status"], headers=headers, content=(body or "").encode("utf-8"))

    return httpx.MockTransport(handler)


@pytest.mark.parametrize("case", FIXTURE["checkout"]["cases"], ids=lambda c: c["label"])
async def test_checkout_matches_typescript(case: dict[str, Any]) -> None:
    settings = make_settings(**{name.lower(): value for name, value in case["env"].items()})
    item = checkout_item(case["packCode"], case["planCode"])
    sent: list[httpx.Request] = []
    slow = case["respond"].get("timeout") or case["respond"].get("stallBody")
    gateways = Gateways(
        transport=fixture_transport(case["respond"], sent),
        timeout_seconds=0.2 if slow else 20.0,
        now_ms=lambda: FIXTURE["checkout"]["dateNow"],
    )
    run = stripe_checkout if case["provider"] == "stripe" else razorpay_checkout
    if "result" in case:
        assert show(await run(settings, gateways, case["orgId"], item)) == case["result"]
    else:
        with pytest.raises(PlainHttpError) as caught:
            await run(settings, gateways, case["orgId"], item)
        assert (caught.value.status, caught.value.body["message"]) == (case["status"], case["message"])
    if case["request"] is None:
        assert sent == []  # refused before anything was sent
    else:
        (request,) = sent
        expected = case["request"]
        assert (str(request.url), request.method) == (expected["url"], expected["method"])
        for name, value in expected["headers"].items():
            assert request.headers[name] == value
        assert request.content == expected["body"].encode("utf-8")


def test_fixture_checkout_covers_every_outcome() -> None:
    cases = FIXTURE["checkout"]["cases"]
    assert {c.get("status") for c in cases} == {None, 501, 502}
    assert sum(1 for c in FIXTURE["verifyStripe"] if c["result"] is None) > 50


# --------------------------------------------------------------- the rules, spelled out ---

SECRET = "whsec_fake"
NOW = 1_764_927_000
BODY = b'{"id":"evt_1","type":"checkout.session.completed"}'


def stripe_header(t: int | str, body: bytes = BODY, secret: str = SECRET) -> str:
    signature = hmac.new(secret.encode(), str(t).encode() + b"." + body, hashlib.sha256).hexdigest()
    return f"t={t},v1={signature}"


def test_stripe_signature_accepts_the_real_thing() -> None:
    assert verify_stripe(BODY, stripe_header(NOW), SECRET, NOW) is None


def test_stripe_signature_refuses_a_tampered_body() -> None:
    tampered = BODY.replace(b"evt_1", b"evt_2")
    assert verify_stripe(tampered, stripe_header(NOW), SECRET, NOW) == "signature does not match"


def test_stripe_signature_refuses_a_wrong_secret() -> None:
    header = stripe_header(NOW, secret="whsec_other")
    assert verify_stripe(BODY, header, SECRET, NOW) == "signature does not match"


@pytest.mark.parametrize("age", [-301, 301, 600, -600, NOW])
def test_stripe_signature_refuses_timestamps_more_than_300s_away(age: int) -> None:
    header = stripe_header(NOW - age)
    assert verify_stripe(BODY, header, SECRET, NOW) == "signature timestamp outside the 300s tolerance"


@pytest.mark.parametrize("age", [-300, 0, 300])
def test_stripe_signature_accepts_timestamps_within_300s(age: int) -> None:
    assert verify_stripe(BODY, stripe_header(NOW - age), SECRET, NOW) is None


def test_stripe_signature_uses_the_clock_by_default() -> None:
    now = math.floor(time.time())
    assert verify_stripe(BODY, stripe_header(now), SECRET) is None
    assert verify_stripe(BODY, stripe_header(now - 1000), SECRET) == (
        "signature timestamp outside the 300s tolerance"
    )


def test_stripe_signature_with_several_v1_values() -> None:
    good = stripe_header(NOW).split("v1=")[1]
    header = f"t={NOW},v1={'0' * 64},v1={good},v0={'1' * 64}"
    assert verify_stripe(BODY, header, SECRET, NOW) is None
    # Only v1 counts: the right signature under v0 is not enough.
    assert verify_stripe(BODY, f"t={NOW},v0={good}", SECRET, NOW) == "malformed Stripe-Signature header"


@pytest.mark.parametrize(
    ("header", "reason"),
    [
        ("", "malformed Stripe-Signature header"),
        ("v1=abc", "malformed Stripe-Signature header"),  # no t
        ("t=soon,v1=abc", "malformed Stripe-Signature header"),  # t not a number
        ("t=1.5,v1=abc", "malformed Stripe-Signature header"),  # t not whole
        (f"t={NOW}", "malformed Stripe-Signature header"),  # no v1
        (f"t={NOW},v1=", "malformed Stripe-Signature header"),  # empty v1
        (f"t ={NOW},v1=abc", "malformed Stripe-Signature header"),  # key must be exactly "t"
        ("t=,v1=abc", "signature timestamp outside the 300s tolerance"),  # Number("") is 0
        (f"t=0x{NOW:x},v1=abc", "signature does not match"),  # hex t is a number in JavaScript
    ],
)
def test_stripe_signature_header_parsing(header: str, reason: str) -> None:
    assert verify_stripe(BODY, header, SECRET, NOW) == reason


def test_stripe_signature_odd_spacing_is_trimmed() -> None:
    good = stripe_header(NOW).split("v1=")[1]
    for header in (f" t={NOW} , v1={good} ", f"\xa0t={NOW},\tv1={good}\xa0", f"t= {NOW},v1={good}"):
        assert verify_stripe(BODY, header, SECRET, NOW) is None, header


def test_stripe_signs_over_the_number_not_the_header_spelling() -> None:
    # t=0x... is read as a number; the signed text uses that number printed back.
    good = stripe_header(NOW).split("v1=")[1]
    assert verify_stripe(BODY, f"t=0x{NOW:x},v1={good}", SECRET, NOW) is None
    assert verify_stripe(BODY, stripe_header(f"0x{NOW:x}"), SECRET, NOW) == "signature does not match"


def test_stripe_signs_over_the_body_decoded_as_utf8() -> None:
    """TS bug kept: invalid UTF-8 is turned into U+FFFD before signing, so Stripe's own
    signature over such bytes is refused, and one over the replaced text is accepted."""
    raw = b'{"id":"\xff"}'
    assert verify_stripe(raw, stripe_header(NOW, raw), SECRET, NOW) == "signature does not match"
    replaced = '{"id":"�"}'.encode()
    assert verify_stripe(raw, stripe_header(NOW, replaced), SECRET, NOW) is None


def test_razorpay_signature() -> None:
    signature = hmac.new(SECRET.encode(), BODY, hashlib.sha256).hexdigest()
    assert verify_razorpay(BODY, signature, SECRET) is None
    assert verify_razorpay(BODY, f"  {signature}\t", SECRET) is None
    assert verify_razorpay(BODY.replace(b"1", b"2"), signature, SECRET) == "signature does not match"
    wrong = hmac.new(b"other", BODY, hashlib.sha256).hexdigest()
    assert verify_razorpay(BODY, wrong, SECRET) == "signature does not match"
    assert verify_razorpay(BODY, "", SECRET) == "missing X-Razorpay-Signature header"
    assert verify_razorpay(BODY, "   ", SECRET) == "signature does not match"  # not "missing"


@pytest.mark.parametrize(
    "variant",
    [
        lambda s: s.upper(),  # Node writes lower-case hex; case matters
        lambda s: s[:-1],  # too short
        lambda s: s + "0",  # too long
        lambda s: s[:-1] + "\xe9",  # same length in characters, one byte longer in UTF-8
        lambda s: "sha256=" + s,
    ],
)
def test_razorpay_signature_variants_are_refused(variant: Any) -> None:
    signature = hmac.new(SECRET.encode(), BODY, hashlib.sha256).hexdigest()
    assert verify_razorpay(BODY, variant(signature), SECRET) == "signature does not match"


def test_signatures_are_compared_in_constant_time(monkeypatch: pytest.MonkeyPatch) -> None:
    calls: list[tuple[bytes, bytes]] = []
    real = hmac.compare_digest

    def spy(a: bytes, b: bytes) -> bool:
        calls.append((a, b))
        return real(a, b)

    monkeypatch.setattr(payments.hmac, "compare_digest", spy)
    signature = hmac.new(SECRET.encode(), BODY, hashlib.sha256).hexdigest()
    assert verify_razorpay(BODY, signature, SECRET) is None
    assert verify_razorpay(BODY, "0" * 64, SECRET) == "signature does not match"
    assert len(calls) == 2
    # A length mismatch answers False without the compare, as the TS code does.
    assert same_hex("abc", "abcd") is False
    assert len(calls) == 2


def test_url_search_params_encoding() -> None:
    # URLSearchParams keeps * - . _ and turns a space into +; urlencode() would escape * and keep ~.
    fields = {"a[0]": "x y*z~", "é": "/?&="}
    assert url_search_params(fields) == "a%5B0%5D=x+y*z%7E&%C3%A9=%2F%3F%26%3D"


def test_json_parse_refuses_what_javascript_refuses() -> None:
    for text in ("NaN", "[Infinity]", '{"a":-Infinity}', "﻿{}", "{'a':1}"):
        with pytest.raises(JsonSyntaxError):
            js_json_parse(text)
    assert js_json_parse("1" * 5000) == math.inf  # JavaScript reads it as Infinity


async def test_gateway_redirects_are_followed() -> None:
    sent: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        sent.append(str(request.url))
        if request.url.path == "/v1/checkout/sessions":
            return httpx.Response(307, headers={"location": "https://api.stripe.com/v1/moved"})
        return httpx.Response(200, json={"id": "cs_moved", "url": "u"})

    gateways = Gateways(transport=httpx.MockTransport(handler))
    settings = make_settings(stripe_secret_key="sk_test_fake")
    result = await stripe_checkout(settings, gateways, "org-1", checkout_item("CREDITS_100"))
    assert result == {"provider": "stripe", "id": "cs_moved", "url": "u"}
    assert sent == ["https://api.stripe.com/v1/checkout/sessions", "https://api.stripe.com/v1/moved"]


async def test_gateway_time_limit_covers_the_whole_call() -> None:
    async def slow(request: httpx.Request) -> httpx.Response:
        await asyncio.sleep(3600)
        raise AssertionError("unreachable")

    gateways = Gateways(transport=httpx.MockTransport(slow), timeout_seconds=0.05)
    settings = make_settings(razorpay_key_id="rzp_test_fake", razorpay_key_secret="secret_fake")
    started = time.monotonic()
    with pytest.raises(PlainHttpError) as caught:
        await razorpay_checkout(settings, gateways, "org-1", checkout_item("CREDITS_100"))
    assert time.monotonic() - started < 5
    assert caught.value.body == {
        "statusCode": 502,
        "message": "Razorpay unreachable: The operation was aborted due to timeout",
    }
