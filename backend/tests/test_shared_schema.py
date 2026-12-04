"""The schema validator, the brief schema and the constants
(packages/shared/test/validator.test.ts and brief.test.ts, plus fixtures from the TS code)."""

import json

import pytest

from app.domain import shared
from app.domain.shared import BRIEF_SCHEMA, detect_brief_conflicts, validate_against_schema, validate_brief
from app.domain.shared.js import js_stringify
from tests.helpers import load_fixture

FIXTURE = load_fixture("shared_schema.json")

VALID = {
    "productName": "Ashwagandha Gummies 60ct",
    "category": "supplement",
    "dimensions": {"lMm": 90, "wMm": 40, "hMm": 150},
    "fragile": False,
    "storage": "ambient",
    "channel": "retail_shelf",
    "targetUnitCostInr": 18,
    "quantityTiers": [100, 500, 1000],
    "style": {"minimalism": 35, "moodChips": ["ayurvedic", "premium"], "styleTransferOnly": True},
    "clarifications": [],
}


# --- ported from validator.test.ts ---


def test_nested_required_and_additional_properties() -> None:
    schema = {
        "type": "object",
        "required": ["a"],
        "additionalProperties": False,
        "properties": {"a": {"type": "number"}},
    }
    assert any(i["keyword"] == "required" for i in validate_against_schema({}, schema))
    assert any(
        i["keyword"] == "additionalProperties" for i in validate_against_schema({"a": 1, "b": 2}, schema)
    )
    assert validate_against_schema({"a": 1}, schema) == []


def test_enum_bounds_min_items() -> None:
    assert any(
        i["keyword"] == "enum" for i in validate_against_schema("z", {"type": "string", "enum": ["x", "y"]})
    )
    number = {"type": "number", "minimum": 0, "maximum": 10}
    assert any(i["keyword"] == "minimum" for i in validate_against_schema(-1, number))
    assert any(i["keyword"] == "maximum" for i in validate_against_schema(11, number))
    array = {"type": "array", "minItems": 2, "items": {"type": "number"}}
    assert any(i["keyword"] == "minItems" for i in validate_against_schema([1], array))
    assert any("[0]" in i["path"] for i in validate_against_schema(["a", 2], array))


# --- ported from brief.test.ts ---


def test_valid_brief_passes_schema() -> None:
    assert validate_brief(VALID)["ok"] is True


def test_bad_category_and_negative_cost_fail_with_paths() -> None:
    result = validate_brief({**VALID, "category": "weapons", "targetUnitCostInr": -5})
    assert result["ok"] is False
    paths = {issue["path"] for issue in result["errors"]}
    assert {"$.category", "$.targetUnitCostInr"} <= paths


def test_oversize_fill_volume_triggers_clarification() -> None:
    result = validate_brief({**VALID, "fillVolumeMl": 500})
    assert result["ok"] is True
    conflicts = detect_brief_conflicts(result["value"])
    assert conflicts and "500 ml" in conflicts[0]


def test_string_length_bounds_enforced() -> None:
    assert validate_brief({**VALID, "productName": ""})["ok"] is False


# --- against the TS output ---


def test_brief_schema_is_the_same() -> None:
    assert js_stringify(BRIEF_SCHEMA) == FIXTURE["briefSchema"]


@pytest.mark.parametrize("case", FIXTURE["validateBrief"], ids=lambda case: case["name"])
def test_validate_brief_matches_typescript(case: dict) -> None:
    assert validate_brief(json.loads(case["json"])) == case["result"]


@pytest.mark.parametrize(
    "case",
    FIXTURE["validateAgainstSchema"],
    ids=lambda case: f"{json.dumps(case['schema'])[:40]} {case['json']}",
)
def test_validator_matches_typescript(case: dict) -> None:
    assert validate_against_schema(json.loads(case["json"]), case["schema"]) == case["issues"]


@pytest.mark.parametrize("case", FIXTURE["detectBriefConflicts"], ids=lambda case: case["name"])
def test_brief_conflicts_match_typescript(case: dict) -> None:
    assert detect_brief_conflicts(json.loads(case["json"])) == case["conflicts"]


def test_constants_are_the_same() -> None:
    expected = json.loads(FIXTURE["constants"])
    ours = {name: getattr(shared, name) for name in expected}
    assert js_stringify(ours) == FIXTURE["constants"]
