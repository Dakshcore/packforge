"""Payment gateways: webhook signatures, reading gateway events, checkouts (apps/api/src/payments.ts).

Three jobs, as in the TS file:

1. **Is this webhook really from the gateway?** `verify_stripe` and
   `verify_razorpay` check the HMAC-SHA256 signature the gateway puts in a
   header, computed over the exact request bytes with a secret only we and the
   gateway know. Comparisons are constant-time (`hmac.compare_digest`, the
   Python name for Node's `timingSafeEqual`), so an attacker cannot learn the
   right signature one character at a time by timing our answers.
2. **What does the event mean for us?** `parse_stripe` and `parse_razorpay`
   turn a gateway's event into the collab `PaymentEvent` (a credit pack paid,
   a plan period paid, a plan ended) or an "ignored" reason. What a payment
   buys is decided by `apply_payment` in app/domain/collab, not here.
3. **Start a payment.** `stripe_checkout` and `razorpay_checkout` call the
   gateways' HTTP APIs (with httpx) and hand back what the browser needs.

The database side (idempotency, the per-org lock, the ledger) is in
app/routers/payments.py.

Parity notes. The TS code leans on JavaScript behaviour in places that matter
for which requests are accepted, so this module reproduces it exactly, and
tests/test_payments.py checks every case against fixtures recorded from
payments.ts itself (tools/dump_payments_fixtures.mjs):

    JavaScript                         Python here              why not the obvious Python
    Number(text)                       js_number(text)          float() accepts "1_000", "nan", "infinity";
                                                                Number() accepts "0x1f", "" (= 0), " 12 "
    Number.isInteger(n)                js_is_integer(n)         -
    buffer.toString("utf8")            js_buffer_to_string(b)   same bytes -> same text (invalid bytes
                                                                become U+FFFD); checked byte by byte
    Buffer.from(text, "utf8")          js_utf8(text)            a lone surrogate becomes U+FFFD, not an error
    JSON.parse(text)                   js_json_parse(text)      json.loads accepts NaN and Infinity
    s.trim()                           js_trim(s)               (shared) str.strip() removes other characters
    new URLSearchParams(...).toString  url_search_params(...)   urlencode() escapes "*" and keeps "~"

Settings: the TS code reads each variable with `(process.env[name] ?? "").trim()`,
so a value of only spaces counts as unset. Settings here are read once at
startup, untrimmed, so every value is passed through `_env()` before use.
"""

import asyncio
import base64
import hashlib
import hmac
import json
import math
import re
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from typing import Any, Literal, NotRequired, TypedDict

import httpx

from app.config import Settings
from app.domain.collab import CheckoutItem, PaymentEvent
from app.domain.shared.js import (
    UNDEFINED,
    js_number_to_string,
    js_string,
    js_stringify,
    js_trim,
    js_truthy,
    to_js_number,
)
from app.errors import PlainHttpError

Provider = Literal["stripe", "razorpay"]


class ParsedWebhook(TypedDict):
    """What a verified webhook means for us: an event id (for replay checks), its type,
    and either a payment event to apply or the reason it is ignored (`event` is then None)."""

    eventId: str
    type: str
    event: PaymentEvent | None
    ignored: NotRequired[str]


# ---------------------------------------------------------------- JavaScript behaviour ---


_LONE_SURROGATE = re.compile("[\ud800-\udfff]")


def js_utf8(text: str) -> bytes:
    """The UTF-8 bytes Node uses for a string (Buffer.from(text), crypto, fetch bodies).

    A lone surrogate (half of an emoji; possible in JSON text such as "\\ud800")
    becomes U+FFFD, where Python's encode() would raise.
    """
    return _LONE_SURROGATE.sub("�", text).encode("utf-8")


def js_buffer_to_string(raw: bytes) -> str:
    """buffer.toString("utf8"): bytes that are not valid UTF-8 become U+FFFD, a byte-order mark is kept.

    Python's "replace" error handler and Node agree on how many U+FFFD each
    broken sequence becomes; the `utf8` fixture checks it on 330 byte strings.
    """
    return raw.decode("utf-8", errors="replace")


_DECIMAL_LITERAL = re.compile(r"[+-]?(?:[0-9]+\.?[0-9]*|\.[0-9]+)(?:[eE][+-]?[0-9]+)?")
_PREFIXED_LITERAL = re.compile(r"0(?:[xX][0-9a-fA-F]+|[oO][0-7]+|[bB][01]+)")
_PREFIX_BASE = {"x": 16, "o": 8, "b": 2}


def js_number(text: str) -> float:
    """JavaScript's Number(text) for a string.

    Surrounding whitespace is ignored and an empty string is 0. Accepts decimal
    numbers ("12", "1.5", ".5", "5.", "1e3", "+5"), "Infinity" with an optional
    sign, and unsigned 0x / 0o / 0b literals. Anything else is NaN, including
    "1_000", "nan", "infinity" and "-0x1f", which Python's float() or int()
    would read differently.
    """
    s = js_trim(text)
    if s == "":
        return 0.0
    if s in ("Infinity", "+Infinity"):
        return math.inf
    if s == "-Infinity":
        return -math.inf
    if _PREFIXED_LITERAL.fullmatch(s):
        value = int(s[2:], _PREFIX_BASE[s[1].lower()])
        try:
            return float(value)  # rounds to the nearest double, as Number() does
        except OverflowError:
            return math.inf
    if _DECIMAL_LITERAL.fullmatch(s):
        return float(s)  # "1e400" is inf in both languages
    return math.nan


def js_is_integer(value: float) -> bool:
    """Number.isInteger: finite and whole. 5.0 and 1e21 count; NaN and Infinity do not."""
    return math.isfinite(value) and value == math.floor(value)


class JsonSyntaxError(ValueError):
    """The text is not JSON that JavaScript's JSON.parse accepts."""


def _refuse_constant(name: str) -> Any:
    raise JsonSyntaxError(f"{name} is not JSON")


def _parse_int(text: str) -> int | float:
    # Python 3.12 refuses to turn more than 4,300 digits into an int; JavaScript
    # reads such a number as Infinity. float() has no such limit.
    return int(text) if len(text) <= 4000 else float(text)


def js_json_parse(text: str) -> Any:
    """JSON.parse(text). Raises JsonSyntaxError where JavaScript throws a SyntaxError.

    json.loads alone also accepts NaN, Infinity and -Infinity, which JSON.parse
    refuses. A leading byte-order mark is refused by both. Big numbers become
    Python ints; the readers below turn them into JavaScript numbers.
    """
    try:
        return json.loads(text, parse_constant=_refuse_constant, parse_int=_parse_int)
    except (ValueError, RecursionError) as exc:  # json.JSONDecodeError is a ValueError
        raise JsonSyntaxError(str(exc)) from None


# --- reading untrusted JSON, as payments.ts does (`obj`, `str`, `num`) ---


def _obj(value: Any) -> dict[str, Any]:
    """`obj()`: the value if it is a JSON object, else {} (arrays, strings, null, missing)."""
    return value if isinstance(value, dict) else {}


def _str(value: Any) -> str:
    """`str()`: the value if it is a string, else "" (numbers are not converted)."""
    return value if isinstance(value, str) else ""


def _num(value: Any) -> int | float:
    """`num()`: the value if it is a finite number, else NaN (strings, booleans, null are NaN).

    Python ints are exact at any size, JavaScript numbers are not: a number too
    big for a double is Infinity in JavaScript, so NaN here.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        return math.nan
    number = to_js_number(value)
    return number if math.isfinite(number) else math.nan


def _field(body: Any, key: str) -> Any:
    """`body.key` on the parsed webhook body, which JSON.parse may have made into any JSON value.

    Arrays, strings, numbers and booleans have none of the fields we read, so
    they read as missing. Reading a field of null throws in JavaScript (the TS
    API then answers 500); the same happens here.
    """
    if body is None:
        raise TypeError(f"Cannot read properties of null (reading '{key}')")
    return body.get(key) if isinstance(body, dict) else None


def _env(value: str | None) -> str:
    """`(process.env[name] ?? "").trim()`: a setting as the TS code reads it."""
    return js_trim(value or "")


# ------------------------------------------------------------------- signatures ---


def webhook_secret(settings: Settings, provider: Provider) -> str | None:
    """The webhook signing secret, or None when it is not configured (the route then answers 503)."""
    value = settings.stripe_webhook_secret if provider == "stripe" else settings.razorpay_webhook_secret
    return _env(value) or None


def hmac_hex(secret: str, data: bytes) -> str:
    """Lower-case hex HMAC-SHA256 of `data`, keyed with the secret's UTF-8 bytes (Node's createHmac)."""
    return hmac.new(js_utf8(secret), data, hashlib.sha256).hexdigest()


def same_hex(a: str, b: str) -> bool:
    """`sameHex()`: equal UTF-8 bytes, compared in constant time.

    Different lengths answer False at once, before the constant-time compare,
    exactly as the TS code checks length first (timingSafeEqual throws on
    different lengths). That reveals only the length, which for a hex SHA-256
    is public anyway (64). Case matters: Node writes lower-case hex, so an
    upper-case signature does not match.
    """
    x, y = js_utf8(a), js_utf8(b)
    return len(x) == len(y) and hmac.compare_digest(x, y)


def _now_sec() -> int:
    return math.floor(time.time())  # Math.floor(Date.now() / 1000)


def verify_stripe(
    raw: bytes, header: str, secret: str, now_sec: int | None = None, tolerance_sec: int = 300
) -> str | None:
    """Check a Stripe-Signature header; None when it is good, else the reason it is refused.

    The header is `t=<unix seconds>,v1=<hex>[,v1=<hex>...]`; any v1 may match.
    The expected v1 is the hex HMAC-SHA256 of "<t>.<body>". Signatures more
    than `tolerance_sec` from now (either direction) are refused, so a captured
    request cannot be replayed later.

    Exactly as payments.ts reads it (the fixture covers ~530 headers):
    - The header is split on ",", each part trimmed (JavaScript's trim, so a
      no-break space or tab counts), then split on "=". Only the first two
      pieces count: "v1=abc=def" is v1 "abc". Keys must be exactly "t"/"v1".
    - The first `t` part wins. Its value goes through Number(): "" is 0 (then
      refused as too old), "0x6553f100" and "1.7e9" are accepted, "1.5" and
      "abc" are malformed.
    - The signed text uses String(t), the number printed back, not the header's
      own spelling: for "t=1.7e9" the HMAC is over "1700000000.<body>".
    - The body is decoded as UTF-8 first (invalid bytes become U+FFFD) and the
      HMAC is over that text's UTF-8. For valid UTF-8 (which Stripe always
      sends) that is the same as the raw bytes. See PORTING_NOTES.md.
    """
    now = _now_sec() if now_sec is None else now_sec
    parts = [js_trim(part).split("=") for part in header.split(",")]
    # parts.find(([k]) => k === "t")?.[1]: the first "t" part's value, which may itself be missing.
    t_part = next((part for part in parts if part[0] == "t"), None)
    t = js_number(t_part[1]) if t_part is not None and len(t_part) > 1 else math.nan  # Number(undefined)
    # parts.filter(([k, v]) => k === "v1" && v): non-empty values only.
    signatures = [part[1] for part in parts if part[0] == "v1" and len(part) > 1 and part[1] != ""]
    if not js_is_integer(t) or not signatures:
        return "malformed Stripe-Signature header"
    if abs(now - t) > tolerance_sec:
        return "signature timestamp outside the " + js_number_to_string(tolerance_sec) + "s tolerance"
    expected = hmac_hex(secret, js_utf8(js_number_to_string(t) + "." + js_buffer_to_string(raw)))
    # .some(): stops at the first match, as the TS code does.
    return (
        None if any(same_hex(signature, expected) for signature in signatures) else "signature does not match"
    )


def verify_razorpay(raw: bytes, header: str, secret: str) -> str | None:
    """Check an X-Razorpay-Signature header: the hex HMAC-SHA256 of the raw body bytes.

    An empty header is "missing"; one of only spaces is trimmed to "" and then
    "does not match". Surrounding whitespace is ignored (JavaScript's trim).
    """
    if not header:
        return "missing X-Razorpay-Signature header"
    return None if same_hex(js_trim(header), hmac_hex(secret, raw)) else "signature does not match"


# ---------------------------------------------------------------- reading events ---


def parse_stripe(body: Any) -> ParsedWebhook:
    """A Stripe event as a PaymentEvent, or ignored with a reason.

    One-time packs complete in checkout.session.completed; every paid
    subscription invoice (first and renewals) is invoice.paid. Subscription-mode
    checkout sessions are ignored, so the first period is not granted twice.
    """
    event_id, event_type = _str(_field(body, "id")), _str(_field(body, "type"))
    o = _obj(_obj(_field(body, "data")).get("object"))
    if event_type == "checkout.session.completed":
        if _str(o.get("mode")) != "payment":
            return _ignored(event_id, event_type, "subscription checkouts are applied from invoice.paid")
        if _str(o.get("payment_status")) != "paid":
            return _ignored(event_id, event_type, "payment_status is " + _str(o.get("payment_status")))
        md = _obj(o.get("metadata"))
        event: PaymentEvent = {
            "kind": "credit_pack",
            "orgId": _str(md.get("orgId")) or _str(o.get("client_reference_id")),
            "packCode": _str(md.get("packCode")),
            "amountPaise": _num(o.get("amount_total")),
            "currency": _str(o.get("currency")),
            # An expanded payment_intent (an object, not its id) reads as "", so the session id is used.
            "paymentRef": _str(o.get("payment_intent")) or _str(o.get("id")),
        }
        return {"eventId": event_id, "type": event_type, "event": event}
    if event_type == "invoice.paid":
        # Newer API versions moved subscription details under invoice.parent.
        # `??` falls back only when the first is null or missing: a `false` or
        # "" there does not fall back (and then reads as {}).
        nested = _obj(o.get("parent")).get("subscription_details")
        details = _obj(o.get("subscription_details") if nested is None else nested)
        subscription_ref = _str(details.get("subscription")) or _str(o.get("subscription"))
        md = _obj(details.get("metadata"))
        if not subscription_ref:
            return _ignored(event_id, event_type, "invoice is not for a subscription")
        event = {
            "kind": "plan_paid",
            "orgId": _str(md.get("orgId")),
            "planCode": _str(md.get("planCode")),
            "subscriptionRef": subscription_ref,
            "paymentRef": _str(o.get("id")),
        }
        return {"eventId": event_id, "type": event_type, "event": event}
    if event_type == "customer.subscription.deleted":
        event = {
            "kind": "plan_ended",
            "orgId": _str(_obj(o.get("metadata")).get("orgId")),
            "subscriptionRef": _str(o.get("id")),
        }
        return {"eventId": event_id, "type": event_type, "event": event}
    return _ignored(event_id, event_type, "event type not handled")


def parse_razorpay(body: Any, event_id: str) -> ParsedWebhook:
    """A Razorpay event as a PaymentEvent, or ignored with a reason.

    Packs are orders, applied on order.paid (the order carries our notes);
    plans are subscriptions, applied on subscription.charged for every paid
    cycle. The event id comes from the X-Razorpay-Event-Id header, which the
    signature does not cover (the payment id's unique key covers that gap).
    """
    event_type = _str(_field(body, "event"))
    p = _obj(_field(body, "payload"))
    payment = _obj(_obj(p.get("payment")).get("entity"))
    order = _obj(_obj(p.get("order")).get("entity"))
    sub = _obj(_obj(p.get("subscription")).get("entity"))
    if event_type == "order.paid":
        notes = _obj(order.get("notes"))
        event: PaymentEvent = {
            "kind": "credit_pack",
            "orgId": _str(notes.get("orgId")),
            "packCode": _str(notes.get("packCode")),
            "amountPaise": _num(order.get("amount_paid")),
            "currency": _str(order.get("currency")),
            "paymentRef": _str(payment.get("id")) or _str(order.get("id")),
        }
        return {"eventId": event_id, "type": event_type, "event": event}
    if event_type == "subscription.charged":
        notes = _obj(sub.get("notes"))
        event = {
            "kind": "plan_paid",
            "orgId": _str(notes.get("orgId")),
            "planCode": _str(notes.get("planCode")),
            "subscriptionRef": _str(sub.get("id")),
            # No payment entity: "" (see PORTING_NOTES.md, prompt 9, on empty payment refs).
            "paymentRef": _str(payment.get("id")),
        }
        return {"eventId": event_id, "type": event_type, "event": event}
    if event_type in ("subscription.cancelled", "subscription.completed", "subscription.halted"):
        event = {
            "kind": "plan_ended",
            "orgId": _str(_obj(sub.get("notes")).get("orgId")),
            "subscriptionRef": _str(sub.get("id")),
        }
        return {"eventId": event_id, "type": event_type, "event": event}
    return _ignored(event_id, event_type, "event type not handled")


def _ignored(event_id: str, event_type: str, reason: str) -> ParsedWebhook:
    return {"eventId": event_id, "type": event_type, "event": None, "ignored": reason}


# ----------------------------------------------------------------------- checkout ---

STRIPE_CHECKOUT_URL = "https://api.stripe.com/v1/checkout/sessions"
RAZORPAY_ORDERS_URL = "https://api.razorpay.com/v1/orders"
RAZORPAY_SUBSCRIPTIONS_URL = "https://api.razorpay.com/v1/subscriptions"
DEFAULT_RETURN_URL = "http://localhost:3000/billing"
# AbortSignal.timeout(20000): the whole gateway call, body included.
GATEWAY_TIMEOUT_SECONDS = 20.0
# Node's fetch error messages, which the 502 bodies repeat (see `_gateway`).
FETCH_FAILED = "fetch failed"
FETCH_TIMED_OUT = "The operation was aborted due to timeout"


def _date_now() -> int:
    return int(time.time() * 1000)  # Date.now(): milliseconds


@dataclass(frozen=True)
class Gateways:
    """How checkout reaches Stripe and Razorpay.

    The route gets one through the `get_gateways` dependency. Tests replace it
    (app.dependency_overrides) with one whose `transport` is an
    httpx.MockTransport, so no test ever calls the real gateways.
    """

    transport: httpx.AsyncBaseTransport | None = None
    timeout_seconds: float = GATEWAY_TIMEOUT_SECONDS
    # Date.now(), used in the Razorpay order's receipt.
    now_ms: Callable[[], int] = field(default=_date_now)


def get_gateways() -> Gateways:
    """FastAPI dependency: the real gateways."""
    return Gateways()


def _not_configured(what: str) -> PlainHttpError:
    return PlainHttpError(501, what + " is not configured; no payment was started")


async def _gateway(
    gateways: Gateways, url: str, headers: dict[str, str], body: bytes, name: str
) -> dict[str, Any]:
    """POST to a gateway and return its JSON answer (an object, else {}). Mirrors `gateway()` in payments.ts.

    - The request cannot be sent, or no answer arrives within the time limit:
      502 "<name> unreachable: <reason>". The reasons are Node's fetch messages
      ("fetch failed", "The operation was aborted due to timeout"), because
      that is what the TS API puts in the body; httpx's own messages differ.
    - An answer arrives: its body is read as JSON. A body that is not JSON (or
      that does not finish within the time limit) counts as {}.
    - A status outside 200-299: 502 "<name> refused the checkout (HTTP <status>):
      <the gateway's error.message, else error.description>".
    Redirects are followed, as fetch does by default.
    """
    deadline = asyncio.get_running_loop().time() + gateways.timeout_seconds
    async with httpx.AsyncClient(transport=gateways.transport, follow_redirects=True, timeout=None) as client:
        try:
            async with asyncio.timeout_at(deadline):
                request = client.build_request("POST", url, headers=headers, content=body)
                response = await client.send(request, stream=True)
        except TimeoutError:
            raise PlainHttpError(502, name + " unreachable: " + FETCH_TIMED_OUT) from None
        except Exception as exc:  # fetch rejects with "fetch failed" for every network problem
            raise PlainHttpError(502, name + " unreachable: " + FETCH_FAILED) from exc
        try:
            # `await res.json().catch(() => ({}))`
            async with asyncio.timeout_at(deadline):
                content = await response.aread()
            # Response.json() decodes UTF-8 and drops a leading byte-order mark ("utf-8-sig").
            data = _obj(js_json_parse(content.decode("utf-8-sig", errors="replace")))
        except (TimeoutError, httpx.HTTPError, JsonSyntaxError):
            data = {}
        finally:
            await response.aclose()
    if not 200 <= response.status_code <= 299:  # res.ok
        error = _obj(data.get("error"))
        # str(error.message || error.description): a non-string message (123) gives "".
        message = error.get("message")
        detail = _str(message if js_truthy(message) else error.get("description"))
        raise PlainHttpError(502, f"{name} refused the checkout (HTTP {response.status_code}): {detail}")
    return data


# What URLSearchParams leaves as-is; a space becomes "+", every other byte %XX.
_FORM_SAFE = frozenset(b"*-._0123456789ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz")


def _form_component(text: str) -> str:
    out = []
    for byte in js_utf8(text):
        if byte in _FORM_SAFE:
            out.append(chr(byte))
        elif byte == 0x20:
            out.append("+")
        else:
            out.append(f"%{byte:02X}")
    return "".join(out)


def url_search_params(fields: dict[str, str]) -> str:
    """`new URLSearchParams(fields).toString()`: the form body Stripe expects, byte for byte."""
    return "&".join(_form_component(key) + "=" + _form_component(value) for key, value in fields.items())


def _times_100(rupees: Any) -> int | float:
    """`price * 100` (rupees to paise). A missing price (an inherited name, see checkout_item) is NaN."""
    return math.nan if rupees is None else rupees * 100


def _js_slice(text: str, end: int) -> str:
    """text.slice(0, end), counting UTF-16 units as JavaScript does."""
    units = text.encode("utf-16-le", "surrogatepass")[: end * 2]
    return units.decode("utf-16-le", "surrogatepass")


async def stripe_checkout(
    settings: Settings, gateways: Gateways, org_id: str, item: CheckoutItem
) -> dict[str, Any]:
    """A Stripe Checkout session with inline prices, so no products need to exist in the Stripe dashboard.

    The org and the item travel in metadata and come back in the webhook.
    Returns {"provider": "stripe", "id", "url"}; the browser goes to `url`.

    For a code such as "constructor" (an inherited name, PORTING_NOTES.md
    prompt 4a, oddity 1), the item's fields are undefined and the form says so,
    as in TS: unit_amount "NaN", product "PackForge Object", packCode "undefined".
    """
    key = _env(settings.stripe_secret_key)
    if not key:
        raise _not_configured("Stripe (STRIPE_SECRET_KEY)")
    ret = _env(settings.billing_return_url) or DEFAULT_RETURN_URL
    # Insertion order is the order on the wire, as with URLSearchParams.set().
    form = {
        "client_reference_id": org_id,
        "success_url": ret + "?checkout=success",
        "cancel_url": ret + "?checkout=cancelled",
        "line_items[0][quantity]": "1",
        "line_items[0][price_data][currency]": "inr",
    }
    if item["kind"] == "pack":
        pack = item["pack"]
        form["mode"] = "payment"
        form["line_items[0][price_data][unit_amount]"] = js_number_to_string(_times_100(pack.get("inr")))
        form["line_items[0][price_data][product_data][name]"] = "PackForge " + js_string(
            pack.get("name", UNDEFINED)
        )
        form["metadata[orgId]"] = org_id
        form["metadata[packCode]"] = js_string(pack.get("code", UNDEFINED))
    else:
        plan = item["plan"]
        form["mode"] = "subscription"
        form["line_items[0][price_data][unit_amount]"] = js_number_to_string(
            _times_100(plan.get("monthlyInr"))
        )
        form["line_items[0][price_data][recurring][interval]"] = "month"
        form["line_items[0][price_data][product_data][name]"] = "PackForge " + js_string(
            plan.get("name", UNDEFINED)
        )
        form["subscription_data[metadata][orgId]"] = org_id
        form["subscription_data[metadata][planCode]"] = js_string(plan.get("code", UNDEFINED))
    headers = {"authorization": "Bearer " + key, "content-type": "application/x-www-form-urlencoded"}
    session = await _gateway(
        gateways, STRIPE_CHECKOUT_URL, headers, url_search_params(form).encode("ascii"), "Stripe"
    )
    return {"provider": "stripe", "id": _str(session.get("id")), "url": _str(session.get("url"))}


def _razorpay_plan_id(settings: Settings, plan_code: str) -> str:
    """`env("RAZORPAY_PLAN_" + code)`. Only PRO and BUSINESS are paid plans, so only they have a setting."""
    value = {"PRO": settings.razorpay_plan_pro, "BUSINESS": settings.razorpay_plan_business}.get(plan_code)
    return _env(value)


async def razorpay_checkout(
    settings: Settings, gateways: Gateways, org_id: str, item: CheckoutItem
) -> dict[str, Any]:
    """Razorpay: a pack is an order paid through Razorpay Checkout in the browser; a
    plan is a subscription on a plan created in the Razorpay dashboard (RAZORPAY_PLAN_PRO,
    RAZORPAY_PLAN_BUSINESS hold their plan ids).

    Returns {"provider": "razorpay", "keyId", "orderId", "amount", "currency"} for a
    pack, {"provider": "razorpay", "keyId", "subscriptionId", "url"} for a plan.
    """
    key_id, key_secret = _env(settings.razorpay_key_id), _env(settings.razorpay_key_secret)
    if not key_id or not key_secret:
        raise _not_configured("Razorpay (RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET)")
    basic = base64.b64encode(js_utf8(key_id + ":" + key_secret)).decode("ascii")
    headers = {"authorization": "Basic " + basic, "content-type": "application/json"}
    if item["kind"] == "pack":
        pack = item["pack"]
        notes: dict[str, Any] = {"orgId": org_id}
        if "code" in pack:  # JSON.stringify leaves out an undefined packCode
            notes["packCode"] = pack["code"]
        order_body = {
            "amount": _times_100(pack.get("inr")),  # NaN is written as null
            "currency": "INR",
            "receipt": _js_slice(org_id + "-" + str(gateways.now_ms()), 40),
            "notes": notes,
        }
        order = await _gateway(
            gateways, RAZORPAY_ORDERS_URL, headers, js_utf8(js_stringify(order_body)), "Razorpay"
        )
        return {
            "provider": "razorpay",
            "keyId": key_id,
            "orderId": _str(order.get("id")),
            "amount": _num(order.get("amount")),  # NaN (sent as null) when Razorpay gives no number
            "currency": _str(order.get("currency")),
        }
    plan = item["plan"]
    code = js_string(plan.get("code", UNDEFINED))  # "undefined" for an inherited name
    plan_id = _razorpay_plan_id(settings, code)
    if not plan_id:
        raise _not_configured("Razorpay plan for " + code + " (RAZORPAY_PLAN_" + code + ")")
    plan_notes: dict[str, Any] = {"orgId": org_id}
    if "code" in plan:
        plan_notes["planCode"] = plan["code"]
    subscription_body = {"plan_id": plan_id, "total_count": 120, "notes": plan_notes}
    subscription = await _gateway(
        gateways, RAZORPAY_SUBSCRIPTIONS_URL, headers, js_utf8(js_stringify(subscription_body)), "Razorpay"
    )
    return {
        "provider": "razorpay",
        "keyId": key_id,
        "subscriptionId": _str(subscription.get("id")),
        "url": _str(subscription.get("short_url")),
    }
