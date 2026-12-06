"""JavaScript behaviour that the TypeScript code relies on, reproduced exactly.

The TS code hashes the output of `JSON.stringify`, builds messages by adding
numbers to strings, and measures strings with `.length`. Python's json.dumps,
str() and len() differ from these in small ways that change hashes and
messages, so the ported code uses the helpers here instead:

    JavaScript                     Python here               why not the obvious Python
    JSON.stringify(v)              js_stringify(v)           json.dumps writes 45.0 as "45.0", NaN as "NaN",
                                                             keeps lone surrogates raw, ignores JS key order
    String(n), "x" + n             js_number_to_string(n)    str(45.0) == "45.0", str(1e16) == "1e+16"
    JSON.parse(JSON.stringify(v))  js_clone(v)               copy.deepcopy keeps -0.0, big ints, 45.0 floats
    JSON.parse(text)               js_json_parse(text)       json.loads accepts NaN and Infinity and keeps
                                                             big integers exact (or refuses 4,300+ digits)
    s.length                       js_length(s)              len("😀") == 1, but JavaScript says 2
    s.trim()                       js_trim(s)                str.strip() removes a different set of characters
    Math.round(x)                  js_math_round(x)          round(2.5) == 2 in Python, Math.round(2.5) == 3
    Math.floor(x), Math.ceil(x)    js_math_floor/_ceil(x)    math.floor returns an int, raises on Infinity
    x.toFixed(2)                   js_to_fixed(x, 2)         f"{0.125:.2f}" is "0.12"; JavaScript says "0.13"
    Math.max(a, b)                 js_math_max(a, b)         max(0, nan) is 0 in Python; JavaScript gives NaN
    Math.min(a, b)                 js_math_min(a, b)         the same for min
    a / b                          js_div(a, b)              1 / 0 raises ZeroDivisionError in Python;
                                                             JavaScript gives Infinity
    arithmetic on a number         js_double(x)              Python ints are exact at any size; JavaScript
                                                             rounds every number to a 64-bit float
    a number in a response         js_json_number(x)         FastAPI writes 80.0 as "80.0";
                                                             Express writes "80"
    obj[key] on an object literal  OBJECT_PROTOTYPE_KEYS     JavaScript objects also "have" constructor,
                                                             toString, ... (inherited names)
    if (v)                         js_truthy(v)              {} and [] are false in Python, true in JavaScript
    undefined                      UNDEFINED / missing key   Python has one None; JavaScript has null AND
                                                             undefined
    String(v), "x " + v            js_string(v)              str(None) is "None"; JavaScript says "null"

The values these work on are what Python's `json.loads` produces: dict, list,
str, int, float, bool and None.

How undefined is represented: a key that JavaScript would hold as `undefined`
is simply left out of the dict, exactly as JSON.stringify leaves it out. Where
a function has to tell "missing" apart from null while reading a value, it
reads with `d.get(key, UNDEFINED)`.

Helpers that only one package needs stay in that package's `_js.py`
(collab: inherited-name lookups and ===; marketplace: Math.sin and
friends, and sorting with a comparator).
"""

import decimal
import json
import math
import re
import sys
from array import array
from typing import Any, Final

# The largest integer a JavaScript number holds exactly (Number.MAX_SAFE_INTEGER).
MAX_SAFE_INTEGER = 2**53 - 1


# --- numbers ---


def to_js_number(value: int | float) -> int | float:
    """The value a JavaScript number would hold.

    JavaScript has one number type, a 64-bit float. Python ints are exact at any
    size, so an int beyond 2**53 is rounded to the nearest float, as JavaScript
    does when it reads it, and one too big for a float becomes infinity.
    """
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"not a number: {value!r}")
    if isinstance(value, float) or -MAX_SAFE_INTEGER <= value <= MAX_SAFE_INTEGER:
        return value
    try:
        return float(value)
    except OverflowError:
        return math.inf if value > 0 else -math.inf


def _shortest_digits(x: float) -> tuple[str, int]:
    """For a positive finite x: (digits, n) with x == 0.<digits> × 10**n, as few digits as possible.

    Python's repr() already finds the shortest digits that read back as the same
    float, the same digits JavaScript picks; only the layout differs.
    """
    mantissa, _, exponent_text = repr(x).partition("e")
    exponent = int(exponent_text) if exponent_text else 0
    whole, _, fraction = mantissa.partition(".")
    digits = (whole + fraction).lstrip("0")
    exponent -= len(fraction)  # now x == int(digits) × 10**exponent
    stripped = digits.rstrip("0")
    exponent += len(digits) - len(stripped)
    return stripped, len(stripped) + exponent


def js_number_to_string(value: int | float) -> str:
    """JavaScript's String(number), as used by JSON.stringify and by "text" + number.

    45.0 -> "45", 0.1 -> "0.1", 1e21 -> "1e+21", 1e20 -> "100000000000000000000",
    1e-7 -> "1e-7", 0.000001 -> "0.000001", -0.0 -> "0", nan -> "NaN".
    """
    number = to_js_number(value)
    if isinstance(number, int):
        return str(number)  # exact, and far below 1e21 where JavaScript switches to e-notation
    if math.isnan(number):
        return "NaN"
    if math.isinf(number):
        return "Infinity" if number > 0 else "-Infinity"
    if number == 0:
        return "0"  # also for -0.0
    if number < 0:
        return "-" + js_number_to_string(-number)
    if number.is_integer() and number <= MAX_SAFE_INTEGER:
        return str(int(number))

    # The layout rules of the ECMAScript spec (Number::toString): plain digits
    # between 1e-7 and 1e21, scientific notation outside that range.
    digits, n = _shortest_digits(number)
    k = len(digits)
    if k <= n <= 21:
        return digits + "0" * (n - k)
    if 0 < n <= 21:
        return digits[:n] + "." + digits[n:]
    if -6 < n <= 0:
        return "0." + "0" * -n + digits
    exponent = n - 1
    sign = "+" if exponent >= 0 else "-"
    mantissa = digits if k == 1 else digits[0] + "." + digits[1:]
    return f"{mantissa}e{sign}{abs(exponent)}"


def js_math_round(x: float) -> float:
    """Math.round: halves round up (towards +infinity). Python's round() rounds halves to even."""
    if not math.isfinite(x):
        return x
    floor = math.floor(x)
    result = floor + 1 if x - floor >= 0.5 else floor
    if result == 0 and math.copysign(1.0, x) < 0:
        return -0.0  # Math.round(-0.4) is -0, which prints as "0" anyway
    return float(result)


def js_math_floor(x: float) -> float:
    """Math.floor. Python's math.floor returns an int and raises on Infinity or NaN; this returns them."""
    return float(math.floor(x)) if math.isfinite(x) else x


def js_math_ceil(x: float) -> float:
    """Math.ceil. Like js_math_floor: a float, and Infinity or NaN come back unchanged."""
    return float(math.ceil(x)) if math.isfinite(x) else x


def js_to_fixed(x: float, digits: int) -> str:
    """Number.prototype.toFixed(digits), for 0 <= digits <= 100.

    Two differences from Python's f"{x:.2f}":
    - Ties round away from zero. toFixed works on the exact value of the float
      and, between two equally close answers, takes the larger magnitude:
      (0.125).toFixed(2) is "0.13", where Python gives "0.12" (half to even).
      Most decimal fractions are not exact floats, so true ties are rare:
      (1.005).toFixed(2) is "1.00" because 1.005 is stored as 1.00499999...
    - From 1e21 up it falls back to String(x) ("1e+21"), and NaN and Infinity
      print as words. A negative number that rounds to zero keeps its sign
      ("-0.00"); -0 itself does not ("0.00").
    """
    if not math.isfinite(x) or abs(x) >= 1e21:
        return js_number_to_string(x)
    exact = decimal.Decimal(abs(x))  # the float's exact binary value, all digits
    # Below 1e21 with up to 100 decimals: at most 122 digits, beyond Decimal's default 28.
    context = decimal.Context(prec=130, rounding=decimal.ROUND_HALF_UP)
    rounded = exact.quantize(decimal.Decimal(1).scaleb(-digits), context=context)
    return ("-" if x < 0 else "") + f"{rounded:f}"


def js_double(value: int | float) -> float:
    """The value as a JavaScript number: always a float, huge ints rounded (or infinite) like JavaScript.

    Python multiplies ints exactly; JavaScript rounds after every step once a
    result passes 2**53. Converting the inputs first makes every step of the
    arithmetic round exactly as JavaScript's does.
    """
    return float(to_js_number(value))


def js_div(a: float, b: float) -> float:
    """a / b with JavaScript's answers for division by zero: 1/0 is Infinity, -1/0 -Infinity, 0/0 NaN."""
    if b != 0 or math.isnan(b):
        return a / b
    if a == 0 or math.isnan(a):
        return math.nan
    # x / ±0 is ±Infinity; the sign is the product of the two signs (-0 counts as negative).
    return math.copysign(math.inf, a) * math.copysign(1.0, b)


def js_math_max(*values: float) -> float:
    """Math.max: NaN if any argument is NaN; +0 counts as larger than -0.

    Python's max() answers depend on argument order when a NaN is involved.
    """
    result = -math.inf
    for value in values:
        if math.isnan(value):
            return math.nan
        if value > result or (value == 0 and result == 0 and math.copysign(1.0, value) > 0):
            result = value
    return result


def js_math_min(*values: float) -> float:
    """Math.min: NaN if any argument is NaN; -0 counts as smaller than +0."""
    result = math.inf
    for value in values:
        if math.isnan(value):
            return math.nan
        if value < result or (value == 0 and result == 0 and math.copysign(1.0, value) < 0):
            result = value
    return result


def js_json_number(value: int | float) -> int | float:
    """The number as JSON.parse(JSON.stringify(x)) gives it back: whole-looking floats become ints.

    JavaScript has one number type, so `Math.round(x) / 10` is just 80 and
    Express writes `80`. In Python it is the float 80.0, which FastAPI writes
    as `80.0`. Results that end up in responses go through this so both APIs
    write the same text, whatever the size: 1e20 becomes the int
    100000000000000000000 (JavaScript prints all its digits), 1e21 stays a
    float (JavaScript prints "1e+21", and so does Python). -0.0 becomes 0, as
    JSON.stringify writes -0 as 0. NaN and Infinity are left alone: JSON has
    no spelling for them (PORTING_NOTES.md, prompt 3, "Numbers").
    """
    if isinstance(value, float) and math.isfinite(value):
        return json.loads(js_number_to_string(value))
    return value


# --- strings ---


def utf16_units(text: str) -> array:
    """The string as JavaScript stores it: 16-bit units. "😀" is two units."""
    units = array("H", text.encode("utf-16-le", "surrogatepass"))
    if sys.byteorder == "big":
        units.byteswap()
    return units


def js_length(text: str) -> int:
    """JavaScript's string.length: counts UTF-16 units, so an emoji counts as 2."""
    return len(text.encode("utf-16-le", "surrogatepass")) // 2


# What String.prototype.trim() removes: the ECMAScript WhiteSpace and
# LineTerminator characters. Python's str.strip() differs: it also removes
# U+001C..U+001F and U+0085 (NEL), and it keeps U+FEFF (the byte order mark).
# Checked against Node for every UTF-16 unit by the collab_js.json and
# rules_legal_metrology.json fixtures.
_JS_WHITESPACE_CODE_POINTS = (
    0x09, 0x0A, 0x0B, 0x0C, 0x0D,  # tab, line feed, vertical tab, form feed, carriage return
    0x20, 0xA0, 0x1680,  # space, no-break space, Ogham space mark
    *range(0x2000, 0x200B),  # en quad ... hair space
    0x2028, 0x2029,  # line separator, paragraph separator
    0x202F, 0x205F, 0x3000,  # narrow no-break, medium mathematical, ideographic space
    0xFEFF,  # byte order mark (zero width no-break space)
)  # fmt: skip
JS_WHITESPACE = "".join(map(chr, _JS_WHITESPACE_CODE_POINTS))


def js_trim(text: str) -> str:
    """String.prototype.trim()."""
    return text.strip(JS_WHITESPACE)


# JSON.stringify escapes these and writes everything else as-is.
_ESCAPES = {'"': '\\"', "\\": "\\\\", "\b": "\\b", "\f": "\\f", "\n": "\\n", "\r": "\\r", "\t": "\\t"}
# Group 1 is a valid surrogate pair (one emoji split in two), which stays as it
# is; any other match is escaped. Python strings from json.loads hold emoji as
# one character, which this pattern never matches.
_TO_ESCAPE = re.compile('([\ud800-\udbff][\udc00-\udfff])|[\x00-\x1f"\\\\\ud800-\udfff]')


def _escape(match: re.Match[str]) -> str:
    if match.group(1):
        return match.group(1)
    char = match.group(0)
    return _ESCAPES.get(char) or f"\\u{ord(char):04x}"


def js_quote(text: str) -> str:
    """JSON.stringify(string): quotes and escapes; lone surrogates become \\udXXX."""
    return '"' + _TO_ESCAPE.sub(_escape, text) + '"'


# --- objects ---


# Every name a plain JavaScript object inherits from Object.prototype
# (Object.getOwnPropertyNames(Object.prototype)). `table[name]` finds these on
# any object literal, so in the TS code `SUBSTRATES["constructor"]` is truthy
# and `"toString" in obj` is true. Checked against Node by the collab_js.json
# and cost_materials.json fixtures.
OBJECT_PROTOTYPE_KEYS = frozenset(
    {
        "constructor", "hasOwnProperty", "isPrototypeOf", "propertyIsEnumerable", "toLocaleString",
        "toString", "valueOf", "__proto__", "__defineGetter__", "__defineSetter__", "__lookupGetter__",
        "__lookupSetter__",
    }
)  # fmt: skip

_ARRAY_INDEX = re.compile(r"0|[1-9][0-9]{0,9}")


def is_array_index(key: str) -> bool:
    """Keys like "0" or "42": JavaScript lists them before every other key of an object.

    Exactly the canonical spellings of 0 .. 2**32 - 2; "01", "-1", "1.5" and
    "4294967295" are ordinary keys.
    """
    return _ARRAY_INDEX.fullmatch(key) is not None and int(key) <= 2**32 - 2


def js_keys(obj: dict[str, Any]) -> list[str]:
    """Object.keys(obj) order: array-index keys ascending, then the others in insertion order."""
    keys = list(obj)
    for key in keys:
        if not isinstance(key, str):
            raise TypeError(f"object keys must be strings, got {key!r}")
    index_keys = [key for key in keys if is_array_index(key)]
    if not index_keys:
        return keys
    index_keys.sort(key=int)
    return index_keys + [key for key in keys if not is_array_index(key)]


def js_stringify(value: Any) -> str:
    """JSON.stringify(value), character for character (no spacing).

    Key order matters: it follows the dict's insertion order, with array-index
    keys first as JavaScript does. Pass the plain dict (from json.loads or the
    database), never a Pydantic model: a model dump reorders keys.
    """
    out: list[str] = []
    _write(value, out)
    return "".join(out)


def _write(value: Any, out: list[str]) -> None:
    if value is None:
        out.append("null")
    elif value is True:
        out.append("true")
    elif value is False:
        out.append("false")
    elif isinstance(value, str):
        out.append(js_quote(value))
    elif isinstance(value, int | float):
        number = to_js_number(value)
        # JSON has no NaN or Infinity; JSON.stringify writes null instead.
        out.append(js_number_to_string(number) if math.isfinite(number) else "null")
    elif isinstance(value, dict):
        out.append("{")
        for position, key in enumerate(js_keys(value)):
            if position:
                out.append(",")
            out.append(js_quote(key))
            out.append(":")
            _write(value[key], out)
        out.append("}")
    elif isinstance(value, list | tuple):
        out.append("[")
        for position, item in enumerate(value):
            if position:
                out.append(",")
            _write(item, out)
        out.append("]")
    else:
        hint = (
            " (pass the plain dict: a model dump changes key order)" if hasattr(value, "model_dump") else ""
        )
        raise TypeError(f"cannot write {type(value).__name__} as JSON{hint}")


def js_clone(value: Any) -> Any:
    """JSON.parse(JSON.stringify(value)): the TS code's deep copy.

    Besides copying, it normalises values the way JavaScript would: 45.0 becomes
    45, -0.0 becomes 0, NaN becomes None, and integer-like keys move first.
    """
    return json.loads(js_stringify(value))


# --- undefined and String(v) ---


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


def js_truthy(value: Any) -> bool:
    """JavaScript's `if (value)`: only null, undefined, false, 0, NaN and "" are false."""
    if value is None or value is False:
        return False
    if isinstance(value, int | float):
        return value == value and value != 0  # NaN != NaN
    if isinstance(value, str):
        return value != ""
    return True  # objects and arrays, even empty ones


# --- JSON.parse ---


class JsonSyntaxError(ValueError):
    """The text is not JSON that JavaScript's JSON.parse accepts (JavaScript throws a SyntaxError)."""


def js_json_integer(digits: str) -> int | float:
    """A JSON integer as JSON.parse reads it: the nearest double, kept as a Python int when finite.

    Up to 15 digits every integer is exact in a double. Past that JavaScript
    rounds (9007199254740993 becomes 9007199254740992), and an integer too big
    for a double is Infinity. Python's int() would keep it exact, and refuses
    more than 4,300 digits. "-0" is JavaScript's negative zero.
    """
    if digits == "-0":
        return -0.0
    if len(digits) <= 15:
        return int(digits)
    nearest = float(digits)  # correctly rounded, as in JavaScript; no digit limit; too big: inf
    return int(nearest) if math.isfinite(nearest) else nearest


def _refuse_constant(name: str) -> Any:
    raise JsonSyntaxError(f"{name} is not valid JSON")


def js_json_parse(text: str) -> Any:
    """JSON.parse(text): any JSON value (not only objects), numbers read as JavaScript reads them.

    Raises JsonSyntaxError where JavaScript throws. json.loads alone would
    also accept NaN, Infinity and -Infinity.
    """
    try:
        return json.loads(text, parse_constant=_refuse_constant, parse_int=js_json_integer)
    except JsonSyntaxError:
        raise
    except (ValueError, RecursionError) as exc:  # json.JSONDecodeError is a ValueError
        raise JsonSyntaxError(str(exc)) from None
