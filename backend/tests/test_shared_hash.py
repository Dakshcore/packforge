"""The version hash and the JavaScript helpers, checked against the TS code's own output.

Fixtures come from tools/dump_shared_fixtures.mjs, which runs packages/shared.
"""

import json
import math
import struct
import time

import pytest
from pydantic import BaseModel

from app.domain.shared import canonical_hash, fnv1a
from app.domain.shared.js import (
    is_array_index,
    js_clone,
    js_keys,
    js_length,
    js_math_ceil,
    js_math_floor,
    js_math_round,
    js_number_to_string,
    js_stringify,
    js_to_fixed,
    js_truthy,
)
from tests.helpers import load_fixture

FIXTURE = load_fixture("shared_hash.json")


@pytest.mark.parametrize("case", FIXTURE["json"], ids=lambda case: case["name"])
def test_json_stringify_and_hash_match_typescript(case: dict) -> None:
    # Each side parses the same JSON text, as the API does with request bodies and database rows.
    value = json.loads(case["json"])
    assert js_stringify(value) == case["stringified"]
    assert canonical_hash(value) == case["hash"]


@pytest.mark.parametrize("case", FIXTURE["fnv1a"], ids=lambda case: case["name"])
def test_fnv1a_matches_typescript(case: dict) -> None:
    assert fnv1a(case["text"]) == case["hash"]


def test_numbers_print_like_javascript() -> None:
    mismatches = []
    for case in FIXTURE["numbers"]:
        (number,) = struct.unpack(">d", bytes.fromhex(case["bits"]))
        if js_number_to_string(number) != case["string"]:
            mismatches.append((case["bits"], number, js_number_to_string(number), case["string"]))
    assert len(FIXTURE["numbers"]) > 1500
    assert mismatches == []


@pytest.mark.parametrize(
    ("number", "expected"),
    [
        (45.0, "45"),
        (45, "45"),
        (0.1, "0.1"),
        (1e21, "1e+21"),
        (1e20, "100000000000000000000"),
        (1e-7, "1e-7"),
        (1e-6, "0.000001"),
        (-0.0, "0"),
        (1.5e-7, "1.5e-7"),
        (2**53 + 1, "9007199254740992"),
        (10**400, "Infinity"),
        (math.nan, "NaN"),
        (-math.inf, "-Infinity"),
        (123456789012345678901, "123456789012345680000"),
    ],
)
def test_number_examples(number: float, expected: str) -> None:
    assert js_number_to_string(number) == expected


def test_booleans_are_not_numbers() -> None:
    with pytest.raises(TypeError):
        js_number_to_string(True)


def test_array_index_keys() -> None:
    assert [k for k in ["0", "7", "10", "4294967294"] if is_array_index(k)] == ["0", "7", "10", "4294967294"]
    assert not any(is_array_index(k) for k in ["01", "-1", "1.5", " 1", "4294967295", "", "٣", "+1", "1e3"])
    assert js_keys({"b": 1, "10": 2, "2": 3, "a": 4}) == ["2", "10", "b", "a"]


def test_models_and_non_json_values_are_refused() -> None:
    class Thing(BaseModel):
        a: int

    with pytest.raises(TypeError, match="plain dict"):
        js_stringify(Thing(a=1))
    with pytest.raises(TypeError):
        js_stringify({1: "int key"})
    with pytest.raises(TypeError):
        js_stringify({"when": time})


def test_js_clone_copies_and_normalises() -> None:
    original = {"b": [1, {"x": 45.0}], "10": -0.0, "n": math.nan, "big": 2**60}
    copy = js_clone(original)
    # 2**60 comes back spelled as JavaScript prints it; it is the same double.
    assert copy == {"10": 0, "b": [1, {"x": 45}], "n": None, "big": 1152921504606847000}
    assert float(copy["big"]) == float(2**60)
    assert list(copy) == ["10", "b", "n", "big"]
    copy["b"][1]["x"] = 1
    assert original["b"][1]["x"] == 45.0


def test_js_length_counts_utf16_units() -> None:
    assert js_length("abc") == 3
    assert js_length("😀") == 2
    assert js_length("é") == 1
    assert js_length("\ud800") == 1


@pytest.mark.parametrize(
    ("x", "expected"),
    [(2.5, 3.0), (-2.5, -2.0), (0.49999999999999994, 0.0), (1.5, 2.0), (-0.6, -1.0), (539.9, 540.0)],
)
def test_math_round_rounds_halves_up(x: float, expected: float) -> None:
    assert js_math_round(x) == expected
    assert math.copysign(1, js_math_round(-0.4)) == -1  # -0, like JavaScript


# (x, x.toFixed(2)) as Node 26 prints them. Ties round away from zero on the
# float's exact value: 0.125 is exact, so it rounds up; 1.005 is stored as
# 1.00499999..., so it rounds down. From 1e21 up toFixed prints String(x).
TO_FIXED_2 = [
    (0.125, "0.13"), (1.005, "1.00"), (2.675, "2.67"), (-0.001, "-0.00"), (-1.125, "-1.13"),
    (1e21, "1e+21"), (1.5e21, "1.5e+21"), (123.456, "123.46"), (0.0, "0.00"), (-0.0, "0.00"),
    (math.nan, "NaN"), (math.inf, "Infinity"), (-math.inf, "-Infinity"), (276.0, "276.00"),
    (0.5, "0.50"), (2.5, "2.50"), (-2.5, "-2.50"), (1e-7, "0.00"), (999.995, "1000.00"),
    (1.255, "1.25"), (8.345, "8.35"), (0.045, "0.04"), (1e20, "100000000000000000000.00"),
    (99999999999999.995, "100000000000000.00"), (-0.005, "-0.01"), (0.005, "0.01"), (5e-324, "0.00"),
]  # fmt: skip


@pytest.mark.parametrize(("x", "expected"), TO_FIXED_2, ids=repr)
def test_to_fixed_matches_node(x: float, expected: str) -> None:
    assert js_to_fixed(x, 2) == expected


def test_to_fixed_other_digit_counts() -> None:
    assert js_to_fixed(1.5, 0) == "2"
    assert js_to_fixed(2.5, 0) == "3"  # Python's f"{2.5:.0f}" is "2"
    assert len(js_to_fixed(1e20, 100)) == 21 + 1 + 100


@pytest.mark.parametrize(
    ("x", "ceil", "floor"),
    [
        (0.1, 1.0, 0.0),
        (-0.1, -0.0, -1.0),
        (1.0000001, 2.0, 1.0),
        (842.3, 843.0, 842.0),
        (1e300, 1e300, 1e300),
    ],
)
def test_math_ceil_and_floor_return_floats(x: float, ceil: float, floor: float) -> None:
    assert (js_math_ceil(x), js_math_floor(x)) == (ceil, floor)
    assert type(js_math_ceil(x)) is float and type(js_math_floor(x)) is float


def test_math_ceil_and_floor_pass_infinity_and_nan_through() -> None:
    # math.floor raises OverflowError / ValueError for these.
    assert js_math_floor(math.inf) == math.inf and js_math_ceil(-math.inf) == -math.inf
    assert math.isnan(js_math_floor(math.nan)) and math.isnan(js_math_ceil(math.nan))


def test_truthiness_follows_javascript() -> None:
    assert [js_truthy(v) for v in [{}, [], "0", -1, math.inf]] == [True] * 5
    assert [js_truthy(v) for v in [None, False, 0, 0.0, -0.0, math.nan, ""]] == [False] * 7


def test_large_document_hashes_in_reasonable_time() -> None:
    """A document with 1 MB of SVG text: the pure-Python FNV loop is the slow part."""
    doc = {"panels": [{"graphics": [{"svg": "<path d='M0 0L1 1'/>" * 50_000}]}]}
    start = time.perf_counter()
    canonical_hash(doc)
    assert time.perf_counter() - start < 2.0
