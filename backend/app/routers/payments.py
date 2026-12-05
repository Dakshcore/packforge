"""Payment webhooks and checkout (apps/api/src/payments.controller.ts).

    POST /webhooks/stripe     public: the gateway's signature is the authentication
    POST /webhooks/razorpay   public, likewise
    POST /billing/checkout    Owner only: starts a payment, never grants anything itself

Credits and plans change only when a gateway's signed webhook arrives. Every
verified event is recorded once in WebhookEvent; a replay answers 200
{"received": true, "duplicate": true, "eventId"}.

How a payment can never be applied twice (the security-critical part):
- WebhookEvent has two unique keys, (provider, eventId) and (provider,
  paymentRef). The row is written in the same transaction as the credits and
  plan change, so if a replay's row collides, the whole transaction (credits
  included) is rolled back and the replay is answered as a duplicate. The second
  key matters for Razorpay, whose event id header is not covered by the
  signature: a replayed body under a made-up event id still carries the same
  payment id.
- Two deliveries of one event at the same moment: both transactions take the
  advisory lock "billing:<orgId>", so they run one after the other; the second
  then collides on the unique key and rolls back.
- Signed events that cannot be applied (no org, unknown org, wrong amount or
  currency, unknown pack or plan) are recorded as "rejected" and answered 200,
  so the gateway stops retrying them; the row also makes their replays
  duplicates.

Order of checks, as in TS: secret configured (503), body present (400),
signature (400), body is JSON (400), event id present (400). The signature is
checked over the raw bytes before the body is parsed.
"""

from typing import Annotated, Any, Literal

import sentry_sdk
from fastapi import APIRouter, Depends, Request
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession

from app import ledger
from app.audit import audit
from app.auth import CurrentCtx, RequestCtx
from app.auth.identity import node_headers
from app.db.locks import advisory_xact_lock
from app.db.models import Org, WebhookEvent
from app.domain.collab import BillingEffect, apply_payment, checkout_item
from app.domain.shared.js import UNDEFINED, js_clone, js_truthy
from app.errors import HttpError, JsonResponse, PlainHttpError, invalid
from app.schema import ApiModel
from app.services.payments import (
    Gateways,
    JsonSyntaxError,
    ParsedWebhook,
    Provider,
    get_gateways,
    js_buffer_to_string,
    js_json_parse,
    parse_razorpay,
    parse_stripe,
    razorpay_checkout,
    stripe_checkout,
    verify_razorpay,
    verify_stripe,
    webhook_secret,
)
from app.zod import zstr

router = APIRouter()

# Postgres's error code for a unique-key violation (Prisma's P2002).
UNIQUE_VIOLATION = "23505"


# ----------------------------------------------------------------------- webhooks ---


@router.post("/webhooks/stripe", status_code=200, response_model=None)
async def stripe_webhook(request: Request) -> JsonResponse:
    """Public. See the module docstring and CONTRACT.md route 41."""
    return JsonResponse(await _receive("stripe", request))


@router.post("/webhooks/razorpay", status_code=200, response_model=None)
async def razorpay_webhook(request: Request) -> JsonResponse:
    """Public. See the module docstring and CONTRACT.md route 42."""
    return JsonResponse(await _receive("razorpay", request))


async def _receive(provider: Provider, request: Request) -> dict[str, Any]:
    settings = request.app.state.settings
    secret = webhook_secret(settings, provider)
    if not secret:
        name = "STRIPE" if provider == "stripe" else "RAZORPAY"
        # Shape B, and reported to Sentry as a server-side problem (5xx).
        raise PlainHttpError(503, f"{provider} webhooks are not configured ({name}_WEBHOOK_SECRET)")
    # The exact bytes received, kept by ExpressCompatMiddleware before it parsed
    # them. None when the body was not sent as application/json: then Express
    # keeps no raw body either (see PORTING_NOTES.md, prompt 9, for the one
    # content type where they differ).
    raw: bytes | None = getattr(request.state, "raw_body", None)
    if not raw:
        raise HttpError(400, "empty webhook body")
    headers = node_headers(request.scope["headers"])
    if provider == "stripe":
        bad = verify_stripe(raw, headers.get("stripe-signature", ""), secret)
    else:
        bad = verify_razorpay(raw, headers.get("x-razorpay-signature", ""), secret)
    if bad:
        raise HttpError(400, "webhook signature rejected: " + bad)
    # Parsed again from the raw bytes, as the TS code does (JSON.parse(raw.toString("utf8"))).
    # The middleware's parse is more lenient in one way: it drops a byte-order mark.
    try:
        body = js_json_parse(js_buffer_to_string(raw))
    except JsonSyntaxError:
        raise HttpError(400, "webhook body is not JSON") from None
    if provider == "stripe":
        parsed = parse_stripe(body)
    else:
        parsed = parse_razorpay(body, headers.get("x-razorpay-event-id", ""))
    if not parsed["eventId"]:
        raise HttpError(400, "webhook event has no id")
    sessions = request.app.state.sessionmaker
    try:
        async with sessions() as session, session.begin():
            return await _apply(session, provider, parsed)
    except IntegrityError as exc:
        # A unique key on WebhookEvent, (provider, eventId) or (provider,
        # paymentRef): this event or this payment was already recorded. The
        # transaction was rolled back, so nothing from this delivery is kept.
        if getattr(exc.orig, "sqlstate", None) == UNIQUE_VIOLATION:
            return {"received": True, "duplicate": True, "eventId": parsed["eventId"]}
        raise


async def _apply(session: AsyncSession, provider: Provider, p: ParsedWebhook) -> dict[str, Any]:
    """Apply one verified event inside the caller's transaction. Mirrors `apply()` in the controller."""
    event_id = p["eventId"]

    async def record(outcome: str, org_id: str | None, payment_ref: str | None, detail: Any) -> None:
        row = WebhookEvent(
            provider=provider,
            event_id=event_id,
            type=p["type"],
            org_id=org_id,
            payment_ref=payment_ref,
            outcome=outcome,
            detail=js_clone(detail),  # json(): NaN becomes null, as Prisma stores it
        )
        session.add(row)
        await session.flush()  # the INSERT runs now, so a duplicate fails here

    ev = p["event"]
    if ev is None:
        await record("ignored", None, None, {"reason": p.get("ignored")})
        return {"received": True, "eventId": event_id, "outcome": "ignored", "reason": p.get("ignored")}

    # A signed event we cannot apply is kept (so retries do not repeat it) and reported.
    async def reject(reason: str) -> dict[str, Any]:
        sentry_sdk.capture_message(provider + " webhook " + event_id + " rejected: " + reason, level="error")
        await record("rejected", ev["orgId"] or None, None, {"reason": reason, "event": ev})
        return {"received": True, "eventId": event_id, "outcome": "rejected", "reason": reason}

    if not ev["orgId"]:
        return await reject("event carries no orgId")
    # One payment at a time per org, so two deliveries of one event cannot both
    # read the org before either writes. Held until the transaction ends.
    await advisory_xact_lock(session, "billing:" + ev["orgId"])
    org = await session.get(Org, ev["orgId"])
    if org is None:
        return await reject("unknown org " + ev["orgId"])
    try:
        effect: BillingEffect = apply_payment(
            {"planCode": org.plan_code, "subscriptionRef": org.subscription_ref}, ev
        )
    except Exception as exc:  # `catch (e) { return reject(e.message) }`: wrong amount, currency, pack or plan
        return await reject(str(exc))
    if js_truthy(effect.get("ignored")):
        await record("ignored", org.id, None, {"reason": effect["ignored"]})
        return {"received": True, "eventId": event_id, "outcome": "ignored", "reason": effect["ignored"]}

    # planCode is missing only for an inherited plan name such as "toString"
    # (JavaScript: undefined). Prisma skips an undefined field in an update, so
    # the plan stays; the grant below then fails (500, all rolled back), as in TS.
    plan_code = effect.get("planCode", UNDEFINED)
    if plan_code != org.plan_code or effect["subscriptionRef"] != org.subscription_ref:
        if plan_code is not UNDEFINED:
            org.plan_code = plan_code
        org.subscription_ref = effect["subscriptionRef"]
        org.subscription_provider = provider if effect["subscriptionRef"] else None
        await session.flush()
    grant = effect.get("grant")
    entry = None
    if grant is not None:
        entry = await ledger.grant(session, org.id, grant["reason"], grant["amount"], grant["refId"])
    system = RequestCtx(user_id="webhook:" + provider, org_id=org.id, role="Owner", is_admin=False)
    await audit(
        session,
        system,
        "billing." + ev["kind"],
        "Org",
        org.id,
        {"eventId": event_id, "type": p["type"], "planCode": effect["planCode"], "grant": grant},
    )
    # `effect.grant?.refId ?? null`: an empty ref id stays "" (see PORTING_NOTES.md, prompt 9).
    await record("applied", org.id, grant["refId"] if grant is not None else None, {"effect": effect})
    result: dict[str, Any] = {
        "received": True,
        "eventId": event_id,
        "outcome": "applied",
        "planCode": effect["planCode"],
    }
    if entry is not None:
        result["credited"] = grant["amount"]  # type: ignore[index]  # entry is set only with a grant
        result["credits"] = entry["balanceAfter"]
    return result


# ----------------------------------------------------------------------- checkout ---


class CheckoutIn(ApiModel):
    """{provider, packCode?, planCode?}: z.enum, and z.string().min(1).optional() twice."""

    provider: Literal["stripe", "razorpay"]
    pack_code: zstr(min_len=1) = None  # type: ignore[valid-type]
    plan_code: zstr(min_len=1) = None  # type: ignore[valid-type]


@router.post("/billing/checkout", status_code=200, response_model=None)
async def checkout(
    ctx: CurrentCtx,
    body: CheckoutIn,
    request: Request,
    gateways: Annotated[Gateways, Depends(get_gateways)],
) -> JsonResponse:
    """Owner only, 200. Starts a payment for a credit pack or a paid plan (CONTRACT.md route 43).

    Order of checks: 401 (sign-in), 400 (body), 403 (not Owner), 422 (pack or
    plan), 501 (gateway not configured), 502 (gateway unreachable or refused).
    """
    if ctx.role != "Owner":
        raise HttpError(403, "only an Owner can buy credits or change the plan")
    item = invalid(lambda: checkout_item(body.pack_code, body.plan_code))
    settings = request.app.state.settings
    if body.provider == "stripe":
        result = await stripe_checkout(settings, gateways, ctx.org_id, item)
    else:
        result = await razorpay_checkout(settings, gateways, ctx.org_id, item)
    return JsonResponse(result)
