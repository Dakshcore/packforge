"""JavaScript behaviour only the collab port needs (the shared helpers are in app/domain/shared/js.py).

    JavaScript              Python here              why not the obvious Python
    undefined               UNDEFINED / missing key  Python has one None; JavaScript has null AND undefined
    PLANS[code]             js_get(PLANS, code)      JS objects also "have" constructor, toString, ...
    String(v), "x " + v     js_string(v)             str(None) is "None"; JavaScript says "null"/"undefined"
    a === b, a !== b        js_strict_equals(a, b)   True == 1 in Python; {} === {} is false in JS

How undefined is represented: a key that JavaScript would hold as `undefined`
is simply left out of the dict, exactly as JSON.stringify leaves it out. Where
a function has to tell "missing" apart from null while reading a value, it
reads with `d.get(key, UNDEFINED)`.

OBJECT_PROTOTYPE_NAMES has the same keys as shared.js's OBJECT_PROTOTYPE_KEYS, plus
the `.name` each inherited value has (tests/test_collab_js.py checks they agree).
"""

from collections.abc import Mapping
from typing import Any, Final

from app.domain.shared.js import js_number_to_string


class _Undefined:
    """JavaScript's `undefined`, for the few places that must tell it apart from null (None)."""

    _instance: "_Undefined | None" = None

    def __new__(cls) -> "_Undefined":
        if cls._instance is None:
            cls._instance = super().__new__(cls)
        return cls._instance

    def __repr__(self) -> str:
        return "UNDEFINED"

    def __bool__(self) -> bool:
        return False


UNDEFINED: Final = _Undefined()


# --- object lookups ---

# Every name a plain JavaScript object inherits from Object.prototype, with the
# `.name` of the value found there. All are functions except __proto__, which
# gives Object.prototype itself (an object without a name). Checked against
# Node by the collab_js.json fixture.
OBJECT_PROTOTYPE_NAMES: Final[dict[str, str | None]] = {
    "constructor": "Object",  # the Object function
    "__defineGetter__": "__defineGetter__",
    "__defineSetter__": "__defineSetter__",
    "hasOwnProperty": "hasOwnProperty",
    "__lookupGetter__": "__lookupGetter__",
    "__lookupSetter__": "__lookupSetter__",
    "isPrototypeOf": "isPrototypeOf",
    "propertyIsEnumerable": "propertyIsEnumerable",
    "toString": "toString",
    "valueOf": "valueOf",
    "__proto__": None,
    "toLocaleString": "toLocaleString",
}


class InheritedValue(dict[str, Any]):
    """What `table[key]` gives in JavaScript when `key` is an inherited name such as "constructor".

    In JavaScript, `PLANS["constructor"]` is not undefined: it is the Object
    function, which is truthy, so a check like `if (!plan) throw ...` lets it
    through. Reading a field off it (`plan.code`, `plan.monthlyInr`) gives
    undefined, except `.name`, which functions have.

    This stand-in holds just that: {"name": "Object"} for "constructor",
    {"name": "toString"} for "toString", and {} for "__proto__". Every other
    key is missing, which is how this port writes undefined. Check for it with
    `isinstance(value, InheritedValue)`, never with truthiness: {} is falsy
    in Python but every JavaScript object or function is truthy.
    """

    def __init__(self, key: str) -> None:
        function_name = OBJECT_PROTOTYPE_NAMES[key]
        super().__init__({} if function_name is None else {"name": function_name})
        self.key = key

    def __repr__(self) -> str:
        return f"InheritedValue({self.key!r})"


def js_get[V](table: Mapping[str, V], key: str) -> V | InheritedValue | None:
    """`table[key]` on a JavaScript object literal: own entry, inherited stand-in, or None (undefined)."""
    if key in table:
        return table[key]
    if key in OBJECT_PROTOTYPE_NAMES:
        return InheritedValue(key)
    return None


# --- strings ---


def js_string(value: Any) -> str:
    """String(value): what `"text " + value` prints, for JSON-like values and UNDEFINED.

    null -> "null", undefined -> "undefined", true -> "true", 45.0 -> "45",
    [1, [2, null]] -> "1,2,", {...} -> "[object Object]".
    """
    if value is UNDEFINED:
        return "undefined"
    if value is None:
        return "null"
    if value is True:
        return "true"
    if value is False:
        return "false"
    if isinstance(value, str):
        return value
    if isinstance(value, int | float):
        return js_number_to_string(value)
    if isinstance(value, list | tuple):
        # Array.prototype.join writes null and undefined items as empty strings.
        return ",".join("" if item is None or item is UNDEFINED else js_string(item) for item in value)
    if isinstance(value, dict):
        return "[object Object]"
    raise TypeError(f"no JavaScript string for {type(value).__name__}")


# --- comparisons ---


def _is_number(value: Any) -> bool:
    return isinstance(value, int | float) and not isinstance(value, bool)


def js_strict_equals(a: Any, b: Any) -> bool:
    """a === b for JSON-like values and UNDEFINED.

    Numbers compare by value (1 === 1.0, 0 === -0, NaN !== NaN); a boolean never
    equals a number (Python says True == 1); null and undefined differ; objects
    and arrays are equal only if they are the same object (Python's == compares
    their contents).
    """
    if a is UNDEFINED or b is UNDEFINED:
        return a is b
    if isinstance(a, dict | list) or isinstance(b, dict | list):
        return a is b
    if _is_number(a) and _is_number(b):
        return a == b
    return type(a) is type(b) and a == b
