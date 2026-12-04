"""JavaScript behaviour only the marketplace code needs (the shared helpers are in app/domain/shared/js.py).

    JavaScript             Python here          why not the obvious Python
    Math.sin(x) etc.       js_sin(x) etc.       math.sin(inf) and math.asin(1.5) raise ValueError;
                                                JavaScript returns NaN and carries on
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
