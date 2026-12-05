"""Payment webhooks and checkout over HTTP, against a real database.

The first three tests port the payments cases of apps/api/test/e2e.test.mjs
("Stripe webhooks: ...", "Razorpay webhooks: ...", "checkout: ..."). The rest
add what the TS suite does not cover: tampered bodies, wrong secrets, expired
and future timestamps, replays under a new event id, concurrent deliveries,
what is recorded for each outcome, header quirks, and the TS bugs that are
kept on purpose (each test named `test_bug_...` pins one; PORTING_NOTES.md,
prompt 9, explains them).

The three ported tests read results through GET /billing, GET /billing/ledger
and GET /audit, as the TS test does. The added tests read the database
directly, because they check stored fields no route returns (the subscription
ref, rejected webhook rows, audit actors in other orgs).

No test reaches Stripe or Razorpay: checkouts go through httpx.MockTransport,
and `no_real_gateway_calls` fails any test that tries the real network. Every
key and secret here is fake.
"""

import asyncio
import hashlib
import hmac
import math
import time
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager
from dataclasses import dataclass, field
from typing import Any

import httpx
import pytest
import sentry_sdk
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import ledger
from app.auth.identity import Identity, ensure_user
from app.db.engine import create_engine
from app.db.locks import advisory_xact_lock
from app.db.models import AuditEvent, LedgerEntry, Org, WebhookEvent
from app.db.session import create_sessionmaker
from app.domain.collab import CREDIT_PACKS
from app.domain.shared.js import js_stringify
from app.main import create_app
from app.services.payments import Gateways, get_gateways
from tests.conftest import ApiFactory
from tests.helpers import UNREACHABLE_ENGINE_URL, client_for, make_settings, who

# Fake secrets, as in the TS test.
STRIPE_SECRET = "whsec_test_e2e"
RAZORPAY_SECRET = "rzp_test_whsecret"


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


@dataclass
class SentryLog:
    exceptions: list[BaseException] = field(default_factory=list)
    messages: list[tuple[str, str | None]] = field(default_factory=list)


@pytest.fixture
def sentry(monkeypatch: pytest.MonkeyPatch) -> SentryLog:
    """Collects what the API reports to Sentry, so reporting is checked without a Sentry account."""
    log = SentryLog()

    def capture_exception(error: BaseException | None = None, **_: Any) -> None:
        assert error is not None
        log.exceptions.append(error)

    def capture_message(message: str, level: str | None = None, **_: Any) -> None:
        log.messages.append((message, level))

    monkeypatch.setattr(sentry_sdk, "capture_exception", capture_exception)
    monkeypatch.setattr(sentry_sdk, "capture_message", capture_message)
    return log


@pytest.fixture
async def db(tables_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(tables_url)
    yield create_sessionmaker(engine)
    await engine.dispose()


# --- signing, as the TS test's helpers do ---


def hmac_hex(secret: str, data: str | bytes) -> str:
    message = data.encode() if isinstance(data, str) else data
    return hmac.new(secret.encode(), message, hashlib.sha256).hexdigest()


def now_sec() -> int:
    return math.floor(time.time())


def stripe_signed(
    event: Any, t: int | None = None, secret: str = STRIPE_SECRET
) -> tuple[bytes, dict[str, str]]:
    raw = js_stringify(event)  # JSON.stringify(event)
    t = now_sec() if t is None else t
    return raw.encode(), {"stripe-signature": f"t={t},v1={hmac_hex(secret, f'{t}.{raw}')}"}


def razorpay_signed(event: Any, event_id: str, secret: str = RAZORPAY_SECRET) -> tuple[bytes, dict[str, str]]:
    raw = js_stringify(event)
    return raw.encode(), {"x-razorpay-signature": hmac_hex(secret, raw), "x-razorpay-event-id": event_id}


async def raw_post(api: httpx.AsyncClient, route: str, headers: Any, raw: bytes) -> httpx.Response:
    """POST exact bytes as application/json (the TS test's rawPost)."""
    if isinstance(headers, dict):
        headers = {"content-type": "application/json", **headers}
    return await api.post(route, content=raw, headers=headers)


def pack_event(event_id: str, org_id: str = "org-pay", **extra: Any) -> dict[str, Any]:
    """A Stripe checkout.session.completed for CREDITS_100, as the TS test's `pack()`."""
    session = {
        "id": "cs_" + event_id, "mode": "payment", "payment_status": "paid", "amount_total": 49900,
        "currency": "inr", "payment_intent": "pi_" + event_id, "client_reference_id": org_id,
        "metadata": {"orgId": org_id, "packCode": "CREDITS_100"}, **extra,
    }  # fmt: skip
    return {"id": event_id, "type": "checkout.session.completed", "data": {"object": session}}


def invoice_event(event_id: str, sub: str, plan_code: str, org_id: str = "org-pay") -> dict[str, Any]:
    details = {"subscription": sub, "metadata": {"orgId": org_id, "planCode": plan_code}}
    invoice = {"id": "in_" + event_id, "parent": {"subscription_details": details}}
    return {"id": event_id, "type": "invoice.paid", "data": {"object": invoice}}


def order_paid(
    org_id: str = "org-rzp", payment_id: str = "pay_1", pack: str = "CREDITS_500"
) -> dict[str, Any]:
    paise = CREDIT_PACKS[pack]["inr"] * 100
    return {
        "event": "order.paid",
        "payload": {
            "payment": {"entity": {"id": payment_id, "amount": paise, "currency": "INR"}},
            "order": {
                "entity": {
                    "id": "order_" + payment_id,
                    "amount_paid": paise,
                    "currency": "INR",
                    "notes": {"orgId": org_id, "packCode": pack},
                }  # fmt: skip
            },
        },
    }


# --- reading results through the routes (the ported TS tests) ---


async def billing_of(api: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, Any]:
    """GET /billing. The first call for an org creates it, with the free plan's 30 credits."""
    res = await api.get("/billing", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


async def ledger_of(api: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    res = await api.get("/billing/ledger", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


async def audit_of(api: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    res = await api.get("/audit", headers=headers)
    assert res.status_code == 200, res.text
    return res.json()


# --- reading results from the database (the added tests) ---


async def first_sight(db: async_sessionmaker[AsyncSession], user_id: str, org_id: str) -> None:
    """Create the org and user as a first request would (what GET /billing does in the ported tests)."""
    await ensure_user(db, Identity(user_id, org_id, "Owner", org_id), sync=False)


async def credits(db: async_sessionmaker[AsyncSession], org_id: str) -> int:
    async with db() as session:
        return await ledger.balance(session, org_id)


async def billing(db: async_sessionmaker[AsyncSession], org_id: str) -> dict[str, Any]:
    """The org's billing fields as stored, including `subscriptionRef`, which GET /billing leaves out."""
    async with db() as session:
        org = await session.get(Org, org_id)
        assert org is not None
        return {
            "planCode": org.plan_code,
            "subscriptionRef": org.subscription_ref,
            "subscriptionProvider": org.subscription_provider,
            "credits": await ledger.balance(session, org_id),
        }


async def ledger_rows(db: async_sessionmaker[AsyncSession], org_id: str) -> list[LedgerEntry]:
    async with db() as session:
        query = select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq)
        return list((await session.execute(query)).scalars())


async def audit_rows(db: async_sessionmaker[AsyncSession], org_id: str) -> list[AuditEvent]:
    async with db() as session:
        query = select(AuditEvent).where(AuditEvent.org_id == org_id).order_by(AuditEvent.seq)
        return list((await session.execute(query)).scalars())


async def webhook_rows(db: async_sessionmaker[AsyncSession]) -> list[WebhookEvent]:
    async with db() as session:
        return list((await session.execute(select(WebhookEvent).order_by(WebhookEvent.seq))).scalars())


def bad_request(message: str) -> dict[str, Any]:
    return {"message": message, "error": "Bad Request", "statusCode": 400}


# ======================================================= ported from e2e.test.mjs ===


async def test_stripe_webhooks_signature_checked_replays_idempotent_credits_and_plan_updated(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession], sentry: SentryLog
) -> None:
    h = who("u-pay", "org-pay")
    # Not configured: refused with 503 and reported to Sentry as a server-side problem.
    async with api_factory() as off_api:
        assert (await billing_of(off_api, h))["credits"] == 30
        off = await raw_post(off_api, "/webhooks/stripe", {}, js_stringify(pack_event("evt_off")).encode())
        assert off.status_code == 503
        assert off.json() == {
            "statusCode": 503,
            "message": "stripe webhooks are not configured (STRIPE_WEBHOOK_SECRET)",
        }
        assert (await off_api.get("/projects")).status_code == 401
    assert [str(error) for error in sentry.exceptions] == [
        "stripe webhooks are not configured (STRIPE_WEBHOOK_SECRET)"
    ], "the 503 reached Sentry; 4xx responses are not reported"

    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        # Unsigned, wrongly signed, tampered and stale payloads are all refused with 400.
        unsigned = await raw_post(api, "/webhooks/stripe", {}, js_stringify(pack_event("evt_1")).encode())
        assert unsigned.status_code == 400
        assert unsigned.json() == bad_request("webhook signature rejected: malformed Stripe-Signature header")
        raw1, sig1 = stripe_signed(pack_event("evt_1"))
        wrong = await raw_post(
            api, "/webhooks/stripe", stripe_signed(pack_event("evt_1"), secret="whsec_wrong")[1], raw1
        )
        assert wrong.status_code == 400
        assert (
            await raw_post(api, "/webhooks/stripe", sig1, raw1.replace(b"49900", b"99900"))
        ).status_code == 400
        stale_raw, stale_sig = stripe_signed(pack_event("evt_1"), t=now_sec() - 600)
        stale = await raw_post(api, "/webhooks/stripe", stale_sig, stale_raw)
        assert stale.status_code == 400
        assert "tolerance" in stale.json()["message"]
        assert (await billing_of(api, h))["credits"] == 30, "nothing applied from refused payloads"

        # Signed: applied once. The same event again is a duplicate and changes nothing.
        ok = await raw_post(api, "/webhooks/stripe", sig1, raw1)
        assert ok.status_code == 200, ok.text
        assert ok.json() == {
            "received": True, "eventId": "evt_1", "outcome": "applied", "planCode": "FREE",
            "credited": 100, "credits": 130,
        }  # fmt: skip
        again = await raw_post(api, "/webhooks/stripe", stripe_signed(pack_event("evt_1"))[1], raw1)
        assert again.status_code == 200
        assert again.json() == {"received": True, "duplicate": True, "eventId": "evt_1"}
        # Two deliveries racing each other still apply once.
        raw_race, sig_race = stripe_signed(pack_event("evt_race"))
        race = await asyncio.gather(
            raw_post(api, "/webhooks/stripe", sig_race, raw_race),
            raw_post(api, "/webhooks/stripe", sig_race, raw_race),
        )
        assert [r.status_code for r in race] == [200, 200]
        assert sum(r.json().get("outcome") == "applied" for r in race) == 1, [r.json() for r in race]
        assert (await billing_of(api, h))["credits"] == 230
        purchases = [e["refId"] for e in await ledger_of(api, h) if e["reason"] == "purchase"]
        assert purchases == ["pi_evt_1", "pi_evt_race"]

        # Signed but wrong: the amount does not match the pack price. Recorded, no credits.
        raw_bad, sig_bad = stripe_signed(pack_event("evt_bad", amount_total=100))
        bad = await raw_post(api, "/webhooks/stripe", sig_bad, raw_bad)
        assert bad.status_code == 200
        assert bad.json() == {
            "received": True, "eventId": "evt_bad", "outcome": "rejected",
            "reason": "paid 100 paise for CREDITS_100, price is 49900",
        }  # fmt: skip
        ghost_event = pack_event("evt_ghost", metadata={"orgId": "org-nobody", "packCode": "CREDITS_100"})
        raw_ghost, sig_ghost = stripe_signed(ghost_event)
        ghost = await raw_post(api, "/webhooks/stripe", sig_ghost, raw_ghost)
        assert ghost.json()["outcome"] == "rejected"
        assert ghost.json()["reason"] == "unknown org org-nobody"

        # Subscriptions: invoice.paid sets the plan and grants its monthly credits.
        raw_inv, sig_inv = stripe_signed(invoice_event("evt_inv1", "sub_1", "PRO"))
        inv = await raw_post(api, "/webhooks/stripe", sig_inv, raw_inv)
        assert inv.json() == {
            "received": True, "eventId": "evt_inv1", "outcome": "applied", "planCode": "PRO",
            "credited": 500, "credits": 730,
        }  # fmt: skip
        bill = await billing_of(api, h)
        assert (bill["planCode"], bill["subscriptionProvider"], bill["credits"]) == ("PRO", "stripe", 730)

        # Deleting some other subscription does not downgrade; deleting the active one does.
        def deleted(event_id: str, sub: str) -> tuple[bytes, dict[str, str]]:
            obj = {"id": sub, "metadata": {"orgId": "org-pay"}}
            return stripe_signed(
                {"id": event_id, "type": "customer.subscription.deleted", "data": {"object": obj}}
            )

        raw_old, sig_old = deleted("evt_del_old", "sub_old")
        old = await raw_post(api, "/webhooks/stripe", sig_old, raw_old)
        assert old.json() == {
            "received": True, "eventId": "evt_del_old", "outcome": "ignored",
            "reason": "subscription sub_old is not the org's active subscription",
        }  # fmt: skip
        assert (await billing_of(api, h))["planCode"] == "PRO"
        raw_del, sig_del = deleted("evt_del", "sub_1")
        gone = await raw_post(api, "/webhooks/stripe", sig_del, raw_del)
        assert gone.json() == {
            "received": True,
            "eventId": "evt_del",
            "outcome": "applied",
            "planCode": "FREE",
        }
        bill = await billing_of(api, h)
        assert (bill["planCode"], bill["subscriptionProvider"]) == ("FREE", None)
        assert bill["credits"] == 730, "credits already paid for are kept"
        assert (await billing(db, "org-pay"))["subscriptionRef"] is None  # not returned by any route

        other_event = {"id": "evt_other", "type": "charge.refunded", "data": {"object": {}}}
        raw_other, sig_other = stripe_signed(other_event)
        other = await raw_post(api, "/webhooks/stripe", sig_other, raw_other)
        assert other.json() == {
            "received": True, "eventId": "evt_other", "outcome": "ignored",
            "reason": "event type not handled",
        }  # fmt: skip
        audit = await audit_of(api, h)
        assert any(a["action"] == "billing.plan_paid" and a["actorId"] == "webhook:stripe" for a in audit)

    assert sentry.messages == [
        ("stripe webhook evt_bad rejected: paid 100 paise for CREDITS_100, price is 49900", "error"),
        ("stripe webhook evt_ghost rejected: unknown org org-nobody", "error"),
    ]


async def test_razorpay_webhooks_signature_checked_replays_idempotent_even_under_a_new_event_id(
    api_factory: ApiFactory,
) -> None:
    h = who("u-rzp", "org-rzp")
    raw, sig = razorpay_signed(order_paid(), "evt_r1")
    async with api_factory() as off_api:
        assert (await billing_of(off_api, h))["credits"] == 30
        off = await raw_post(off_api, "/webhooks/razorpay", sig, raw)
        assert off.status_code == 503
        assert off.json() == {
            "statusCode": 503,
            "message": "razorpay webhooks are not configured (RAZORPAY_WEBHOOK_SECRET)",
        }

    async with api_factory(razorpay_webhook_secret=RAZORPAY_SECRET) as api:
        unsigned = await raw_post(api, "/webhooks/razorpay", {"x-razorpay-event-id": "evt_r1"}, raw)
        assert unsigned.status_code == 400
        assert unsigned.json() == bad_request(
            "webhook signature rejected: missing X-Razorpay-Signature header"
        )
        wrong = razorpay_signed(order_paid(), "evt_r1", "wrong")[1]
        assert (await raw_post(api, "/webhooks/razorpay", wrong, raw)).status_code == 400
        tampered = raw.replace(b"CREDITS_500", b"CREDITS_100")
        assert (await raw_post(api, "/webhooks/razorpay", sig, tampered)).status_code == 400
        no_id = await raw_post(
            api, "/webhooks/razorpay", {"x-razorpay-signature": sig["x-razorpay-signature"]}, raw
        )
        assert no_id.status_code == 400, "event id required"
        assert no_id.json() == bad_request("webhook event has no id")

        ok = await raw_post(api, "/webhooks/razorpay", sig, raw)
        assert ok.status_code == 200, ok.text
        assert ok.json() == {
            "received": True, "eventId": "evt_r1", "outcome": "applied", "planCode": "FREE",
            "credited": 500, "credits": 530,
        }  # fmt: skip
        assert (await raw_post(api, "/webhooks/razorpay", sig, raw)).json()["duplicate"] is True
        # The event id header is not covered by the signature, so a replayed body under a new
        # id must still not pay twice: the payment id is unique too.
        replay = await raw_post(
            api, "/webhooks/razorpay", {**sig, "x-razorpay-event-id": "evt_r1_forged"}, raw
        )
        assert replay.status_code == 200
        assert replay.json() == {"received": True, "duplicate": True, "eventId": "evt_r1_forged"}
        assert (await billing_of(api, h))["credits"] == 530

        charged = {
            "event": "subscription.charged",
            "payload": {
                "subscription": {
                    "entity": {"id": "sub_r1", "notes": {"orgId": "org-rzp", "planCode": "BUSINESS"}}
                },
                "payment": {"entity": {"id": "pay_s1", "amount": 999900, "currency": "INR"}},
            },
        }
        raw_s, sig_s = razorpay_signed(charged, "evt_r2")
        assert (await raw_post(api, "/webhooks/razorpay", sig_s, raw_s)).json()["outcome"] == "applied"
        bill = await billing_of(api, h)
        assert (bill["planCode"], bill["subscriptionProvider"], bill["credits"]) == (
            "BUSINESS",
            "razorpay",
            2530,
        )
        cancelled = {
            "event": "subscription.cancelled",
            "payload": {"subscription": {"entity": {"id": "sub_r1", "notes": {"orgId": "org-rzp"}}}},
        }
        raw_c, sig_c = razorpay_signed(cancelled, "evt_r3")
        assert (await raw_post(api, "/webhooks/razorpay", sig_c, raw_c)).json()["outcome"] == "applied"
        assert (await billing_of(api, h))["planCode"] == "FREE"


async def test_checkout_owner_only_validated_501_without_gateway_keys(
    api: httpx.AsyncClient,
) -> None:
    h = who("u-co", "org-co")
    packs = (await billing_of(api, h))["creditPacks"]
    assert [p["code"] for p in packs] == ["CREDITS_100", "CREDITS_500"]
    editor = await api.post(
        "/billing/checkout",
        headers=who("u-co-ed", "org-co", "Editor"),
        json={"provider": "stripe", "packCode": "CREDITS_100"},
    )
    assert editor.status_code == 403
    assert editor.json() == {
        "message": "only an Owner can buy credits or change the plan",
        "error": "Forbidden",
        "statusCode": 403,
    }
    neither = await api.post("/billing/checkout", headers=h, json={"provider": "stripe"})
    assert neither.status_code == 422
    assert neither.json() == {
        "message": "choose exactly one of packCode or planCode",
        "error": "Unprocessable Entity",
        "statusCode": 422,
    }
    free = await api.post("/billing/checkout", headers=h, json={"provider": "stripe", "planCode": "FREE"})
    assert (free.status_code, free.json()["message"]) == (422, "not a paid plan: FREE")
    paypal = await api.post(
        "/billing/checkout", headers=h, json={"provider": "paypal", "packCode": "CREDITS_100"}
    )
    assert paypal.status_code == 400
    assert paypal.json()["message"] == "validation failed"
    assert [issue["path"] for issue in paypal.json()["issues"]] == ["provider"]
    stripe = await api.post(
        "/billing/checkout", headers=h, json={"provider": "stripe", "packCode": "CREDITS_100"}
    )
    assert stripe.status_code == 501
    assert stripe.json() == {
        "statusCode": 501,
        "message": "Stripe (STRIPE_SECRET_KEY) is not configured; no payment was started",
    }
    razorpay = await api.post(
        "/billing/checkout", headers=h, json={"provider": "razorpay", "planCode": "PRO"}
    )
    assert razorpay.status_code == 501
    assert razorpay.json()["message"] == (
        "Razorpay (RAZORPAY_KEY_ID, RAZORPAY_KEY_SECRET) is not configured; no payment was started"
    )


# ============================================================= signatures over HTTP ===


async def test_tampered_body_wrong_secret_and_bad_timestamps_change_nothing(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession], sentry: SentryLog
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    event = pack_event("evt_1")
    raw, sig = stripe_signed(event)
    no_match = "signature does not match"
    too_far = "signature timestamp outside the 300s tolerance"
    upper = sig["stripe-signature"].upper().replace("T=", "t=").replace("V1=", "v1=")
    # A second can pass between signing here and checking in the route, so "ahead" uses
    # +400 rather than +301 (+301 could become exactly 300 by then and be accepted).
    refusals = {
        "tampered body": (sig, raw.replace(b"CREDITS_100", b"CREDITS_500"), no_match),
        "wrong secret": (stripe_signed(event, secret="whsec_other")[1], raw, no_match),
        "301 s old": (stripe_signed(event, t=now_sec() - 301)[1], raw, too_far),
        "400 s ahead": (stripe_signed(event, t=now_sec() + 400)[1], raw, too_far),
        "10 days old": (stripe_signed(event, t=now_sec() - 864000)[1], raw, too_far),
        "upper-case hex": ({"stripe-signature": upper}, raw, no_match),
        "signature for another body": (stripe_signed(pack_event("evt_2"))[1], raw, no_match),
    }
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        for label, (headers, body, reason) in refusals.items():
            response = await raw_post(api, "/webhooks/stripe", headers, body)
            assert response.status_code == 400, label
            assert response.json() == bad_request("webhook signature rejected: " + reason), label

    rzp_raw, rzp_sig = razorpay_signed(order_paid("org-pay"), "evt_r1")
    rzp_refusals = {
        "tampered body": (rzp_sig, rzp_raw.replace(b"199900", b"199901")),
        "wrong secret": (razorpay_signed(order_paid("org-pay"), "evt_r1", "rzp_other")[1], rzp_raw),
        "upper-case hex": (
            {**rzp_sig, "x-razorpay-signature": rzp_sig["x-razorpay-signature"].upper()},
            rzp_raw,
        ),
        "Stripe's scheme": (
            {**rzp_sig, "x-razorpay-signature": "v1=" + rzp_sig["x-razorpay-signature"]},
            rzp_raw,
        ),
    }
    async with api_factory(razorpay_webhook_secret=RAZORPAY_SECRET) as api:
        for label, (headers, body) in rzp_refusals.items():
            response = await raw_post(api, "/webhooks/razorpay", headers, body)
            assert response.json() == bad_request("webhook signature rejected: signature does not match"), (
                label
            )
        # A Stripe secret is not a Razorpay secret: each route checks only its own.
        stripe_style = await raw_post(api, "/webhooks/stripe", sig, raw)
        assert stripe_style.status_code == 503

    assert await webhook_rows(db) == [], "refused deliveries are not recorded"
    assert await credits(db, "org-pay") == 30
    assert sentry.messages == []
    assert [str(e) for e in sentry.exceptions] == [
        "stripe webhooks are not configured (STRIPE_WEBHOOK_SECRET)"
    ]


async def test_signature_is_checked_before_the_body_is_read(api_factory: ApiFactory) -> None:
    async with api_factory(
        stripe_webhook_secret=STRIPE_SECRET, razorpay_webhook_secret=RAZORPAY_SECRET
    ) as api:
        # A body that is valid JSON but not an event, unsigned: the signature is refused first.
        response = await raw_post(api, "/webhooks/stripe", {}, b"[1, 2, 3]")
        assert response.json() == bad_request("webhook signature rejected: malformed Stripe-Signature header")
        # Correctly signed, but no event id: only now is the body looked at.
        raw, sig = stripe_signed({"type": "checkout.session.completed"})
        assert (await raw_post(api, "/webhooks/stripe", sig, raw)).json() == bad_request(
            "webhook event has no id"
        )


async def test_a_replay_under_a_new_event_id_never_pays_twice(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    async with api_factory(
        stripe_webhook_secret=STRIPE_SECRET, razorpay_webhook_secret=RAZORPAY_SECRET
    ) as api:
        # Razorpay: the event id header is not signed, so anyone holding one delivery can resend it.
        raw, sig = razorpay_signed(order_paid("org-pay", "pay_x", "CREDITS_100"), "evt_a")
        assert (await raw_post(api, "/webhooks/razorpay", sig, raw)).json()["outcome"] == "applied"
        for forged in ("evt_b", "evt_a ", "EVT_A", "evt_a, evt_c"):
            replay = await raw_post(api, "/webhooks/razorpay", {**sig, "x-razorpay-event-id": forged}, raw)
            assert replay.json() == {"received": True, "duplicate": True, "eventId": forged}
        # Stripe: a second signed event (new id) for the same payment intent is a duplicate too.
        first = pack_event("evt_s1")
        second = pack_event("evt_s2", payment_intent="pi_evt_s1")
        for event, outcome in ((first, "applied"), (second, None)):
            raw_s, sig_s = stripe_signed(event)
            response = (await raw_post(api, "/webhooks/stripe", sig_s, raw_s)).json()
            assert response.get("outcome") == outcome
        assert response == {"received": True, "duplicate": True, "eventId": "evt_s2"}
        # The same payment id under the other gateway is a different payment (the key is per provider).
        raw_other, sig_other = stripe_signed(pack_event("evt_s3", payment_intent="pay_x"))
        assert (await raw_post(api, "/webhooks/stripe", sig_other, raw_other)).json()["outcome"] == "applied"
    assert await credits(db, "org-pay") == 30 + 100 + 100 + 100
    assert [(r.provider, r.event_id, r.payment_ref) for r in await webhook_rows(db)] == [
        ("razorpay", "evt_a", "pay_x"),
        ("stripe", "evt_s1", "pi_evt_s1"),
        ("stripe", "evt_s3", "pay_x"),
    ]


# ===================================================================== concurrency ===


async def test_concurrent_deliveries_of_one_event_apply_exactly_once(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    async with api_factory(
        stripe_webhook_secret=STRIPE_SECRET, razorpay_webhook_secret=RAZORPAY_SECRET
    ) as api:
        raw, sig = stripe_signed(pack_event("evt_burst"))
        stripe_burst = await asyncio.gather(*(raw_post(api, "/webhooks/stripe", sig, raw) for _ in range(8)))
        rzp_raw, rzp_sig = razorpay_signed(order_paid("org-pay", "pay_burst", "CREDITS_100"), "evt_rb")
        # Half of them with a forged event id, which only the payment id's unique key catches.
        rzp_burst = await asyncio.gather(
            *(
                raw_post(
                    api,
                    "/webhooks/razorpay",
                    {**rzp_sig, "x-razorpay-event-id": f"evt_rb{n % 2 or ''}"},
                    rzp_raw,
                )
                for n in range(8)
            )
        )
    for burst in (stripe_burst, rzp_burst):
        assert {r.status_code for r in burst} == {200}
        outcomes = [r.json().get("outcome", "duplicate") for r in burst]
        assert sorted(outcomes) == ["applied"] + ["duplicate"] * 7, outcomes
    purchases = [(r.credit, r.ref_id) for r in await ledger_rows(db, "org-pay") if r.reason == "purchase"]
    assert sorted(purchases) == [(100, "pay_burst"), (100, "pi_evt_burst")]
    assert await credits(db, "org-pay") == 230
    assert len(await webhook_rows(db)) == 2
    assert len([a for a in await audit_rows(db, "org-pay") if a.action == "billing.credit_pack"]) == 2


async def test_concurrent_different_payments_for_one_org_all_apply_in_order(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        signed = [stripe_signed(pack_event(f"evt_{n}")) for n in range(6)]
        responses = await asyncio.gather(
            *(raw_post(api, "/webhooks/stripe", sig, raw) for raw, sig in signed)
        )
    assert sorted(r.json()["credits"] for r in responses) == [130, 230, 330, 430, 530, 630]
    rows = await ledger_rows(db, "org-pay")
    # The ledger stays one consistent chain: each balance is the previous one plus the credit.
    for previous, row in zip(rows, rows[1:], strict=False):
        assert row.balance_after == previous.balance_after + row.credit - row.debit
    assert rows[-1].balance_after == 630


async def test_webhooks_wait_for_the_per_org_billing_lock(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    """A delivery takes the advisory lock "billing:<orgId>" before reading the org, so two
    payments for one org never both read it before either writes (the unique keys alone
    would stop a double grant, but not, say, a plan_paid and a plan_ended racing). Other
    orgs are not held up."""
    await first_sight(db, "u-pay", "org-pay")
    await first_sight(db, "u-other", "org-other")
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        raw, sig = stripe_signed(pack_event("evt_locked"))
        other_raw, other_sig = stripe_signed(pack_event("evt_free", "org-other"))
        async with db() as holder, holder.begin():
            await advisory_xact_lock(holder, "billing:org-pay")
            waiting = asyncio.create_task(raw_post(api, "/webhooks/stripe", sig, raw))
            other = await asyncio.wait_for(raw_post(api, "/webhooks/stripe", other_sig, other_raw), 10)
            assert other.json()["outcome"] == "applied", "another org's payment does not wait"
            await asyncio.sleep(0.3)
            assert not waiting.done(), "the delivery must wait for the org's billing lock"
            assert await credits(db, "org-pay") == 30
        # The holder's transaction ended, releasing the lock: the delivery goes through.
        response = await asyncio.wait_for(waiting, 10)
    assert response.json()["outcome"] == "applied"
    assert await credits(db, "org-pay") == 130


# ======================================================== what is recorded, and replies ===


async def test_every_outcome_is_recorded_and_its_replay_is_a_duplicate(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession], sentry: SentryLog
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    events = {
        "ignored before any org": {"id": "evt_ign", "type": "charge.refunded", "data": {"object": {}}},
        "rejected without org": pack_event("evt_noorg", metadata={}, client_reference_id=""),
        "rejected, amount missing": pack_event("evt_noamount", amount_total="49900"),
        "ignored by the org": {
            "id": "evt_del",
            "type": "customer.subscription.deleted",
            "data": {"object": {"id": "sub_x", "metadata": {"orgId": "org-pay"}}},
        },  # fmt: skip
        "applied": pack_event("evt_ok"),
    }
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        first = {}
        for label, event in events.items():
            raw, sig = stripe_signed(event)
            first[label] = (await raw_post(api, "/webhooks/stripe", sig, raw)).json()
            replay = await raw_post(api, "/webhooks/stripe", sig, raw)
            assert replay.json() == {"received": True, "duplicate": True, "eventId": event["id"]}, label
    assert first["rejected, amount missing"]["reason"] == "paid NaN paise for CREDITS_100, price is 49900"
    assert first["rejected without org"]["reason"] == "event carries no orgId"
    rows = {row.event_id: row for row in await webhook_rows(db)}
    assert len(rows) == 5
    summary = {
        event_id: (row.provider, row.type, row.org_id, row.payment_ref, row.outcome)
        for event_id, row in rows.items()
    }
    assert summary == {
        "evt_ign": ("stripe", "charge.refunded", None, None, "ignored"),
        "evt_noorg": ("stripe", "checkout.session.completed", None, None, "rejected"),
        "evt_noamount": ("stripe", "checkout.session.completed", "org-pay", None, "rejected"),
        "evt_del": ("stripe", "customer.subscription.deleted", "org-pay", None, "ignored"),
        "evt_ok": ("stripe", "checkout.session.completed", "org-pay", "pi_evt_ok", "applied"),
    }
    assert rows["evt_ign"].detail == {"reason": "event type not handled"}
    assert rows["evt_noamount"].detail == {
        "reason": "paid NaN paise for CREDITS_100, price is 49900",
        # NaN is stored as null (JSON.parse(JSON.stringify(...)) in TS).
        "event": {
            "kind": "credit_pack", "orgId": "org-pay", "packCode": "CREDITS_100", "amountPaise": None,
            "currency": "inr", "paymentRef": "pi_evt_noamount",
        },
    }  # fmt: skip
    assert rows["evt_del"].detail == {"reason": "subscription sub_x is not the org's active subscription"}
    assert rows["evt_ok"].detail == {
        "effect": {
            "planCode": "FREE",
            "subscriptionRef": None,
            "grant": {"reason": "purchase", "amount": 100, "refId": "pi_evt_ok"},
        }
    }
    audit = [
        (a.org_id, a.actor_id, a.action, a.entity_type, a.entity_id, a.data)
        for a in await audit_rows(db, "org-pay")
    ]
    assert audit == [
        (
            "org-pay", "webhook:stripe", "billing.credit_pack", "Org", "org-pay",
            {
                "eventId": "evt_ok", "type": "checkout.session.completed", "planCode": "FREE",
                "grant": {"reason": "purchase", "amount": 100, "refId": "pi_evt_ok"},
            },
        )
    ]  # fmt: skip
    assert await credits(db, "org-pay") == 130
    # TS oddity kept: a rejection is reported to Sentry before its row is written, so each
    # replay of a rejected event is reported again before it turns out to be a duplicate.
    assert sentry.messages == [
        ("stripe webhook evt_noorg rejected: event carries no orgId", "error"),
        ("stripe webhook evt_noorg rejected: event carries no orgId", "error"),
        ("stripe webhook evt_noamount rejected: paid NaN paise for CREDITS_100, price is 49900", "error"),
        ("stripe webhook evt_noamount rejected: paid NaN paise for CREDITS_100, price is 49900", "error"),
    ]
    assert sentry.exceptions == []


async def test_plan_ended_audit_has_a_null_grant(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    await first_sight(db, "u-rzp", "org-rzp")
    charged = {
        "event": "subscription.charged",
        "payload": {
            "subscription": {"entity": {"id": "sub_9", "notes": {"orgId": "org-rzp", "planCode": "PRO"}}},
            "payment": {"entity": {"id": "pay_9"}},
        },
    }
    halted = {
        "event": "subscription.halted",
        "payload": {"subscription": {"entity": {"id": "sub_9", "notes": {"orgId": "org-rzp"}}}},
    }
    async with api_factory(razorpay_webhook_secret=RAZORPAY_SECRET) as api:
        for event, event_id in ((charged, "evt_c"), (halted, "evt_h")):
            raw, sig = razorpay_signed(event, event_id)
            assert (await raw_post(api, "/webhooks/razorpay", sig, raw)).json()["outcome"] == "applied"
    audit = [(a.actor_id, a.action, a.data) for a in await audit_rows(db, "org-rzp")]
    assert audit == [
        (
            "webhook:razorpay", "billing.plan_paid",
            {"eventId": "evt_c", "type": "subscription.charged", "planCode": "PRO",
             "grant": {"reason": "subscription_grant", "amount": 500, "refId": "pay_9"}},
        ),
        (
            "webhook:razorpay", "billing.plan_ended",
            {"eventId": "evt_h", "type": "subscription.halted", "planCode": "FREE", "grant": None},
        ),
    ]  # fmt: skip


async def test_credit_pack_keeps_the_current_plan(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        raw, sig = stripe_signed(invoice_event("evt_i", "sub_1", "BUSINESS"))
        assert (await raw_post(api, "/webhooks/stripe", sig, raw)).json()["planCode"] == "BUSINESS"
        raw, sig = stripe_signed(pack_event("evt_p"))
        assert (await raw_post(api, "/webhooks/stripe", sig, raw)).json() == {
            "received": True, "eventId": "evt_p", "outcome": "applied", "planCode": "BUSINESS",
            "credited": 100, "credits": 2130,
        }  # fmt: skip
        # A renewal of the same subscription grants again without touching the org.
        raw, sig = stripe_signed(invoice_event("evt_i2", "sub_1", "BUSINESS"))
        assert (await raw_post(api, "/webhooks/stripe", sig, raw)).json()["credits"] == 4130
    assert (await billing(db, "org-pay"))["subscriptionRef"] == "sub_1"


# ================================================================ request handling ===


async def test_webhooks_are_public(api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]) -> None:
    await first_sight(db, "u-pay", "org-pay")
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        raw, sig = stripe_signed(pack_event("evt_pub"))
        # No credentials at all, or nonsense ones: the signature is what counts.
        assert (await raw_post(api, "/webhooks/stripe", sig, raw)).json()["outcome"] == "applied"
        raw, sig = stripe_signed(pack_event("evt_pub2"))
        nonsense = {**sig, "x-user-id": "?", "authorization": "Bearer nope"}
        assert (await raw_post(api, "/webhooks/stripe", nonsense, raw)).json()["outcome"] == "applied"


async def test_webhook_request_checks_in_order(api_factory: ApiFactory) -> None:
    raw, sig = stripe_signed(pack_event("evt_1"))
    async with api_factory() as off_api:
        # The secret is checked first, even before the body.
        assert (await raw_post(off_api, "/webhooks/stripe", {}, b"")).status_code == 503
    async with api_factory(
        stripe_webhook_secret=STRIPE_SECRET, razorpay_webhook_secret=RAZORPAY_SECRET
    ) as api:
        assert (await raw_post(api, "/webhooks/stripe", sig, b"")).json() == bad_request("empty webhook body")
        # Not sent as JSON: Express keeps no raw body for it, so it counts as empty.
        as_text = await api.post(
            "/webhooks/stripe", content=raw, headers={**sig, "content-type": "text/plain"}
        )
        assert as_text.json() == bad_request("empty webhook body")
        no_type = await api.post("/webhooks/stripe", content=raw, headers=sig)
        assert no_type.json() == bad_request("empty webhook body")
        # Differs from TS on purpose: Express also keeps the raw body of a form-encoded request,
        # so TS would verify and apply this signed JSON event. PORTING_NOTES.md, prompt 9.
        as_form = await api.post(
            "/webhooks/stripe",
            content=raw,
            headers={**sig, "content-type": "application/x-www-form-urlencoded"},
        )
        assert as_form.json() == bad_request("empty webhook body")
        # Not JSON at all: Express's JSON parser answers before the route (shape A, its own message).
        broken = await raw_post(api, "/webhooks/stripe", sig, b'{"id": ')
        assert broken.status_code == 400
        assert broken.json()["error"] == "Bad Request"
        # Signed, valid for Express (it drops a byte-order mark), but JSON.parse in the route refuses it.
        bom = b"\xef\xbb\xbf" + raw
        t = now_sec()
        bom_sig = {"stripe-signature": f"t={t},v1={hmac_hex(STRIPE_SECRET, f'{t}.'.encode() + bom)}"}
        assert (await raw_post(api, "/webhooks/stripe", bom_sig, bom)).json() == bad_request(
            "webhook body is not JSON"
        )
        # application/json with parameters still counts as JSON.
        with_charset = await api.post(
            "/webhooks/stripe",
            content=raw,
            headers={**sig, "content-type": "Application/JSON; charset=utf-8"},
        )
        assert with_charset.json()["outcome"] == "rejected"  # signed and read; org-pay does not exist here
        # Razorpay: signature present but empty, then no event id.
        rzp_raw, rzp_sig = razorpay_signed(order_paid(), "")
        empty_sig = await raw_post(api, "/webhooks/razorpay", {"x-razorpay-signature": ""}, rzp_raw)
        assert empty_sig.json() == bad_request(
            "webhook signature rejected: missing X-Razorpay-Signature header"
        )
        assert (await raw_post(api, "/webhooks/razorpay", rzp_sig, rzp_raw)).json() == bad_request(
            "webhook event has no id"
        )


async def test_signature_headers_are_read_as_node_reads_them(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    async with api_factory(
        stripe_webhook_secret=STRIPE_SECRET, razorpay_webhook_secret=RAZORPAY_SECRET
    ) as api:
        # Two Stripe-Signature headers: Node joins them with ", ", and any v1 may match.
        raw, sig = stripe_signed(pack_event("evt_two"))
        two = [
            ("content-type", "application/json"),
            ("stripe-signature", f"t={now_sec()},v1={'0' * 64}"),
            ("stripe-signature", sig["stripe-signature"]),
        ]
        assert (await raw_post(api, "/webhooks/stripe", two, raw)).json()["outcome"] == "applied"
        # Header bytes are Latin-1; a no-break space (0xA0) around a part is trimmed,
        # as JavaScript's trim does.
        raw, sig = stripe_signed(pack_event("evt_nbsp"))
        t_part, v_part = sig["stripe-signature"].split(",")
        spaced = b"\xa0" + t_part.encode() + b" ,\t" + v_part.encode() + b"\xa0"
        headers = [(b"content-type", b"application/json"), (b"stripe-signature", spaced)]
        assert (await raw_post(api, "/webhooks/stripe", headers, raw)).json()["outcome"] == "applied"
        # Two Razorpay signatures joined are no longer a valid signature.
        rzp_raw, rzp_sig = razorpay_signed(order_paid("org-pay", "pay_2"), "evt_r")
        doubled = [
            ("content-type", "application/json"),
            ("x-razorpay-signature", rzp_sig["x-razorpay-signature"]),
            ("x-razorpay-signature", rzp_sig["x-razorpay-signature"]),
            ("x-razorpay-event-id", "evt_r"),
        ]
        refused = await raw_post(api, "/webhooks/razorpay", doubled, rzp_raw)
        assert refused.json() == bad_request("webhook signature rejected: signature does not match")
        # Two event ids are joined too, and used as they are (not trimmed).
        two_ids = [
            ("content-type", "application/json"),
            ("x-razorpay-signature", rzp_sig["x-razorpay-signature"]),
            ("x-razorpay-event-id", "evt_a"),
            ("x-razorpay-event-id", "evt_b"),
        ]
        assert (await raw_post(api, "/webhooks/razorpay", two_ids, rzp_raw)).json()[
            "eventId"
        ] == "evt_a, evt_b"


async def test_a_number_over_4300_digits_is_read_as_infinity(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession], sentry: SentryLog
) -> None:
    """Python will not turn more than 4,300 digits into an int; JavaScript reads such a number as
    Infinity. The shared JSON middleware (app/middleware.py) and js_json_parse both read it as
    JavaScript does, so the signed event is applied, as in TS (it once answered 500 here)."""
    await first_sight(db, "u-pay", "org-pay")
    raw = js_stringify(pack_event("evt_big"))[:-1].encode() + b',"padding":' + b"1" * 5000 + b"}"
    t = now_sec()
    header = {"stripe-signature": f"t={t},v1={hmac_hex(STRIPE_SECRET, f'{t}.'.encode() + raw)}"}
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        response = await raw_post(api, "/webhooks/stripe", header, raw)
    assert response.status_code == 200, response.text
    assert response.json()["outcome"] == "applied"
    assert await credits(db, "org-pay") == 130
    assert sentry.exceptions == []


# ================================================================ TS bugs, pinned ===


async def test_bug_an_empty_payment_ref_makes_later_unrelated_events_duplicates(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    """A Razorpay subscription.charged without a payment entity has paymentRef "".
    TS stores "" (not null) in WebhookEvent.paymentRef, so the unique key
    (provider, paymentRef) then swallows every later such event, for any org."""
    await first_sight(db, "u-a", "org-a")
    await first_sight(db, "u-b", "org-b")

    def charged(org_id: str, sub: str) -> dict[str, Any]:
        entity = {"id": sub, "notes": {"orgId": org_id, "planCode": "PRO"}}
        return {"event": "subscription.charged", "payload": {"subscription": {"entity": entity}}}

    async with api_factory(razorpay_webhook_secret=RAZORPAY_SECRET) as api:
        raw, sig = razorpay_signed(charged("org-a", "sub_a"), "evt_a")
        assert (await raw_post(api, "/webhooks/razorpay", sig, raw)).json()["outcome"] == "applied"
        raw, sig = razorpay_signed(charged("org-b", "sub_b"), "evt_b")
        assert (await raw_post(api, "/webhooks/razorpay", sig, raw)).json() == {
            "received": True, "duplicate": True, "eventId": "evt_b",
        }  # fmt: skip
    assert (await billing(db, "org-a"))["planCode"] == "PRO"
    assert (await billing(db, "org-b"))["planCode"] == "FREE", "org-b paid but was not upgraded"
    assert [row.payment_ref for row in await webhook_rows(db)] == [""]
    # The ledger itself drops the empty ref id (grantCredits only keeps a non-empty one).
    assert [row.ref_id for row in await ledger_rows(db, "org-a")] == [None, None]


async def test_bug_an_inherited_plan_name_answers_500_and_keeps_nothing(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession], sentry: SentryLog
) -> None:
    """planCode "toString" passes checkoutItem in JavaScript (PORTING_NOTES.md, prompt 4a,
    oddity 1). The grant then has no amount; TS fails on the ledger insert, answers
    500 and rolls back, so the event is never recorded and every retry fails again."""
    await first_sight(db, "u-pay", "org-pay")
    raw, sig = stripe_signed(invoice_event("evt_proto", "sub_p", "toString"))
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        for _ in range(2):
            response = await raw_post(api, "/webhooks/stripe", sig, raw)
            assert response.status_code == 500
            assert response.json() == {"statusCode": 500, "message": "Internal server error"}
    assert await webhook_rows(db) == []
    assert await billing(db, "org-pay") == {
        "planCode": "FREE", "subscriptionRef": None, "subscriptionProvider": None, "credits": 30,
    }  # fmt: skip
    assert len(sentry.exceptions) == 2


async def test_inherited_or_empty_codes_in_signed_events_are_rejected(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    await first_sight(db, "u-pay", "org-pay")
    cases = {
        "evt_ctor": (
            pack_event("evt_ctor", metadata={"orgId": "org-pay", "packCode": "constructor"}),
            "paid 49900 paise for undefined, price is NaN",
        ),
        "evt_nopack": (
            pack_event("evt_nopack", metadata={"orgId": "org-pay"}),
            "choose exactly one of packCode or planCode",
        ),
        "evt_noplan": (
            invoice_event("evt_noplan", "sub_1", ""),
            "choose exactly one of packCode or planCode",
        ),
        "evt_free": (invoice_event("evt_free", "sub_1", "FREE"), "not a paid plan: FREE"),
        "evt_usd": (pack_event("evt_usd", currency="usd"), "credit packs are sold in INR, got usd"),
    }
    async with api_factory(stripe_webhook_secret=STRIPE_SECRET) as api:
        for event_id, (event, reason) in cases.items():
            raw, sig = stripe_signed(event)
            assert (await raw_post(api, "/webhooks/stripe", sig, raw)).json() == {
                "received": True, "eventId": event_id, "outcome": "rejected", "reason": reason,
            }  # fmt: skip
    assert await credits(db, "org-pay") == 30


async def test_bug_a_subscription_without_an_id_is_stored_as_an_empty_ref(
    api_factory: ApiFactory, db: async_sessionmaker[AsyncSession]
) -> None:
    """subscription.charged with no subscription id: the org gets subscriptionRef ""
    and, since "" is falsy, subscriptionProvider null."""
    await first_sight(db, "u-rzp", "org-rzp")
    event = {
        "event": "subscription.charged",
        "payload": {
            "subscription": {"entity": {"notes": {"orgId": "org-rzp", "planCode": "PRO"}}},
            "payment": {"entity": {"id": "pay_noid"}},
        },
    }
    async with api_factory(razorpay_webhook_secret=RAZORPAY_SECRET) as api:
        raw, sig = razorpay_signed(event, "evt_noid")
        assert (await raw_post(api, "/webhooks/razorpay", sig, raw)).json()["outcome"] == "applied"
    bill = await billing(db, "org-rzp")
    assert (bill["planCode"], bill["subscriptionRef"], bill["subscriptionProvider"]) == ("PRO", "", None)


# ======================================================================== checkout ===


@asynccontextmanager
async def checkout_api(
    tables_url: str, handler: Any, **settings: Any
) -> AsyncIterator[tuple[httpx.AsyncClient, list[httpx.Request]]]:
    """The full app (as `api_factory` builds it) with the gateways answered by `handler`."""
    sent: list[httpx.Request] = []

    def record(request: httpx.Request) -> httpx.Response:
        sent.append(request)
        return handler(request)

    values = {
        "database_url": tables_url, "auth_mode": "dev-headers", "admin_user_ids": "admin1",
        "engine_bridge_url": UNREACHABLE_ENGINE_URL, **settings,
    }  # fmt: skip
    app = create_app(make_settings(**values))
    app.dependency_overrides[get_gateways] = lambda: Gateways(
        transport=httpx.MockTransport(record), now_ms=lambda: 1764927000123
    )
    async with client_for(app) as client:
        yield client, sent


def stripe_ok(request: httpx.Request) -> httpx.Response:
    return httpx.Response(200, json={"id": "cs_test_1", "url": "https://checkout.stripe.com/c/pay/cs_test_1"})


async def test_checkout_stripe_pack_and_plan(tables_url: str) -> None:
    async with checkout_api(tables_url, stripe_ok, stripe_secret_key="sk_test_fake") as (api, sent):
        owner = who("u-own", "org-shop")
        pack = await api.post(
            "/billing/checkout", headers=owner, json={"provider": "stripe", "packCode": "CREDITS_500"}
        )
        assert pack.status_code == 200
        assert pack.json() == {
            "provider": "stripe",
            "id": "cs_test_1",
            "url": "https://checkout.stripe.com/c/pay/cs_test_1",
        }
        plan = await api.post(
            "/billing/checkout", headers=owner, json={"provider": "stripe", "planCode": "PRO"}
        )
        assert plan.status_code == 200
    first, second = sent
    assert str(first.url) == "https://api.stripe.com/v1/checkout/sessions"
    assert first.headers["authorization"] == "Bearer sk_test_fake"
    form = dict(pair.split("=") for pair in first.content.decode().split("&"))
    assert form["client_reference_id"] == "org-shop"
    assert form["metadata%5BorgId%5D"] == "org-shop"  # the caller's org, never one from the request
    assert form["metadata%5BpackCode%5D"] == "CREDITS_500"
    assert form["line_items%5B0%5D%5Bprice_data%5D%5Bunit_amount%5D"] == "199900"
    plan_form = dict(pair.split("=") for pair in second.content.decode().split("&"))
    assert plan_form["mode"] == "subscription"
    assert plan_form["subscription_data%5Bmetadata%5D%5BplanCode%5D"] == "PRO"


async def test_checkout_razorpay_order_and_subscription(tables_url: str) -> None:
    def razorpay(request: httpx.Request) -> httpx.Response:
        if request.url.path == "/v1/orders":
            return httpx.Response(200, json={"id": "order_9", "amount": 49900, "currency": "INR"})
        return httpx.Response(200, json={"id": "sub_9", "short_url": "https://rzp.io/i/x"})

    settings = {
        "razorpay_key_id": "rzp_test_fake", "razorpay_key_secret": "rzp_secret_fake",
        "razorpay_plan_business": "plan_biz_fake",
    }  # fmt: skip
    async with checkout_api(tables_url, razorpay, **settings) as (api, sent):
        owner = who("u-own", "org-shop")
        order = await api.post(
            "/billing/checkout", headers=owner, json={"provider": "razorpay", "packCode": "CREDITS_100"}
        )
        assert order.json() == {
            "provider": "razorpay", "keyId": "rzp_test_fake", "orderId": "order_9", "amount": 49900,
            "currency": "INR",
        }  # fmt: skip
        sub = await api.post(
            "/billing/checkout", headers=owner, json={"provider": "razorpay", "planCode": "BUSINESS"}
        )
        assert sub.json() == {
            "provider": "razorpay", "keyId": "rzp_test_fake", "subscriptionId": "sub_9", "url": "https://rzp.io/i/x",
        }  # fmt: skip
        pro = await api.post(
            "/billing/checkout", headers=owner, json={"provider": "razorpay", "planCode": "PRO"}
        )
        assert pro.status_code == 501
        assert (
            pro.json()["message"]
            == "Razorpay plan for PRO (RAZORPAY_PLAN_PRO) is not configured; no payment was started"
        )
    assert [request.content for request in sent] == [
        b'{"amount":49900,"currency":"INR","receipt":"org-shop-1764927000123","notes":{"orgId":"org-shop","packCode":"CREDITS_100"}}',
        b'{"plan_id":"plan_biz_fake","total_count":120,"notes":{"orgId":"org-shop","planCode":"BUSINESS"}}',
    ]


async def test_checkout_gateway_failures_are_502_and_reported(tables_url: str, sentry: SentryLog) -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(
            400, json={"error": {"message": "No such price", "type": "invalid_request_error"}}
        )

    async with checkout_api(tables_url, refuse, stripe_secret_key="sk_test_fake") as (api, _):
        response = await api.post(
            "/billing/checkout", headers=who("u", "org"), json={"provider": "stripe", "planCode": "PRO"}
        )
    assert response.status_code == 502
    assert response.json() == {
        "statusCode": 502,
        "message": "Stripe refused the checkout (HTTP 400): No such price",
    }
    assert [str(e) for e in sentry.exceptions] == ["Stripe refused the checkout (HTTP 400): No such price"]

    def down(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    async with checkout_api(tables_url, down, stripe_secret_key="sk_test_fake") as (api, _):
        response = await api.post(
            "/billing/checkout", headers=who("u", "org"), json={"provider": "stripe", "planCode": "PRO"}
        )
    assert response.json() == {"statusCode": 502, "message": "Stripe unreachable: fetch failed"}


async def test_checkout_order_of_checks(tables_url: str) -> None:
    async with checkout_api(tables_url, stripe_ok, stripe_secret_key="sk_test_fake") as (api, sent):
        good = {"provider": "stripe", "packCode": "CREDITS_100"}
        # 401 before 400: no credentials and a bad body.
        assert (await api.post("/billing/checkout", json={"provider": 1})).status_code == 401
        viewer, editor = who("u-v", "org-r", "Viewer"), who("u-e", "org-r", "Editor")
        # 400 before 403: a non-Owner with a bad body.
        assert (await api.post("/billing/checkout", headers=editor, json={})).status_code == 400
        # 403 before 422: a non-Owner asking for an unknown pack.
        unknown = {"provider": "stripe", "packCode": "CREDITS_9"}
        assert (await api.post("/billing/checkout", headers=viewer, json=unknown)).status_code == 403
        assert (await api.post("/billing/checkout", headers=editor, json=good)).status_code == 403
        owner = who("u-o", "org-o")
        refused = {
            "empty packCode": ({"provider": "stripe", "packCode": ""}, 400),  # .min(1)
            "null packCode": ({"provider": "stripe", "packCode": None}, 400),  # .optional() refuses null
            "number planCode": ({"provider": "stripe", "planCode": 5}, 400),
            "provider missing": ({"packCode": "CREDITS_100"}, 400),
            "provider upper-case": ({"provider": "Stripe", "packCode": "CREDITS_100"}, 400),
            "both codes": ({"provider": "stripe", "packCode": "CREDITS_100", "planCode": "PRO"}, 422),
            "unknown pack": (unknown, 422),
            "unknown plan": ({"provider": "stripe", "planCode": "ENTERPRISE"}, 422),
        }
        for label, (body, status) in refused.items():
            assert (await api.post("/billing/checkout", headers=owner, json=body)).status_code == status, (
                label
            )
        unknown_pack = await api.post("/billing/checkout", headers=owner, json=unknown)
        assert unknown_pack.json()["message"] == "unknown credit pack: CREDITS_9"
        # Unknown fields are dropped, as zod does.
        extra = await api.post(
            "/billing/checkout", headers=owner, json={**good, "orgId": "someone-else", "amount": 1}
        )
        assert extra.status_code == 200
    assert len(sent) == 1, "nothing reaches the gateway until every check has passed"
    assert b"someone-else" not in sent[0].content


async def test_bug_an_inherited_pack_name_reaches_the_gateway(tables_url: str) -> None:
    """packCode "constructor" passes checkoutItem in JavaScript, so TS asks Stripe for a
    price of NaN (Stripe refuses). Kept as-is; see PORTING_NOTES.md, prompt 4a, oddity 1."""

    def refuse(request: httpx.Request) -> httpx.Response:
        return httpx.Response(400, json={"error": {"message": "Invalid integer: NaN"}})

    async with checkout_api(tables_url, refuse, stripe_secret_key="sk_test_fake") as (api, sent):
        body = {"provider": "stripe", "packCode": "constructor"}
        response = await api.post("/billing/checkout", headers=who("u", "org"), json=body)
    assert response.json() == {
        "statusCode": 502,
        "message": "Stripe refused the checkout (HTTP 400): Invalid integer: NaN",
    }
    form = sent[0].content.decode()
    assert "unit_amount%5D=NaN" in form
    assert "product_data%5D%5Bname%5D=PackForge+Object" in form
    assert "metadata%5BpackCode%5D=undefined" in form
