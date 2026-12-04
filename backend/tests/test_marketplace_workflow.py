"""State machines, verification, commission and seed data against the TS output.

The workflow fixture runs every function on every state (plus a "bogus" one, as
a database row could hold any text), so each state/transition pair is checked:
either the result as JSON text (key order included) or the exact error message.
"""

import json
from collections.abc import Callable
from typing import Any

import pytest

from app.domain.collab import commission_inr
from app.domain.marketplace import (
    GSTIN_RE,
    MILESTONE_ORDER,
    SEED_FACTORIES,
    UDYAM_RE,
    admin_verify,
    advance_milestone,
    award_quote,
    deliver_sample,
    fund_escrow,
    invite_factories,
    release_escrow,
    request_sample,
    ship_sample,
    submit_quote,
    validate_registration,
)
from app.domain.shared import DomainError
from app.domain.shared.js import js_number_to_string, js_stringify
from tests.helpers import load_fixture

WORKFLOW = load_fixture("marketplace_workflow.json")
VERIFICATION = load_fixture("marketplace_verification.json")

FUNCTIONS: dict[str, Callable[..., Any]] = {
    "inviteFactories": invite_factories,
    "submitQuote": submit_quote,
    "awardQuote": award_quote,
    "fundEscrow": fund_escrow,
    "advanceMilestone": advance_milestone,
    "releaseEscrow": release_escrow,
    "requestSample": request_sample,
    "shipSample": ship_sample,
    "deliverSample": deliver_sample,
}


def outcome(fn: Callable[[], Any]) -> dict[str, str]:
    """{"result": JSON text} or {"throws": message}, like the dump script's outcome()."""
    try:
        return {"result": js_stringify(fn())}
    except DomainError as error:
        return {"throws": str(error)}


def case_id(case: dict[str, Any]) -> str:
    return case["fn"] + " " + case["args"][:100]


@pytest.mark.parametrize("case", WORKFLOW["cases"], ids=case_id)
def test_state_machines_match_typescript(case: dict[str, Any]) -> None:
    args = json.loads(case["args"])
    expected = {key: case[key] for key in ("result", "throws") if key in case}
    assert outcome(lambda: FUNCTIONS[case["fn"]](*args)) == expected


def test_every_state_is_covered() -> None:
    covered: dict[str, set[str]] = {}
    for case in WORKFLOW["cases"]:
        args = json.loads(case["args"])
        state = args[0].get("status", args[0].get("escrowStatus"))
        covered.setdefault(case["fn"], set()).add(state)
    assert covered["inviteFactories"] >= {"draft", "invited", "quoting", "awarded", "closed", "bogus"}
    assert covered["submitQuote"] >= {"draft", "invited", "quoting", "awarded", "closed", "bogus"}
    assert covered["fundEscrow"] >= {"none", "funded", "released", "refunded", "bogus"}
    assert covered["releaseEscrow"] >= {"none", "funded", "released", "refunded", "bogus"}
    assert covered["shipSample"] >= {"requested", "shipped", "delivered", "reviewed", "bogus"}
    assert covered["deliverSample"] >= {"requested", "shipped", "delivered", "reviewed", "bogus"}
    assert covered["requestSample"] >= {"submitted", "accepted", "rejected", "withdrawn", "bogus"}
    award_states = {json.loads(c["args"])[1]["status"] for c in WORKFLOW["cases"] if c["fn"] == "awardQuote"}
    assert award_states >= {"submitted", "accepted", "rejected", "withdrawn", "bogus"}
    milestones = {json.loads(c["args"])[1] for c in WORKFLOW["cases"] if c["fn"] == "advanceMilestone"}
    assert milestones >= set(MILESTONE_ORDER)


@pytest.mark.parametrize("case", WORKFLOW["commissionInr"], ids=lambda case: case["args"])
def test_commission_matches_typescript(case: dict[str, Any]) -> None:
    args = json.loads(case["args"])
    try:
        got = {"result": js_number_to_string(commission_inr(*args))}
    except DomainError as error:
        got = {"throws": str(error)}
    assert got == {key: case[key] for key in ("result", "throws") if key in case}


def test_commission_rounds_halves_up() -> None:
    """2.5 paise is 3 paise (Math.round); Python's round() would give 2."""
    assert commission_inr(0.5, 1) == 0.03
    assert round(0.5 * 1 * 5) == 2


@pytest.mark.parametrize(
    "case",
    VERIFICATION["validateRegistration"],
    ids=lambda case: repr(case["gstin"] + " " + case["udyamReg"]),
)
def test_registration_format_matches_typescript(case: dict[str, Any]) -> None:
    assert validate_registration({"gstin": case["gstin"], "udyamReg": case["udyamReg"]}) == case["errors"]


@pytest.mark.parametrize(
    "case", VERIFICATION["adminVerify"], ids=lambda case: case["name"] + " " + case["args"][-6:]
)
def test_admin_verify_matches_typescript(case: dict[str, Any]) -> None:
    args = json.loads(case["args"])
    expected = {key: case[key] for key in ("result", "throws") if key in case}
    assert outcome(lambda: admin_verify(*args)) == expected


def test_seed_factories_match_typescript() -> None:
    assert js_stringify(SEED_FACTORIES) == VERIFICATION["seed"]


def test_constants_match_typescript() -> None:
    constants = json.loads(VERIFICATION["constants"])
    assert list(MILESTONE_ORDER) == constants["MILESTONE_ORDER"]
    # The TS patterns are anchored with ^...$; the Python ones are used with fullmatch().
    assert "^" + GSTIN_RE.pattern + "$" == constants["GSTIN_RE"]
    assert "^" + UDYAM_RE.pattern + "$" == constants["UDYAM_RE"]
