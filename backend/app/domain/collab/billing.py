"""Plans, credit costs, the credit ledger maths, commission and payments (packages/collab/src/billing.ts).

Spec 5.12: a strictly double-entry credit ledger. Every credit movement is a
new ledger entry; the balance is the `balanceAfter` of the org's latest entry
and is never edited in place.

All values are plain dicts with the TS field names (camelCase), in the TS key
order, because several of them are returned as JSON as they are (`GET /plans`
returns PLANS and COST_PER_ACTION, `GET /billing` returns a plan and the credit
packs). The TypedDicts below only describe their shape. Do not modify PLANS,
CREDIT_PACKS or COST_PER_ACTION: they are shared by every request.

Errors: where the TS code throws, this raises DomainError with the same text.
What status that becomes depends on the caller (see PORTING_NOTES.md, prompt 4a).
"""

import math
from typing import Literal, NotRequired, TypedDict

from app.domain.collab._js import InheritedValue, js_get
from app.domain.shared.errors import DomainError
from app.domain.shared.js import (
    UNDEFINED,
    js_double,
    js_json_number,
    js_math_round,
    js_number_to_string,
    js_string,
    js_truthy,
)

LedgerReason = Literal["generation", "render", "export", "subscription_grant", "purchase", "commission"]
SpendReason = Literal["generation", "render", "export"]
GrantReason = Literal["subscription_grant", "purchase"]


class LedgerEntry(TypedDict):
    id: str
    orgId: str
    reason: LedgerReason
    debit: int  # credits consumed
    credit: int  # credits granted
    balanceAfter: int
    refId: NotRequired[str]


class Plan(TypedDict):
    code: str
    name: str
    monthlyInr: int
    monthlyCredits: int
    maxProjects: int
    seats: int
    whiteLabel: bool
    watermarkExports: bool


PLANS: dict[str, Plan] = {
    "FREE": {
        "code": "FREE", "name": "Free", "monthlyInr": 0, "monthlyCredits": 30, "maxProjects": 3,
        "seats": 1, "whiteLabel": False, "watermarkExports": True,
    },
    "PRO": {
        "code": "PRO", "name": "Pro", "monthlyInr": 2499, "monthlyCredits": 500, "maxProjects": 25,
        "seats": 3, "whiteLabel": False, "watermarkExports": False,
    },
    "BUSINESS": {
        "code": "BUSINESS", "name": "Business", "monthlyInr": 9999, "monthlyCredits": 2000,
        "maxProjects": 100000, "seats": 10, "whiteLabel": True, "watermarkExports": False,
    },
}  # fmt: skip

COST_PER_ACTION: dict[SpendReason, int] = {"generation": 10, "render": 2, "export": 5}


def balance_of(entries: list[LedgerEntry], org_id: str) -> int:
    """The org's balance: `balanceAfter` of its last entry in the list (list order, not sorted), else 0."""
    mine = [entry for entry in entries if entry["orgId"] == org_id]
    if not mine:
        return 0
    return mine[-1]["balanceAfter"]


def spend_credits(
    entries: list[LedgerEntry], org_id: str, reason: SpendReason, ref_id: str, next_id: str
) -> list[LedgerEntry]:
    """A new list: `entries` plus one debit entry for `reason`. Refuses to overdraw (prepaid model).

    The API calls it with the org's latest ledger row only (or none) and turns
    the error into a 402.
    """
    amount = COST_PER_ACTION[reason]
    bal = balance_of(entries, org_id)
    if bal < amount:
        raise DomainError(
            "insufficient credits: have "
            + js_number_to_string(bal)
            + ", need "
            + js_number_to_string(amount)
            + " for "
            + reason
        )
    # refId is always present here, unlike grant_credits below.
    entry: LedgerEntry = {
        "id": next_id, "orgId": org_id, "reason": reason, "debit": amount, "credit": 0,
        "balanceAfter": bal - amount, "refId": ref_id,
    }  # fmt: skip
    return [*entries, entry]


def grant_credits(
    entries: list[LedgerEntry],
    org_id: str,
    reason: GrantReason,
    amount: int,
    next_id: str,
    ref_id: str | None = None,
) -> list[LedgerEntry]:
    """A new list: `entries` plus one credit entry. The API turns the error into a 422."""
    if amount <= 0:
        raise DomainError("grant must be positive")
    bal = balance_of(entries, org_id)
    entry: LedgerEntry = {
        "id": next_id, "orgId": org_id, "reason": reason, "debit": 0, "credit": amount,
        "balanceAfter": bal + amount,
    }  # fmt: skip
    # `...(refId ? { refId } : {})`: an empty string counts as no ref id.
    if js_truthy(ref_id):
        entry["refId"] = ref_id
    return [*entries, entry]


def commission_inr(unit_price_inr: float, qty: int, pct: float = 5) -> int | float:
    """Marketplace commission: `pct`% of the awarded order value, in rupees rounded to the paisa.

    Invoiced to the factory; the marketplace award route is the only caller.
    Same operations in the same order as the TS code (price × qty × pct, then
    Math.round, then / 100), so the float matches. The inputs become
    JavaScript numbers first: Python multiplies big ints exactly, JavaScript
    rounds the product once it passes 2**53. Rounding is Math.round (halves go
    up), so exactly 2.5 paise is 3 paise. A NaN pct passes the guardrail and
    gives NaN, as in TS.
    """
    if pct < 0 or pct > 20:
        raise DomainError("commission pct outside 0-20 guardrail")
    product = js_double(unit_price_inr) * js_double(qty) * js_double(pct)
    return js_json_number(js_math_round(product) / 100)


# ---------- payments (B10, D67) ----------
# Payment gateways (Stripe, Razorpay) report what was paid; this decides what it
# buys. The API verifies signatures and de-duplicates events, then applies the
# returned effect to the org and the ledger. Prices are in whole rupees.


class CreditPack(TypedDict):
    code: str
    name: str
    credits: int
    inr: int


CREDIT_PACKS: dict[str, CreditPack] = {
    "CREDITS_100": {"code": "CREDITS_100", "name": "100 credits", "credits": 100, "inr": 499},
    "CREDITS_500": {"code": "CREDITS_500", "name": "500 credits", "credits": 500, "inr": 1999},
}


class CreditPackEvent(TypedDict):
    """A one-time payment for a credit pack. amountPaise: what the gateway captured (NaN if not sent)."""

    kind: Literal["credit_pack"]
    orgId: str
    packCode: str
    amountPaise: int | float
    currency: str
    paymentRef: str


class PlanPaidEvent(TypedDict):
    """A paid subscription period (first payment or renewal) for a plan."""

    kind: Literal["plan_paid"]
    orgId: str
    planCode: str
    subscriptionRef: str
    paymentRef: str


class PlanEndedEvent(TypedDict):
    """The subscription stopped (cancelled, expired, halted)."""

    kind: Literal["plan_ended"]
    orgId: str
    subscriptionRef: str


PaymentEvent = CreditPackEvent | PlanPaidEvent | PlanEndedEvent


class OrgBilling(TypedDict):
    planCode: str
    subscriptionRef: str | None


class Grant(TypedDict):
    reason: GrantReason
    amount: int
    refId: str


class BillingEffect(TypedDict):
    # planCode, and grant.amount, are missing only when a plan_paid event names an
    # inherited name such as "toString" (JavaScript: undefined). See apply_payment.
    planCode: str
    subscriptionRef: str | None
    grant: NotRequired[Grant]
    # Set when the event changes nothing, with the reason.
    ignored: NotRequired[str]


class PackItem(TypedDict):
    kind: Literal["pack"]
    pack: CreditPack | InheritedValue  # see checkout_item


class PlanItem(TypedDict):
    kind: Literal["plan"]
    plan: Plan | InheritedValue


CheckoutItem = PackItem | PlanItem


def checkout_item(pack_code: str | None = None, plan_code: str | None = None) -> CheckoutItem:
    """What a checkout is for: exactly one of a credit pack or a paid plan. None means "not given".

    JavaScript lookup quirk, kept: a code such as "constructor" or "toString"
    is not unknown in JavaScript (every object inherits those names), so it
    passes and the item holds an InheritedValue instead of a pack or plan. See
    PORTING_NOTES.md (prompt 4a) for what the TS API then does with it.
    """
    # `!!packCode === !!planCode`: an empty string counts as not given.
    if js_truthy(pack_code) == js_truthy(plan_code):
        raise DomainError("choose exactly one of packCode or planCode")
    if pack_code:  # js_truthy(): a non-empty string
        pack = js_get(CREDIT_PACKS, pack_code)
        if pack is None:
            raise DomainError("unknown credit pack: " + pack_code)
        return {"kind": "pack", "pack": pack}
    plan = js_get(PLANS, plan_code)
    # An inherited stand-in has no monthlyInr; `undefined <= 0` is false in JavaScript, so it passes.
    if plan is None or ("monthlyInr" in plan and plan["monthlyInr"] <= 0):
        raise DomainError("not a paid plan: " + plan_code)
    return {"kind": "plan", "plan": plan}


def apply_payment(org: OrgBilling, ev: PaymentEvent) -> BillingEffect:
    """What a verified payment event does to the org: its plan, subscription and an optional credit grant.

    Raises DomainError when the event does not fit the catalogue (unknown pack
    or plan, wrong amount or currency); the API records such events as
    "rejected" with the message. Any `kind` other than credit_pack and
    plan_paid is handled as plan_ended, as in the TS code.
    """
    same: BillingEffect = {"planCode": org["planCode"], "subscriptionRef": org["subscriptionRef"]}
    if ev["kind"] == "credit_pack":
        pack = checkout_item(ev["packCode"])["pack"]
        if ev["currency"].upper() != "INR":
            raise DomainError("credit packs are sold in INR, got " + ev["currency"])
        # For an inherited stand-in, pack.inr is undefined and `undefined * 100` is NaN,
        # which never equals the amount paid.
        price = pack["inr"] * 100 if "inr" in pack else math.nan
        if ev["amountPaise"] != price:  # NaN != anything, as in JavaScript
            raise DomainError(
                "paid "
                + js_number_to_string(ev["amountPaise"])
                + " paise for "
                + js_string(pack.get("code", UNDEFINED))
                + ", price is "
                + js_number_to_string(price)
            )
        return {**same, "grant": {"reason": "purchase", "amount": pack["credits"], "refId": ev["paymentRef"]}}
    if ev["kind"] == "plan_paid":
        plan = checkout_item(None, ev["planCode"])["plan"]
        if isinstance(plan, InheritedValue):
            # JavaScript returns { planCode: undefined, ..., grant: { ..., amount: undefined, ... } }.
            # Undefined keys are left out here, as JSON.stringify and Prisma leave them out.
            return {
                "subscriptionRef": ev["subscriptionRef"],
                "grant": {"reason": "subscription_grant", "refId": ev["paymentRef"]},
            }
        return {
            "planCode": plan["code"],
            "subscriptionRef": ev["subscriptionRef"],
            "grant": {
                "reason": "subscription_grant",
                "amount": plan["monthlyCredits"],
                "refId": ev["paymentRef"],
            },
        }
    # An old subscription ending must not downgrade an org that has since moved to a new one.
    if org["subscriptionRef"] != ev["subscriptionRef"]:
        return {
            **same,
            "ignored": "subscription " + ev["subscriptionRef"] + " is not the org's active subscription",
        }
    return {"planCode": "FREE", "subscriptionRef": None}
