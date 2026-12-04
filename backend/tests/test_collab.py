"""packages/collab/test/collab.test.ts, test for test.

The comparisons with the TypeScript code's own output are in the other
test_collab_*.py files (fixtures from tools/dump_collab_fixtures.mjs).
"""

import pytest

from app.domain.collab import (
    MAX_OFFSET,
    PLANS,
    apply_feedback,
    apply_payment,
    balance_of,
    checkout_item,
    commission_inr,
    conversion_rates,
    corrected_render,
    diff_documents,
    extract_mentions,
    grant_credits,
    latest_decision,
    post_comment,
    record_approval,
    reorder_from_snapshot,
    resolve_comment,
    spend_credits,
)
from app.domain.shared import DomainError, bump_version, create_design_document


def test_color_feedback_ema_blends_and_clamps() -> None:
    cal = {"brightness": 0, "saturation": 0}
    cal = apply_feedback(
        cal,
        {
            "orderId": "o1",
            "designVersionHash": "h",
            "observedBrightnessDelta": 0.2,
            "observedSaturationDelta": 0,
        },
    )
    assert abs(cal["brightness"] - 0.06) < 1e-9
    for i in range(20):
        cal = apply_feedback(
            cal,
            {
                "orderId": f"o{i}",
                "designVersionHash": "h",
                "observedBrightnessDelta": 1,
                "observedSaturationDelta": 0,
            },
        )
    assert abs(cal["brightness"]) <= MAX_OFFSET + 1e-9, f"clamped to {cal['brightness']}"


def test_render_correction_shifts_channels_toward_print_parity() -> None:
    out = corrected_render([128, 128, 128], {"brightness": 0.1, "saturation": 0})
    assert 128 < out[0] <= 255


def test_reorder_hash_pin_verified_restore_forks_new_version() -> None:
    d1 = create_design_document("d", "p", "STE", {"L": 90, "W": 40, "H": 150}, "SBS", 350)
    restored = reorder_from_snapshot(d1, {"pinnedVersionHash": d1["versionHash"], "qty": 5000})
    assert restored["version"] == 2
    assert restored["parentVersionHash"] == d1["versionHash"]
    with pytest.raises(DomainError, match="mismatch"):
        reorder_from_snapshot(d1, {"pinnedVersionHash": "wrong", "qty": 1})


def test_diff_detects_material_param_text_and_position_changes() -> None:
    a = create_design_document("d", "p", "STE", {"L": 90, "W": 40, "H": 150}, "SBS", 350)

    def edit(d: dict) -> None:
        d["materials"]["gsm"] = 400
        d["params"]["L"] = 100
        d["panels"] = [
            {
                "panelId": "front",
                "graphics": [],
                "texts": [
                    {
                        "id": "t1", "role": "brand", "text": "NEW", "x": 12, "y": 12, "fontSizeMm": 6,
                        "fontFamily": "Inter", "anchor": "start", "color": "#000",
                    }
                ],
                "finishes": [],
            }
        ]  # fmt: skip

    b = bump_version(a, edit)
    df = diff_documents(a, b)
    assert df["materialChanged"]
    assert df["paramsChanged"] == ["L"]
    assert any(c["field"] == "added" and c["textId"] == "t1" for c in df["textChanges"])
    assert any(c["field"] == "deleted" and c["textId"] == "t1" for c in diff_documents(b, a)["textChanges"])


def test_comments_mentions_extracted_anchors_validated_resolve_guarded() -> None:
    assert extract_mentions("hey @priya and @design-lead, cc @priya") == ["priya", "design-lead"]
    c = post_comment(
        {
            "id": "c1", "designVersionHash": "h", "authorId": "u1", "body": "Foil looks thin @priya",
            "anchor": {"kind": "panel2d", "panelId": "front", "x": 10, "y": 20}, "createdAtIso": "now",
        }
    )  # fmt: skip
    assert c["mentions"] == ["priya"]
    with pytest.raises(DomainError):
        post_comment({**c, "id": "c2", "body": "x", "anchor": {"kind": "panel2d"}})
    r = resolve_comment(c, "u2")
    assert r["status"] == "resolved"
    with pytest.raises(DomainError):
        resolve_comment(r, "u2")


def test_approvals_role_gated_append_only_latest_wins() -> None:
    trail: list = []
    with pytest.raises(DomainError):
        record_approval(
            trail,
            {
                "decision": "approved",
                "designVersionHash": "h",
                "actorId": "v",
                "actorRole": "Viewer",
                "atIso": "t",
            },
        )
    trail = record_approval(
        trail,
        {
            "decision": "changes-requested", "designVersionHash": "h", "actorId": "e", "actorRole": "Editor",
            "note": "fix kerning", "atIso": "t1",
        },
    )  # fmt: skip
    trail = record_approval(
        trail,
        {
            "decision": "approved",
            "designVersionHash": "h",
            "actorId": "o",
            "actorRole": "Owner",
            "atIso": "t2",
        },
    )
    assert len(trail) == 2
    assert latest_decision(trail, "h") == "approved"
    assert latest_decision(trail, "other") is None


def test_credit_ledger_double_entry_overdraft_refused_balance_derived() -> None:
    led: list = []
    led = grant_credits(led, "org1", "subscription_grant", PLANS["PRO"]["monthlyCredits"], "e1")
    assert balance_of(led, "org1") == 500
    led = spend_credits(led, "org1", "generation", "job1", "e2")
    led = spend_credits(led, "org1", "render", "job2", "e3")
    assert balance_of(led, "org1") == 488
    assert balance_of(led, "org2") == 0, "orgs isolated"
    with pytest.raises(DomainError, match="insufficient"):
        spend_credits([], "org2", "export", "j", "e9")
    # The TS test uses led[led.indexOf(e) - 1]?.balanceAfter ?? 0 for the previous balance.
    for i, e in enumerate(led):
        previous = led[i - 1]["balanceAfter"] if i > 0 else 0
        assert e["balanceAfter"] == e["credit"] - e["debit"] + previous


def test_commission_5pct_default_guardrails() -> None:
    assert commission_inr(14.5, 5000) == 3625
    with pytest.raises(DomainError):
        commission_inr(10, 100, 25)


def test_funnel_rates_sane() -> None:
    rates = conversion_rates(
        {"projects": 100, "designs": 80, "exports": 40, "rfqs": 20, "quotes": 12, "orders": 6}
    )
    assert rates[0]["pct"] == 80
    assert rates[-1]["pct"] == 50


def pack_event(pack_code: str, amount_paise: int, currency: str, payment_ref: str) -> dict:
    return {
        "kind": "credit_pack", "orgId": "o", "packCode": pack_code, "amountPaise": amount_paise,
        "currency": currency, "paymentRef": payment_ref,
    }  # fmt: skip


def plan_paid_event(plan_code: str, subscription_ref: str, payment_ref: str) -> dict:
    return {
        "kind": "plan_paid", "orgId": "o", "planCode": plan_code, "subscriptionRef": subscription_ref,
        "paymentRef": payment_ref,
    }  # fmt: skip


def test_payments_packs_and_plans_map_to_ledger_grants_and_plan_changes() -> None:
    free = {"planCode": "FREE", "subscriptionRef": None}
    pack = apply_payment(free, pack_event("CREDITS_100", 49900, "inr", "pi_1"))
    assert pack == {
        "planCode": "FREE",
        "subscriptionRef": None,
        "grant": {"reason": "purchase", "amount": 100, "refId": "pi_1"},
    }
    with pytest.raises(DomainError, match="price is 49900"):
        apply_payment(free, pack_event("CREDITS_100", 100, "INR", "pi_2"))
    with pytest.raises(DomainError, match="INR"):
        apply_payment(free, pack_event("CREDITS_100", 49900, "USD", "pi_3"))
    with pytest.raises(DomainError, match="unknown credit pack"):
        apply_payment(free, pack_event("NOPE", 1, "INR", "pi_4"))

    pro = apply_payment(free, plan_paid_event("PRO", "sub_1", "in_1"))
    assert pro == {
        "planCode": "PRO",
        "subscriptionRef": "sub_1",
        "grant": {"reason": "subscription_grant", "amount": PLANS["PRO"]["monthlyCredits"], "refId": "in_1"},
    }
    with pytest.raises(DomainError, match="not a paid plan"):
        apply_payment(free, plan_paid_event("FREE", "s", "p"))

    on_pro = {"planCode": "PRO", "subscriptionRef": "sub_2"}
    stale = apply_payment(on_pro, {"kind": "plan_ended", "orgId": "o", "subscriptionRef": "sub_1"})
    assert stale["planCode"] == "PRO"
    assert "not the org's active subscription" in stale.get("ignored", "")
    ended = apply_payment(on_pro, {"kind": "plan_ended", "orgId": "o", "subscriptionRef": "sub_2"})
    assert ended == {"planCode": "FREE", "subscriptionRef": None}

    with pytest.raises(DomainError, match="exactly one"):
        checkout_item()
    with pytest.raises(DomainError, match="exactly one"):
        checkout_item("CREDITS_100", "PRO")
    assert grant_credits([], "o", "purchase", 5, "e1", "pi_9")[0]["refId"] == "pi_9"
