"""packages/marketplace/test/marketplace.test.ts, ported test for test, plus checks it didn't have."""

import copy
import re

import pytest

from app.domain.collab import commission_inr
from app.domain.marketplace import (
    MILESTONE_ORDER,
    SEED_FACTORIES,
    Quote,
    Rfq,
    admin_verify,
    advance_milestone,
    award_quote,
    deliver_sample,
    explain_match,
    fund_escrow,
    haversine_km,
    invite_factories,
    match_factories,
    release_escrow,
    request_sample,
    ship_sample,
    submit_quote,
    validate_registration,
)
from app.domain.shared import DomainError
from app.domain.shared.js import js_stringify

RFQ: Rfq = {
    "id": "rfq1",
    "designVersionHash": "abc12345",
    "qty": 5000,
    "targetUnitPriceInr": 18,
    "deadlineIso": "2027-01-31",
    "questions": [],
    "invitedFactoryIds": [],
    "status": "draft",
}


# --- ported from marketplace.test.ts ---


def test_registration_format_validation_catches_bad_gstin_udyam() -> None:
    assert validate_registration(SEED_FACTORIES[0]) == []
    bad = validate_registration({"gstin": "BAD", "udyamReg": "XYZ"})
    assert len(bad) == 2


def test_admin_verification_gates_on_docs_and_valid_registrations() -> None:
    with pytest.raises(DomainError):
        admin_verify(SEED_FACTORIES[0], "admin", False)
    v = admin_verify(SEED_FACTORIES[0], "admin", True)
    assert v["status"] == "verified"
    assert SEED_FACTORIES[0]["status"] == "pending", "original untouched"
    with pytest.raises(DomainError):
        admin_verify({**SEED_FACTORIES[0], "gstin": "BAD"}, "admin", True)


def test_matching_ranks_eligible_offset_factory_first_with_explanation() -> None:
    verified = [admin_verify(f, "admin", True) for f in SEED_FACTORIES]
    res = match_factories(
        {
            "process": "offset",
            "substrate": "SBS",
            "sheetW": 700,
            "sheetH": 500,
            "qty": 5000,
            "finishes": ["foil"],
            "certificationsRequired": ["FSSAI-grade"],
            "dielineFamily": "tuck-end",
            "near": {"lat": 28.7, "lng": 77.1, "radiusKm": 500},
        },
        verified,
    )
    assert res[0]["factory"]["id"] == "fac-delhi-offset"
    assert res[0]["eligible"]
    expl = explain_match(res[0])
    assert expl.startswith("Matched:")
    assert "offset press" in expl


def test_disqualification_explains_misses() -> None:
    res = match_factories(
        {
            "process": "gravure",
            "substrate": "MONO_PE",
            "sheetW": 800,
            "sheetH": 600,
            "qty": 100,
            "finishes": [],
            "certificationsRequired": [],
            "dielineFamily": "pouch",
        },
        [admin_verify(f, "a", True) for f in SEED_FACTORIES],
    )
    assert all(not r["eligible"] for r in res)
    assert "not eligible" in explain_match(res[0])


def test_haversine_sanity_delhi_to_ahmedabad_770_to_800_km() -> None:
    d = haversine_km(SEED_FACTORIES[0]["location"], SEED_FACTORIES[1]["location"])
    assert 700 < d < 850, f"got {d}"


def test_full_procurement_loop() -> None:
    """invite -> quote -> award -> escrow -> milestones -> release."""
    invited = invite_factories(RFQ, ["fac-delhi-offset"])
    assert invited["status"] == "invited"
    quote: Quote = submit_quote(
        invited,
        {
            "id": "q1",
            "rfqId": "rfq1",
            "factoryId": "fac-delhi-offset",
            "unitPriceInr": 14.5,
            "toolingCostInr": 4500,
            "leadTimeDays": 12,
            "sampleCostInr": 500,
            "terms": "50% advance",
        },
    )
    assert quote["status"] == "submitted"
    with pytest.raises(DomainError):
        submit_quote(invited, {**quote, "id": "q2", "factoryId": "outsider"})
    award = award_quote(invited, quote)
    assert award["rfq"]["status"] == "awarded"
    assert award["order"]["designVersionHash"] == "abc12345"
    funded = fund_escrow(award["order"])
    with pytest.raises(DomainError, match="order"):
        advance_milestone(funded, "printing")
    o = funded
    for m in ["artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched"]:
        o = advance_milestone(o, m)
    released = release_escrow(o)
    assert released["escrowStatus"] == "released"


def test_sample_order_lifecycle_and_early_escrow_release_rejected() -> None:
    invited = invite_factories(RFQ, ["fac-delhi-offset"])
    quote = submit_quote(
        invited,
        {
            "id": "q9",
            "rfqId": "rfq1",
            "factoryId": "fac-delhi-offset",
            "unitPriceInr": 15,
            "toolingCostInr": 4500,
            "leadTimeDays": 10,
            "sampleCostInr": 400,
            "terms": "net-30",
        },
    )
    s0 = request_sample(quote, "12, Kirti Nagar, Delhi")
    assert s0["status"] == "requested"
    with pytest.raises(DomainError):
        deliver_sample(s0)
    s1 = ship_sample(s0, "BLUEDART-12345")
    assert s1["trackingCode"] == "BLUEDART-12345"
    s2 = deliver_sample(s1)
    assert s2["status"] == "delivered"
    order = award_quote(invited, quote)["order"]
    funded = fund_escrow(order)
    with pytest.raises(DomainError, match="dispatch"):
        release_escrow(funded)


# --- commission (packages/collab/test/collab.test.ts, "commission: 5pct default, guardrails") ---


def test_commission_5pct_default_and_guardrails() -> None:
    assert commission_inr(14.5, 5000) == 3625
    with pytest.raises(DomainError):
        commission_inr(10, 100, 25)


# --- beyond the TS tests ---


def test_exact_messages_for_every_refusal() -> None:
    """The API sends these texts to the browser as 409 messages (CONTRACT.md, routes 46-60)."""
    order = award_quote(invite_factories(RFQ, ["f1"]), {**_quote("f1"), "status": "submitted"})["order"]
    cases = [
        (lambda: admin_verify(SEED_FACTORIES[0], "a", False), "admin must complete document check first"),
        (
            lambda: admin_verify({**SEED_FACTORIES[0], "udyamReg": "x"}, "a", True),
            "cannot verify: Udyam format invalid (expected UDYAM-XX-00-0000000)",
        ),
        (lambda: invite_factories({**RFQ, "status": "quoting"}, ["f1"]), "cannot invite from status quoting"),
        (lambda: invite_factories(RFQ, []), "invite at least one factory"),
        (lambda: submit_quote(RFQ, _quote("f1")), "rfq not open for quotes"),
        (lambda: submit_quote({**RFQ, "status": "invited"}, _quote("f1")), "factory was not invited"),
        (
            lambda: submit_quote({**RFQ, "status": "invited", "invitedFactoryIds": ["f1"]}, _quote("f1", 0)),
            "unit price must be positive",
        ),
        (
            lambda: award_quote(RFQ, {**_quote("f1"), "status": "accepted"}),
            "only submitted quotes can be awarded",
        ),
        (lambda: award_quote(RFQ, {**_quote("f1"), "status": "submitted"}), "quote from uninvited factory"),
        (lambda: fund_escrow({**order, "escrowStatus": "funded"}), "escrow already funded"),
        (lambda: advance_milestone(order, "shipped"), "unknown milestone"),
        (
            lambda: advance_milestone(
                {**order, "milestonesCompleted": ["artwork-approved"]}, "artwork-approved"
            ),
            "milestone already completed",
        ),
        (lambda: advance_milestone(order, "qc"), "milestones must follow order; next is artwork-approved"),
        (lambda: release_escrow(order), "escrow not funded"),
        (lambda: release_escrow({**order, "escrowStatus": "funded"}), "release only after dispatch"),
        (
            lambda: request_sample({**_quote("f1"), "status": "rejected"}, "x"),
            "samples only against submitted quotes",
        ),
        (lambda: request_sample({**_quote("f1"), "status": "submitted"}, " \t"), "delivery address required"),
        (lambda: ship_sample(_sample("shipped"), "T"), "sample not awaiting shipment"),
        (lambda: deliver_sample(_sample("requested")), "sample not in transit"),
        (lambda: commission_inr(1, 1, -1), "commission pct outside 0-20 guardrail"),
    ]
    for call, message in cases:
        with pytest.raises(DomainError, match="^" + re.escape(message) + "$"):
            call()


def test_milestones_do_not_need_funded_escrow() -> None:
    """CONTRACT.md lists "escrow not funded" for POST /orders/:id/milestones; the code never checks it."""
    order = award_quote(invite_factories(RFQ, ["f1"]), {**_quote("f1"), "status": "submitted"})["order"]
    assert order["escrowStatus"] == "none"
    assert advance_milestone(order, "artwork-approved")["milestonesCompleted"] == ["artwork-approved"]


def test_inputs_are_never_changed() -> None:
    """Every function returns a new object, like the TS spreads."""
    rfq = {**RFQ, "invitedFactoryIds": ["f1"], "status": "invited"}
    quote = {**_quote("f1"), "status": "submitted"}
    order = award_quote(rfq, quote)["order"]
    funded = fund_escrow(order)
    sample = request_sample(quote, "addr")
    factories = copy.deepcopy(SEED_FACTORIES)
    before = copy.deepcopy([rfq, quote, order, funded, sample, factories])
    invite_factories(rfq, ["f2"])
    submit_quote(rfq, _quote("f1"))
    award_quote(rfq, quote)
    fund_escrow(order)
    advance_milestone(funded, "artwork-approved")
    ship_sample(sample, "T")
    admin_verify(factories[0], "a", True)
    match_factories(_request(), factories)
    assert [rfq, quote, order, funded, sample, factories] == before


def test_results_keep_the_input_key_order() -> None:
    """The award route returns `{...rfq, id}`; changed keys stay where they were, new keys go last."""
    api_rfq = {
        "id": "r",
        "designVersionHash": "h",
        "qty": 5,
        "deadlineIso": "d",
        "questions": [],
        "invitedFactoryIds": ["f1"],
        "status": "quoting",
        "targetUnitPriceInr": 3,
    }
    awarded = award_quote(api_rfq, {**_quote("f1"), "status": "submitted"})
    assert list(awarded) == ["rfq", "order"]
    assert list(awarded["rfq"]) == list(api_rfq)
    assert list(awarded["order"]) == [
        "id",
        "quoteId",
        "designVersionHash",
        "qty",
        "escrowStatus",
        "milestonesCompleted",
    ]
    shipped = ship_sample(_sample("requested"), "T")
    assert list(shipped) == ["id", "quoteId", "address", "status", "trackingCode"]
    result = match_factories(_request(), [admin_verify(SEED_FACTORIES[0], "a", True)])[0]
    assert list(result) == ["factory", "score", "eligible", "reasons", "disqualifications"]


def test_numbers_print_the_javascript_way() -> None:
    """Database floats (720.0) appear in reasons as JavaScript prints them (720)."""
    factory = admin_verify(SEED_FACTORIES[0], "a", True)
    as_floats = {
        **factory,
        "location": {**factory["location"], "lat": 28.0, "lng": 77.0},
        "maxSheetSizeMm": {"w": 720.0, "h": 1020.0},
        "rating": 4.0,
    }
    req = {**_request(), "near": {"lat": 28.0, "lng": 77.0, "radiusKm": 500.0}}
    [m] = match_factories(req, [as_floats])
    assert "sheet 720x1020" in m["reasons"]
    assert "0km from your location" in m["reasons"]
    assert explain_match(m) == (
        "Matched: offset press, SBS stock, sheet 720x1020, MOQ 500, in-house foil, "
        "0km from your location (score 0.97)"
    )


def test_sort_is_by_score_only_and_stable() -> None:
    """An ineligible factory can outrank an eligible one; equal scores keep their input order."""
    good = admin_verify(SEED_FACTORIES[0], "a", True)
    no_cert_but_rated = {**good, "id": "rated", "certifications": [], "rating": 5}
    twin = {**good, "id": "twin"}
    res = match_factories(
        {**_request(), "certificationsRequired": ["FSSAI-grade"]}, [good, no_cert_but_rated, twin]
    )
    assert [r["factory"]["id"] for r in res] == ["fac-delhi-offset", "twin", "rated"]
    res = match_factories(
        {**_request(), "certificationsRequired": ["FSSAI-grade"], "finishes": []},
        [{**good, "rating": 0}, {**no_cert_but_rated, "finishes": []}],
    )
    assert [(r["factory"]["id"], r["eligible"]) for r in res] == [
        ("rated", False),
        ("fac-delhi-offset", True),
    ]


def test_nan_scores_print_and_sort_like_javascript() -> None:
    """`near` is not range-checked: 1e400 in the request is Infinity, and every distance is NaN."""
    factories = [admin_verify(f, "a", True) for f in SEED_FACTORIES]
    res = match_factories({**_request(), "near": {"lat": float("inf"), "lng": 0, "radiusKm": 100}}, factories)
    assert [r["factory"]["id"] for r in res] == ["fac-delhi-offset", "fac-ahmedabad-flexo"]  # input order
    assert "NaNkm from your location" in res[0]["reasons"]
    assert explain_match(res[0]).endswith("(score NaN)")
    # JSON.stringify writes NaN as null.
    assert '"score":null' in js_stringify(res[0])


def test_milestone_order_constant() -> None:
    assert MILESTONE_ORDER == ("artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched")


# --- helpers ---


def _quote(factory_id: str, price: float = 14.5) -> dict:
    return {
        "id": "new",
        "rfqId": "rfq1",
        "factoryId": factory_id,
        "unitPriceInr": price,
        "toolingCostInr": 0,
        "leadTimeDays": 1,
        "sampleCostInr": 0,
        "terms": "",
    }


def _sample(status: str) -> dict:
    return {"id": "s", "quoteId": "q", "address": "a", "status": status}


def _request() -> dict:
    return {
        "process": "offset",
        "substrate": "SBS",
        "sheetW": 700,
        "sheetH": 500,
        "qty": 5000,
        "finishes": ["foil"],
        "certificationsRequired": [],
        "dielineFamily": "tuck-end",
    }
