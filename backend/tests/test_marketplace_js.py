"""The JavaScript-behaviour helpers the marketplace code uses (marketplace/_js.py and shared/js.py)."""

import math

import pytest

from app.domain.marketplace._js import (
    js_asin,
    js_cos,
    js_sin,
    js_sort,
    js_sqrt,
)
from app.domain.shared.js import js_div, js_double, js_math_max, js_math_min, js_trim


def is_negative_zero(x: float) -> bool:
    return x == 0 and math.copysign(1.0, x) < 0


def test_math_functions_return_nan_instead_of_raising() -> None:
    assert math.isnan(js_sin(math.inf))
    assert math.isnan(js_cos(-math.inf))
    assert math.isnan(js_asin(1.0000000000000002))
    assert math.isnan(js_asin(-2))
    assert math.isnan(js_sqrt(-1e-300))
    assert is_negative_zero(js_sqrt(-0.0))
    assert math.isnan(js_sin(math.nan))
    assert js_asin(1) == math.pi / 2
    assert js_sqrt(4) == 2


def test_divide_by_zero() -> None:
    assert js_div(1, 0) == math.inf
    assert js_div(-1, 0) == -math.inf
    assert js_div(1, -0.0) == -math.inf
    assert js_div(-1, -0.0) == math.inf
    assert math.isnan(js_div(0, 0))
    assert math.isnan(js_div(math.nan, 0))
    assert js_div(math.inf, 0) == math.inf
    assert js_div(1, 4) == 0.25


def test_max_and_min_propagate_nan_and_order_signed_zeros() -> None:
    assert math.isnan(js_math_max(0, math.nan))
    assert math.isnan(js_math_min(math.nan, 1))
    assert max(0, math.nan) == 0  # why the helper exists
    assert not is_negative_zero(js_math_max(-0.0, 0))
    assert not is_negative_zero(js_math_max(0, -0.0))
    assert is_negative_zero(js_math_min(0, -0.0))
    assert is_negative_zero(js_math_min(-0.0, 0))
    assert js_math_max() == -math.inf
    assert js_math_min() == math.inf
    assert js_math_max(0, -3, 2.5) == 2.5
    assert js_math_min(1, 6 / 7) == 6 / 7


def test_number_rounds_big_integers_like_javascript() -> None:
    assert js_double(9007199254740993) == 9007199254740992.0
    assert js_double(28) == 28.0
    assert js_double(10**400) == math.inf
    with pytest.raises(TypeError):
        js_double(True)


@pytest.mark.parametrize(
    ("text", "trimmed"),
    [
        ("  x  ", "x"),
        ("\t\n\v\f\r x  　", "x"),
        ("﻿x﻿", "x"),  # Python's strip() keeps the byte-order mark
        ("     ", ""),
        ("\x1cx\x1f", "\x1cx\x1f"),  # Python's strip() removes these, JavaScript keeps them
        ("\x85x", "\x85x"),
        ("​x", "​x"),  # zero-width space is not whitespace
        ("᠎x", "᠎x"),  # neither is the Mongolian vowel separator (since Unicode 6.3)
    ],
)
def test_trim_uses_javascript_whitespace(text: str, trimmed: str) -> None:
    assert js_trim(text) == trimmed


def test_sort_is_stable_and_treats_nan_as_equal() -> None:
    items = [("a", 1.0), ("b", 2.0), ("c", 1.0), ("d", 2.0)]
    assert [k for k, _ in js_sort(items, lambda x, y: y[1] - x[1])] == ["b", "d", "a", "c"]
    # All NaN: every pair is "equal", so the input order stays.
    nan_items = [(str(i), math.nan) for i in range(10)]
    assert js_sort(nan_items, lambda x, y: y[1] - x[1]) == nan_items
    # V8's trace for this input (no NaN): the same pairs end up in the same order.
    assert js_sort([3, 1, 2, 5, 4, 9, 8, 7, 6, 0], lambda x, y: y - x) == [9, 8, 7, 6, 5, 4, 3, 2, 1, 0]
