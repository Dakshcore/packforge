"""JavaScript behaviour only the collab port needs (the shared helpers are in app/domain/shared/js.py).

    JavaScript              Python here              why not the obvious Python
    PLANS[code]             js_get(PLANS, code)      JS objects also "have" constructor, toString, ...
    a === b, a !== b        js_strict_equals(a, b)   True == 1 in Python; {} === {} is false in JS

UNDEFINED and js_string (String(v)) live in app/domain/shared/js.py.

OBJECT_PROTOTYPE_NAMES has the same keys as shared.js's OBJECT_PROTOTYPE_KEYS, plus
the `.name` each inherited value has (tests/test_collab_js.py checks they agree).
"""

from collections.abc import Mapping
from typing import Any, Final

from app.domain.shared.js import UNDEFINED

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
