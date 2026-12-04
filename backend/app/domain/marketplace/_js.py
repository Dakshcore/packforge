"""JavaScript behaviour the marketplace code needs that app/domain/shared/js.py does not cover yet.

Kept private to this package so the parallel ports don't edit shared/js.py at
the same time; candidates to move there later.

    JavaScript             Python here          why not the obvious Python
    Math.sin(x) etc.       js_sin(x) etc.       math.sin(inf) and math.asin(1.5) raise ValueError;
                                                JavaScript returns NaN and carries on
    Math.max(a, b)         js_math_max(a, b)    max(0, nan) is 0 in Python; Math.max(0, NaN) is NaN
    Math.min(a, b)         js_math_min(a, b)    the same for min
    a / b                  js_divide(a, b)      1 / 0 raises ZeroDivisionError; JavaScript gives Infinity
    (any number)           js_number(x)         a Python int is exact at any size; JavaScript rounds
                                                integers beyond 2**53 when it reads them
    s.trim()               js_trim(s)           str.strip() removes a different set of characters
    arr.sort(compare)      js_sort(arr, cmp)    sorted() takes a key, not a comparator; see js_sort

Note on last-bit differences: Python's math.sin/cos/asin come from the C
library (glibc), while Node's Math.sin/cos/asin come from V8's own code. They
agree to within one unit in the last place, but not always bit for bit
(measured in PORTING_NOTES.md, "Prompt 4b"). These helpers do not try to hide
that; they only make the NaN/Infinity cases behave like JavaScript.
"""

import math
from collections.abc import Callable, Iterable
from functools import cmp_to_key

from app.domain.shared.js import to_js_number

# --- numbers ---


def js_number(value: int | float) -> float:
    """The 64-bit float JavaScript would hold for this JSON number.

    Python reads "9007199254740993" as that exact int; JavaScript reads it as
    9007199254740992.0. Converting before comparing or doing arithmetic makes
    Python see the same value JavaScript sees. Ints up to 2**53 are unchanged.
    """
    return float(to_js_number(value))


def js_divide(a: float, b: float) -> float:
    """a / b with JavaScript's rules for zero: 1/0 is Infinity, -1/0 is -Infinity, 0/0 is NaN."""
    if b == 0:
        if a == 0 or math.isnan(a):
            return math.nan
        # The sign of the result follows the signs of both operands, -0.0 included.
        negative = (math.copysign(1.0, a) < 0) != (math.copysign(1.0, b) < 0)
        return -math.inf if negative else math.inf
    return a / b


def js_math_max(*values: float) -> float:
    """Math.max: NaN if any argument is NaN; +0 counts as larger than -0."""
    if any(math.isnan(value) for value in values):
        return math.nan
    result = -math.inf
    for value in values:
        if value > result or (value == 0 and result == 0 and math.copysign(1.0, result) < 0):
            result = value
    return result


def js_math_min(*values: float) -> float:
    """Math.min: NaN if any argument is NaN; -0 counts as smaller than +0."""
    if any(math.isnan(value) for value in values):
        return math.nan
    result = math.inf
    for value in values:
        if value < result or (value == 0 and result == 0 and math.copysign(1.0, value) < 0):
            result = value
    return result


# Python's math functions raise ValueError where JavaScript's return NaN.


def js_sin(x: float) -> float:
    """Math.sin: NaN for ±Infinity (math.sin raises)."""
    return math.nan if math.isinf(x) else math.sin(x)


def js_cos(x: float) -> float:
    """Math.cos: NaN for ±Infinity (math.cos raises)."""
    return math.nan if math.isinf(x) else math.cos(x)


def js_asin(x: float) -> float:
    """Math.asin: NaN outside -1..1 (math.asin raises)."""
    return math.nan if abs(x) > 1 else math.asin(x)


def js_sqrt(x: float) -> float:
    """Math.sqrt: NaN for negative numbers (math.sqrt raises). sqrt(-0) is -0 in both."""
    return math.nan if x < 0 else math.sqrt(x)


# --- strings ---

# What String.prototype.trim removes: the ECMAScript WhiteSpace and
# LineTerminator characters. Python's str.strip() differs: it also removes
# U+001C..U+001F and U+0085, and keeps U+FEFF (the byte-order mark).
JS_WHITESPACE = "\t\n\v\f\r                  　﻿"


def js_trim(text: str) -> str:
    """String.prototype.trim()."""
    return text.strip(JS_WHITESPACE)


# --- arrays ---


def js_sort[T](items: Iterable[T], compare: Callable[[T, T], float]) -> list[T]:
    """A sorted copy, as `array.sort(compare)` would order it (JavaScript sorts in place).

    JavaScript sorts with a comparator: negative means "a before b". Python's
    sorted() wants a key, and functools.cmp_to_key turns one into the other.
    Both sorts are stable, and Python asks only "is compare(a, b) < 0?", which
    is exactly the question V8 asks. A comparator result of NaN therefore
    means "not before" in both, which is what the JavaScript spec says (NaN
    counts as 0, "equal").

    For a comparator that orders consistently, every stable sort gives the same
    result, so this matches Node exactly. A comparator that returns NaN for
    some pairs is not consistent (NaN is "equal" to everything, while the other
    values are ordered), and then the result depends on which pairs the
    algorithm happens to compare. CPython 3.12 and Node 22's V8 compare the
    same pairs for fewer than 64 items (both: one run, then binary insertion),
    and Node 26 agrees from 8 to 63 items; outside that range they can differ.
    PORTING_NOTES.md, "Prompt 4b", has the measurements.
    """
    return sorted(items, key=cmp_to_key(compare))
