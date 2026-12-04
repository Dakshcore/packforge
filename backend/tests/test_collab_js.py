"""The JavaScript helpers the collab port uses (collab/_js.py and shared/js.py), checked against Node.

Fixtures come from tools/dump_collab_fixtures.mjs.
"""

import json
import math

import pytest

from app.domain.collab._js import (
    OBJECT_PROTOTYPE_NAMES,
    InheritedValue,
    js_get,
    js_strict_equals,
)
from app.domain.shared.js import (
    JS_WHITESPACE,
    UNDEFINED,
    js_json_number,
    js_math_max,
    js_math_min,
    js_number_to_string,
    js_string,
    js_trim,
    js_truthy,
)
from tests.helpers import load_fixture

FIXTURE = load_fixture("collab_js.json")


def number(spelling: str) -> float:
    """Number(spelling) for the spellings the fixture uses ("NaN", "-0", "Infinity", ...)."""
    return float(spelling)


def exact(x: float) -> str:
    """Like the fixture: -0 written as "-0", everything else as String(x)."""
    return "-0" if x == 0 and math.copysign(1.0, x) < 0 else js_number_to_string(x)


def test_object_prototype_names_match_node() -> None:
    expected = {
        case["name"]: case["functionName"] if case["type"] == "function" else None
        for case in FIXTURE["prototypeNames"]
    }
    assert OBJECT_PROTOTYPE_NAMES == expected


def test_trim_removes_exactly_what_javascript_removes() -> None:
    """Every UTF-16 code unit, U+0000 to U+FFFF (lone surrogates included)."""
    trimmed = set(FIXTURE["trimmedCodeUnits"])
    assert {ord(c) for c in JS_WHITESPACE} == trimmed
    for unit in range(0x10000):
        assert (js_trim(chr(unit)) == "") == (unit in trimmed), hex(unit)


def test_str_strip_would_be_wrong() -> None:
    """Why js_trim exists: Python's strip() disagrees with JavaScript on these."""
    assert "\x1c".strip() == "" and js_trim("\x1c") == "\x1c"
    assert "\x85".strip() == "" and js_trim("\x85") == "\x85"
    assert "﻿".strip() == "﻿" and js_trim("﻿") == ""


@pytest.mark.parametrize("case", FIXTURE["trim"], ids=lambda case: repr(case["input"]))
def test_trim_matches_node(case: dict) -> None:
    assert js_trim(case["input"]) == case["result"]


@pytest.mark.parametrize("case", FIXTURE["string"], ids=lambda case: case["json"])
def test_string_matches_node(case: dict) -> None:
    assert js_string(json.loads(case["json"])) == case["result"]


def test_string_of_undefined() -> None:
    assert js_string(UNDEFINED) == "undefined"
    assert js_string([None, UNDEFINED, 1]) == ",,1"


@pytest.mark.parametrize("case", FIXTURE["strictEquals"], ids=lambda case: f"{case['a']} === {case['b']}")
def test_strict_equals_matches_node(case: dict) -> None:
    assert js_strict_equals(json.loads(case["a"]), json.loads(case["b"])) is case["result"]


def test_strict_equals_with_undefined_and_identity() -> None:
    assert js_strict_equals(UNDEFINED, UNDEFINED)
    assert not js_strict_equals(UNDEFINED, None)
    assert not js_strict_equals(None, UNDEFINED)
    same: dict = {}
    assert js_strict_equals(same, same)
    assert not js_strict_equals(math.nan, math.nan)


@pytest.mark.parametrize("case", FIXTURE["minMax"], ids=lambda case: f"{case['a']},{case['b']}")
def test_max_and_min_match_node(case: dict) -> None:
    a, b = number(case["a"]), number(case["b"])
    assert exact(js_math_max(a, b)) == case["max"]
    assert exact(js_math_min(a, b)) == case["min"]


@pytest.mark.parametrize("case", FIXTURE["responseNumbers"], ids=lambda case: case["spelling"])
def test_js_number_makes_json_dumps_write_what_json_stringify_writes(case: dict) -> None:
    """What FastAPI would write for the value (json.dumps), against Express (JSON.stringify).

    Exception, which js_json_number cannot fix: below 0.0001 Python writes e-notation
    with a two-digit exponent ("1e-05", "1e-07") where JavaScript writes
    "0.00001" and "1e-7". Same number, different text.
    """
    value = js_json_number(float(case["spelling"]))
    if 0 < abs(value) < 1e-4:
        assert json.loads(json.dumps(value)) == json.loads(case["json"])
    else:
        assert json.dumps(value) == case["json"]


def test_js_number_leaves_ints_and_non_finite_alone() -> None:
    assert js_json_number(5) == 5 and type(js_json_number(5)) is int
    assert math.isnan(js_json_number(math.nan))
    assert js_json_number(math.inf) == math.inf
    assert type(js_json_number(6.3)) is float


def test_js_get_finds_own_entries_then_inherited_names() -> None:
    table = {"FREE": 1, "constructor": 2}
    assert js_get(table, "FREE") == 1
    assert js_get(table, "constructor") == 2  # an own key shadows the inherited one
    assert js_get(table, "missing") is None
    inherited = js_get(table, "toString")
    assert isinstance(inherited, InheritedValue)
    assert inherited == {"name": "toString"}
    proto = js_get(table, "__proto__")
    assert isinstance(proto, InheritedValue) and proto == {}
    # Truthy in JavaScript, even the empty one: never test it with Python's `not`.
    assert js_truthy(proto)


def test_inherited_names_match_the_shared_list() -> None:
    from app.domain.shared.js import OBJECT_PROTOTYPE_KEYS

    assert set(OBJECT_PROTOTYPE_NAMES) == OBJECT_PROTOTYPE_KEYS
