"""The compliance rule packs (packages/rules/test/compliance.test.ts, plus fixtures from the TS code).

The fixture files hold each input as JSON text and the TS result as JSON text
(tools/dump_rules_fixtures.mjs). The tests run the Python port on the same
input and compare the JSON text character for character, so messages, numbers,
finding order and key order are all checked.
"""

import json
import math
import sys
from collections.abc import Callable
from typing import Any

import pytest

from app.domain.rules import (
    RULESET_VERSION,
    ComplianceInput,
    approve_compliance,
    evaluate_barcode_rules,
    evaluate_compliance,
    evaluate_epr,
    evaluate_fssai,
    evaluate_legal_metrology,
    lm_min_letter_height_mm,
)
from app.domain.rules._js import JS_WHITESPACE, js_trim
from app.domain.shared import DomainError
from app.domain.shared.js import js_number_to_string, js_stringify
from tests.helpers import load_fixture

LEGAL_METROLOGY = load_fixture("rules_legal_metrology.json")
INDIA_FOOD = load_fixture("rules_india_food.json")
EVALUATE = load_fixture("rules_evaluate.json")


def _mark_special_numbers(value: Any) -> Any:
    """NaN, ±Infinity and -0 as {"$num": ...}, as the fixture script writes them (JSON has none of them)."""
    if isinstance(value, float):
        if math.isnan(value):
            return {"$num": "NaN"}
        if math.isinf(value):
            return {"$num": "Infinity" if value > 0 else "-Infinity"}
        if value == 0 and math.copysign(1.0, value) < 0:
            return {"$num": "-0"}
        return value
    if isinstance(value, dict):
        return {key: _mark_special_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mark_special_numbers(item) for item in value]
    return value


def outcome(fn: Callable[[], Any]) -> dict[str, str]:
    """{"result": JSON text} or {"throws": message}, like the fixture script records."""
    try:
        return {"result": js_stringify(_mark_special_numbers(fn()))}
    except DomainError as error:
        return {"throws": str(error)}


def expected(case: dict[str, Any]) -> dict[str, str]:
    return {key: case[key] for key in ("result", "throws") if key in case}


def parse_input(case: dict[str, Any]) -> ComplianceInput:
    return ComplianceInput.model_validate(json.loads(case["input"]))


BASE = ComplianceInput.model_validate(json.loads(EVALUATE["evaluate"][0]["input"]))  # the TS test's BASE


def with_texts(texts: list[Any]) -> ComplianceInput:
    return BASE.model_copy(update={"texts": texts})


# --- ported from compliance.test.ts ---


def test_fully_compliant_food_pack_has_no_blockers_and_drafts_declarations() -> None:
    r = evaluate_compliance(BASE)
    blockers = [f for f in r["findings"] if f["severity"] == "BLOCKER"]
    assert blockers == []
    assert any(d["role"] == "country-of-origin" for d in r["drafted"])
    approved = approve_compliance(r, "user-1", "2026-12-03T00:00:00Z")
    assert approved["approvedByUserId"] == "user-1"


def test_approval_gate_blocked_by_blockers_and_immutable_once_set() -> None:
    broken = evaluate_compliance(with_texts([t for t in BASE.texts if t.role != "mrp"]))
    assert any(f["rule"] == "LM_REQUIRED_MRP" and f["severity"] == "BLOCKER" for f in broken["findings"])
    with pytest.raises(DomainError):
        approve_compliance(broken, "u", "t")
    ok = evaluate_compliance(BASE)
    once = approve_compliance(ok, "u", "t1")
    with pytest.raises(DomainError):
        approve_compliance(once, "u", "t2")


def test_tiny_font_trips_the_letter_height_blocker() -> None:
    tiny = evaluate_compliance(with_texts([t.model_copy(update={"font_size_mm": 0.8}) for t in BASE.texts]))
    assert any(f["rule"] == "LM_MIN_LETTER_HEIGHT" for f in tiny["findings"])


def test_bad_barcode_and_metallized_substrate_are_flagged() -> None:
    bad_barcode = BASE.barcode.model_copy(  # type: ignore[union-attr]
        update={"value": "8901234567891", "height_mm": 8, "magnification": 0.5}
    )
    bad = evaluate_compliance(BASE.model_copy(update={"barcode": bad_barcode}))
    assert any(f["rule"] == "GS1_SPEC" for f in bad["findings"])
    ml = evaluate_compliance(BASE.model_copy(update={"substrate": "MET_PET"}))
    assert any(f["rule"] == "EPR_MLAYER" for f in ml["findings"])
    assert lm_min_letter_height_mm(20000) > lm_min_letter_height_mm(5000)


# --- known bugs, kept on purpose (PORTING_NOTES.md): these tests pin them ---


def test_known_bug_epr_classes_paper_as_flexible_plastic() -> None:
    """The substring pattern /pe|pp|.../ finds "pe" in "paper"."""
    report = evaluate_epr(BASE.model_copy(update={"substrate": "Kraft paper"}))
    assert report["drafted"] == [{"role": "recycling", "text": "EPR: Category II - Flexible plastic"}]
    # Rigid containers made of PET or HDPE are caught by the flexible pattern first.
    for substrate in ("PET bottle", "HDPE jar"):
        drafted = evaluate_epr(BASE.model_copy(update={"substrate": substrate}))["drafted"]
        assert drafted[0]["text"] == "EPR: Category II - Flexible plastic"


def test_known_bug_fssai_nutrition_and_allergens_do_not_block_approval() -> None:
    pack = BASE.model_copy(update={"has_nutrition_panel": False})
    report = evaluate_compliance(pack)
    severities = {f["rule"]: f["severity"] for f in report["findings"]}
    assert severities["FSSAI_NUTRITION"] == "WARN"
    assert severities["FSSAI_ALLERGENS"] == "WARN"
    assert approve_compliance(report, "u", "t")["approvedAt"] == "t"


def test_bad_upca_value_raises_instead_of_reporting() -> None:
    """validateBarcodeSpec throws for UPC-A; the API answers 422 with this message (invalid())."""
    upca = BASE.barcode.model_copy(update={"symbology": "UPCA", "value": "12345"})  # type: ignore[union-attr]
    with pytest.raises(DomainError, match="^UPC-A must be 12 digits$"):
        evaluate_compliance(BASE.model_copy(update={"barcode": upca}))


def test_approval_keeps_the_key_order_of_the_stored_report() -> None:
    # As read back from Postgres (jsonb puts shorter keys first).
    stored = {"drafted": [], "category": "food", "findings": [], "jurisdiction": "IN", "rulesetVersion": "x"}
    approved = approve_compliance(stored, "u", "t")
    assert list(approved) == [*stored, "approvedByUserId", "approvedAt"]
    assert "approvedAt" not in stored  # a new dict; the input is untouched


def test_numbers_in_messages_print_the_javascript_way() -> None:
    report = evaluate_legal_metrology(
        with_texts([t.model_copy(update={"font_size_mm": 1.0}) for t in BASE.texts[:1]])
    )
    assert report["findings"][-1]["message"] == "Font 1mm below 1.5mm minimum for panel area"


# --- against the TS output ---


def test_ruleset_version_matches_typescript() -> None:
    assert RULESET_VERSION == EVALUATE["rulesetVersion"]


def test_js_trim_removes_exactly_what_javascript_removes() -> None:
    # Every UTF-16 code unit, as the fixture script checked them in Node.
    removed = [f"{unit:04x}" for unit in range(0x10000) if js_trim(chr(unit) + "x") == "x"]
    assert removed == LEGAL_METROLOGY["jsTrimRemoves"]
    assert len(JS_WHITESPACE) == len(LEGAL_METROLOGY["jsTrimRemoves"])


def test_python_strip_would_differ() -> None:
    """Why js_trim exists: str.strip() keeps the BOM and removes NEL and \\x1c."""
    bom = "\N{ZERO WIDTH NO-BREAK SPACE}"
    assert (bom + "MRP").strip() != "MRP" and js_trim(bom + "MRP") == "MRP"
    assert "\x85MRP".strip() == "MRP" and js_trim("\x85MRP") == "\x85MRP"


@pytest.mark.parametrize("case", LEGAL_METROLOGY["minLetterHeight"], ids=lambda case: case["area"])
def test_min_letter_height_matches_typescript(case: dict[str, str]) -> None:
    assert js_number_to_string(lm_min_letter_height_mm(float(case["area"]))) == case["height"]


@pytest.mark.parametrize("case", LEGAL_METROLOGY["evaluate"], ids=lambda case: case["name"])
def test_legal_metrology_matches_typescript(case: dict[str, Any]) -> None:
    assert outcome(lambda: evaluate_legal_metrology(parse_input(case))) == expected(case)


@pytest.mark.parametrize("case", INDIA_FOOD["fssai"], ids=lambda case: case["name"])
def test_fssai_matches_typescript(case: dict[str, Any]) -> None:
    assert outcome(lambda: evaluate_fssai(parse_input(case))) == expected(case)


@pytest.mark.parametrize("case", INDIA_FOOD["epr"], ids=lambda case: case["name"])
def test_epr_matches_typescript(case: dict[str, Any]) -> None:
    assert outcome(lambda: evaluate_epr(parse_input(case))) == expected(case)


@pytest.mark.parametrize("case", INDIA_FOOD["barcode"], ids=lambda case: case["name"])
def test_barcode_rules_match_typescript(case: dict[str, Any]) -> None:
    assert outcome(lambda: evaluate_barcode_rules(parse_input(case))) == expected(case)


def test_lowercasing_agrees_with_javascript_where_the_epr_patterns_can_see_it() -> None:
    """The EPR patterns only see a-z, "_" and "-" (anything else matches [^a-z] either way).

    So Python's lower() can stand in for toLowerCase() if both turn exactly the
    same other characters into strings containing those, in the same way.
    """
    ascii_target = set("abcdefghijklmnopqrstuvwxyz_-")
    found = {}
    for cp in range(sys.maxunicode + 1):
        if 0xD800 <= cp <= 0xDFFF:
            continue
        char = chr(cp)
        if char.isascii() and (char.isalpha() or char in "_-"):
            continue
        lower = char.lower()
        if ascii_target.intersection(lower):
            found[f"{cp:x}"] = lower
    assert found == INDIA_FOOD["lowercaseToAscii"]


@pytest.mark.parametrize("case", EVALUATE["evaluate"], ids=lambda case: case["name"])
def test_evaluate_compliance_matches_typescript(case: dict[str, Any]) -> None:
    assert outcome(lambda: evaluate_compliance(parse_input(case))) == expected(case)


@pytest.mark.parametrize("case", EVALUATE["approve"], ids=lambda case: case["name"])
def test_approve_compliance_matches_typescript(case: dict[str, Any]) -> None:
    report = json.loads(case["report"])
    assert outcome(lambda: approve_compliance(report, case["userId"], case["atIso"])) == expected(case)
