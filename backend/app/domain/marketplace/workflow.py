"""Procurement state machines (packages/marketplace/src/workflow.ts, spec 5.11).

RFQ -> quote -> (sample) -> award -> production order -> escrow + milestones.

Illegal transitions raise DomainError with exactly the TS message; the API
turns them into 409 responses through its `transition(...)` helper, and the
frontend shows the message. Award pins the design version hash (Law #7).

Every function returns a new object and leaves its arguments alone. Like the
TS spreads (`{...rfq, status: "invited"}`), the copies are shallow and keep
the input's key order, with changed keys staying where they were and new keys
added at the end.

What the functions do not check (callers must, as the TS API does):
- award_quote does not look at the RFQ's status or at quote.rfqId;
- advance_milestone does not require funded escrow (CONTRACT.md lists
  "escrow not funded" for the milestones route; the code never raises it).
"""

from typing import TypedDict

from app.domain.marketplace._js import js_trim
from app.domain.marketplace.types import (
    MILESTONE_ORDER,
    ProductionOrder,
    Quote,
    QuoteDraft,
    Rfq,
    SampleOrder,
)
from app.domain.shared.errors import DomainError


class Award(TypedDict):
    rfq: Rfq
    order: ProductionOrder


def invite_factories(rfq: Rfq, factory_ids: list[str]) -> Rfq:
    """Invite factories to quote. Allowed while the RFQ is "draft" or "invited", not once quoting has begun.

    Already-invited ids are not added twice; the list keeps first-seen order
    (`[...new Set([...old, ...new])]` in TS, `dict.fromkeys` here).
    """
    if rfq["status"] != "draft" and rfq["status"] != "invited":
        raise DomainError("cannot invite from status " + rfq["status"])
    if len(factory_ids) == 0:
        raise DomainError("invite at least one factory")
    invited = list(dict.fromkeys([*rfq["invitedFactoryIds"], *factory_ids]))
    return {**rfq, "invitedFactoryIds": invited, "status": "invited"}


def submit_quote(rfq: Rfq, quote: QuoteDraft) -> Quote:
    """A quote from an invited factory, with status "submitted".

    Only the unit price is checked. NaN slips through `<= 0` in both languages;
    Infinity (1e400 in the request's JSON) is accepted.
    """
    if rfq["status"] != "invited" and rfq["status"] != "quoting":
        raise DomainError("rfq not open for quotes")
    if quote["factoryId"] not in rfq["invitedFactoryIds"]:
        raise DomainError("factory was not invited")
    if quote["unitPriceInr"] <= 0:
        raise DomainError("unit price must be positive")
    return {**quote, "status": "submitted"}


def award_quote(rfq: Rfq, quote: Quote) -> Award:
    """Award the RFQ to a submitted quote and create the production order.

    The order pins the RFQ's design version hash. Its id "po-<quote id>" is a
    placeholder: the API stores the order under a database id instead.
    """
    if quote["status"] != "submitted":
        raise DomainError("only submitted quotes can be awarded")
    if quote["factoryId"] not in rfq["invitedFactoryIds"]:
        raise DomainError("quote from uninvited factory")
    order: ProductionOrder = {
        "id": "po-" + quote["id"],
        "quoteId": quote["id"],
        "designVersionHash": rfq["designVersionHash"],
        "qty": rfq["qty"],
        "escrowStatus": "none",
        "milestonesCompleted": [],
    }
    return {"rfq": {**rfq, "status": "awarded"}, "order": order}


def fund_escrow(o: ProductionOrder) -> ProductionOrder:
    """Mark escrow funded. Only a status change: no payment gateway is connected."""
    if o["escrowStatus"] != "none":
        raise DomainError("escrow already " + o["escrowStatus"])
    return {**o, "escrowStatus": "funded"}


def advance_milestone(o: ProductionOrder, m: str) -> ProductionOrder:
    """Complete the next production milestone. Milestones must be done in MILESTONE_ORDER."""
    idx = MILESTONE_ORDER.index(m) if m in MILESTONE_ORDER else -1  # Array.indexOf
    if idx == -1:
        raise DomainError("unknown milestone")
    done = o["milestonesCompleted"]
    if m in done:
        raise DomainError("milestone already completed")
    if idx != len(done):
        # MILESTONE_ORDER[done.length] is `undefined` past the end, which prints
        # as "undefined". Only reachable with a corrupted list longer than six.
        next_one = MILESTONE_ORDER[len(done)] if len(done) < len(MILESTONE_ORDER) else "undefined"
        raise DomainError("milestones must follow order; next is " + next_one)
    return {**o, "milestonesCompleted": [*done, m]}


def release_escrow(o: ProductionOrder) -> ProductionOrder:
    """Release escrow to the factory once the order is dispatched.

    "Dispatched" means the sixth completed milestone (index 5) is "dispatched";
    the TS code checks that position, not the last entry.
    """
    if o["escrowStatus"] != "funded":
        raise DomainError("escrow not funded")
    done = o["milestonesCompleted"]
    last = len(MILESTONE_ORDER) - 1
    if last >= len(done) or done[last] != "dispatched":  # done[5] is `undefined` when too short
        raise DomainError("release only after dispatch")
    return {**o, "escrowStatus": "released"}


def request_sample(quote: Quote, address: str) -> SampleOrder:
    """Ask the factory for a physical sample. Its id "smp-<quote id>" is a placeholder the API replaces.

    The address must contain something other than whitespace (JavaScript's
    definition of whitespace, see js_trim); it is stored as given, untrimmed.
    """
    if quote["status"] != "submitted":
        raise DomainError("samples only against submitted quotes")
    if not js_trim(address):
        raise DomainError("delivery address required")
    return {"id": "smp-" + quote["id"], "quoteId": quote["id"], "address": address, "status": "requested"}


def ship_sample(s: SampleOrder, tracking_code: str) -> SampleOrder:
    """Mark the sample shipped. trackingCode is added after status unless the sample already had one."""
    if s["status"] != "requested":
        raise DomainError("sample not awaiting shipment")
    return {**s, "status": "shipped", "trackingCode": tracking_code}


def deliver_sample(s: SampleOrder) -> SampleOrder:
    if s["status"] != "shipped":
        raise DomainError("sample not in transit")
    return {**s, "status": "delivered"}
