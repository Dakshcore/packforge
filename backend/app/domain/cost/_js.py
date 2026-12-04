"""JavaScript number and object behaviour the cost model depends on (not in app/domain/shared/js.py yet).

JavaScript             Python here            why not the obvious Python
a / b                  js_div(a, b)           Python raises ZeroDivisionError; JavaScript gives
                                              Infinity, -Infinity or NaN
Math.min / Math.max    js_math_min / _max     Python's min/max ignore NaN depending on argument
                                              order; JavaScript returns NaN if any argument is NaN
a number               js_double(x)           every JavaScript number is a 64-bit float; Python
                                              ints are exact at any size
obj[key]               OBJECT_PROTOTYPE_KEYS  a plain JavaScript object also "has" the names it
                                              inherits ("constructor", "toString", ...)
"""

import math

from app.domain.shared.js import to_js_number

# Every name a plain JavaScript object inherits from Object.prototype
# (Object.getOwnPropertyNames(Object.prototype); checked against Node in
# tests/fixtures/cost_materials.json). `table[name]` finds these on any object
# literal, so `SUBSTRATES["constructor"]` is truthy in the TS code.
OBJECT_PROTOTYPE_KEYS = frozenset(
    {
        "constructor", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
        "toString", "valueOf", "__proto__", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
        "__lookupSetter__",
    }
)  # fmt: skip


def js_double(value: int | float) -> float:
    """The value as a JavaScript number: always a float, huge ints rounded (or infinite) like JavaScript.

    Doing all arithmetic on floats makes every step round exactly as JavaScript's does.
    """
    return float(to_js_number(value))


def js_div(a: float, b: float) -> float:
    """a / b with JavaScript's (IEEE 754) answers for division by zero."""
    if b != 0 or math.isnan(b):
        return a / b
    if a == 0 or math.isnan(a):
        return math.nan  # 0 / 0
    # x / ±0 is ±Infinity; the sign is the product of the two signs (-0 counts as negative).
    return math.copysign(math.inf, a) * math.copysign(1.0, b)


def js_math_min(*values: float) -> float:
    """Math.min: NaN if any argument is NaN; -0 counts as smaller than +0."""
    result = math.inf
    for value in values:
        if math.isnan(value):
            return math.nan
        if value < result or (value == 0 and result == 0 and math.copysign(1.0, value) < 0):
            result = value
    return result


def js_math_max(*values: float) -> float:
    """Math.max: NaN if any argument is NaN; +0 counts as larger than -0."""
    result = -math.inf
    for value in values:
        if math.isnan(value):
            return math.nan
        if value > result or (value == 0 and result == 0 and math.copysign(1.0, value) > 0):
            result = value
    return result
