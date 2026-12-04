"""Plans, ledger maths, commission and payments, checked against the TS code's own output.

Fixtures come from tools/dump_collab_fixtures.mjs, which runs packages/collab.
"""

import json
import math

import pytest

from app.domain.collab import (
    COST_PER_ACTION,
    CREDIT_PACKS,
    PLANS,
    apply_payment,
    balance_of,
    checkout_item,
    commission_inr,
    grant_credits,
    spend_credits,
)
from app.domain.collab._js import UNDEFINED, InheritedValue, js_string
from app.domain.shared import DomainError
from app.domain.shared.js import js_number_to_string, js_stringify
from tests.helpers import load_fixture

FIXTURE = load_fixture("collab_billing.json")


def outcome(fn) -> dict:
    """Like the fixture script: the result as JSON.stringify text, or the error message."""
    try:
        return {"result": js_stringify(fn())}
    except DomainError as error:
        return {"throws": str(error)}


def expected(case: dict) -> dict:
    return {key: case[key] for key in ("result", "throws") if key in case}


# --- constants ---


def test_constants_match_typescript_including_key_order() -> None:
    """GET /plans and GET /billing return these as they are, so key order matters."""
    ours = {"PLANS": PLANS, "COST_PER_ACTION": COST_PER_ACTION, "CREDIT_PACKS": CREDIT_PACKS}
    assert js_stringify(ours) == FIXTURE["constants"]
    # GET /billing: `creditPacks: Object.values(CREDIT_PACKS)`.
    assert js_stringify(list(CREDIT_PACKS.values())) == FIXTURE["creditPackList"]


def test_json_dumps_of_the_constants_matches_too() -> None:
    """FastAPI writes plain dicts like json.dumps does: no 30.0 where JavaScript writes 30."""
    ours = {"PLANS": PLANS, "COST_PER_ACTION": COST_PER_ACTION, "CREDIT_PACKS": CREDIT_PACKS}
    assert json.dumps(ours, separators=(",", ":")) == FIXTURE["constants"]


# --- ledger ---


def run_step(entries: list, step: dict) -> dict:
    if step["op"] == "spend":
        return outcome(
            lambda: spend_credits(entries, step["orgId"], step["reason"], step["refId"], step["nextId"])
        )
    amount = json.loads(step["amount"])
    return outcome(
        lambda: grant_credits(
            entries, step["orgId"], step["reason"], amount, step["nextId"], step.get("refId")
        )
    )


def test_ledger_chain_matches_typescript() -> None:
    """A run of grants and spends over three orgs, as packages/collab computes them."""
    entries: list = []
    for step in FIXTURE["ledgerChain"]:
        got = run_step(entries, step)
        assert got == expected(step), step
        if "result" in got:
            entries = json.loads(got["result"])
        balances = {org: js_number_to_string(balance_of(entries, org)) for org in step["balances"]}
        assert balances == step["balances"], step


@pytest.mark.parametrize("case", FIXTURE["fromRow"], ids=lambda case: case["entries"][-40:])
def test_spend_from_the_latest_row_matches_typescript(case: dict) -> None:
    """How the API calls it: with the org's latest ledger row only."""
    got = outcome(lambda: spend_credits(json.loads(case["entries"]), "o", case["reason"], "job", "new"))
    assert got == expected(case)


def test_spend_and_grant_do_not_change_their_input() -> None:
    entries = grant_credits([], "o", "purchase", 50, "e1")
    snapshot = json.dumps(entries)
    spend_credits(entries, "o", "export", "j", "e2")
    grant_credits(entries, "o", "purchase", 5, "e3", "r")
    assert json.dumps(entries) == snapshot


def test_grant_leaves_out_an_empty_or_missing_ref_id() -> None:
    assert "refId" not in grant_credits([], "o", "purchase", 5, "e1")[0]
    assert "refId" not in grant_credits([], "o", "purchase", 5, "e1", "")[0]
    # spend always writes it, even when empty
    assert (
        spend_credits(grant_credits([], "o", "purchase", 5, "e1"), "o", "export", "", "e2")[-1]["refId"] == ""
    )


# --- commission ---


@pytest.mark.parametrize("case", FIXTURE["commissionInr"], ids=lambda case: case["args"])
def test_commission_matches_typescript(case: dict) -> None:
    args = json.loads(case["args"])
    try:
        got = {"result": js_number_to_string(commission_inr(*args))}
    except DomainError as error:
        got = {"throws": str(error)}
    assert got == expected(case)


def test_commission_rounds_halves_up_like_math_round() -> None:
    # 0.5 * 1 * 1 = 0.5 paise-hundredths: Math.round gives 1, Python's round() would give 0.
    assert commission_inr(0.5, 1, 1) == 0.01
    assert commission_inr(14.5, 5000) == 3625 and type(commission_inr(14.5, 5000)) is int


# --- checkout ---


def read(value: dict, field: str) -> str:
    """String(value[field]) in JavaScript; a missing key is undefined."""
    return js_string(value.get(field, UNDEFINED))


@pytest.mark.parametrize("case", FIXTURE["checkoutItem"], ids=lambda case: json.dumps(case["args"]))
def test_checkout_item_matches_typescript(case: dict) -> None:
    args = case["args"]
    if "throws" in case:
        with pytest.raises(DomainError) as error:
            checkout_item(args.get("packCode"), args.get("planCode"))
        assert str(error.value) == case["throws"]
        return
    item = checkout_item(args.get("packCode"), args.get("planCode"))
    assert item["kind"] == case["kind"]
    value = item["pack"] if item["kind"] == "pack" else item["plan"]
    # What the API reads off the item (payments.ts), including for inherited names.
    assert {field: read(value, field) for field in case["reads"]} == case["reads"]
    if case["type"] == "function" or isinstance(value, InheritedValue):
        # JSON.stringify drops functions, so the TS JSON text has no pack/plan; the
        # Python stand-in is a dict. Only what is read off it has to match.
        assert isinstance(value, InheritedValue)
        return
    assert js_stringify(item) == case["json"]


# --- payments ---


@pytest.mark.parametrize("case", FIXTURE["applyPayment"], ids=lambda case: case["event"][:70])
def test_apply_payment_matches_typescript(case: dict) -> None:
    org, event = json.loads(case["org"]), json.loads(case["event"])
    if case.get("nanAmount"):
        event["amountPaise"] = math.nan  # what payments.ts's num() gives when the gateway sends no amount
    assert outcome(lambda: apply_payment(org, event)) == expected(case)


def test_apply_payment_does_not_change_the_org() -> None:
    org = {"planCode": "PRO", "subscriptionRef": "sub_2"}
    apply_payment(org, {"kind": "plan_ended", "orgId": "o", "subscriptionRef": "sub_2"})
    assert org == {"planCode": "PRO", "subscriptionRef": "sub_2"}
