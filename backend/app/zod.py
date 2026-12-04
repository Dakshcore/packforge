"""Request field types that accept and refuse exactly what the TS API's zod schemas do (zod 3.25).

Pydantic's plain `str`, `int`, `float` and `bool` are more forgiving than zod:
it turns "5" into 5 and "true" into True, which zod refuses (400). And zod's
`.optional()` means "may be missing", not "may be null". Use these in request
models instead:

    zod                                   here
    z.string()                            ZStr
    z.string().min(1).max(120)            zstr(min_len=1, max_len=120)
    z.number()                            ZNumber      (Infinity allowed, as in zod)
    z.number().finite()                   ZFinite
    z.number().positive()                 Annotated[ZNumber, Field(gt=0)]
    z.number().int()                      ZInt         (5.0 counts: JavaScript sees no difference)
    z.number().int().positive()           Annotated[ZInt, Field(gt=0)]
    z.boolean()                           ZBool
    z.boolean().default(false)            flag: ZBool = False
    z.enum(["a", "b"])                    Literal["a", "b"]
    z.array(x).min(1)                     Annotated[list[x], Field(min_length=1)]
    z.record(z.number().finite())         dict[str, ZFinite]
    z.unknown().optional()                value: Any = None     (null is allowed too)
    z.string().optional()                 name: ZStr = None     (see below)

"Optional" fields: give the field the plain type and a default of None, e.g.
`note: ZStr = None`. Pydantic does not check defaults, so a missing field
becomes None, while an explicit `"note": null` is checked against ZStr and
refused, as zod refuses it. (Type checkers dislike this; it is deliberate.)
To tell "missing" from "null" where the TS code does, use `model.model_fields_set`.

String lengths count UTF-16 code units, as JavaScript's `.length` does: an
emoji counts 2. Python's len() would count 1.

Numbers: JSON's 1e400 arrives as Infinity in both languages. `z.number()`
accepts it; `.finite()`, `.int()` and comparisons like `.positive()` do not.
"""

import math
from typing import Annotated, Any

from pydantic import AfterValidator, BeforeValidator, Field, StrictBool, StrictFloat, StrictInt, StrictStr

from app.domain.shared.js import js_length

ZStr = StrictStr
ZBool = StrictBool
# int or float, never bool (Python counts True as 1). Ints stay ints.
ZNumber = Annotated[StrictInt | StrictFloat, Field()]


def _finite(value: int | float) -> int | float:
    if isinstance(value, float) and not math.isfinite(value):
        raise ValueError("Number must be finite")
    return value


ZFinite = Annotated[StrictInt | StrictFloat, AfterValidator(_finite)]


def _whole_number(value: Any) -> Any:
    # Number.isInteger: 5.0 and 1e20 are integers in JavaScript, so they pass as ints.
    if isinstance(value, float) and math.isfinite(value) and value.is_integer():
        return int(value)
    return value


ZInt = Annotated[StrictInt, BeforeValidator(_whole_number)]


def zstr(min_len: int | None = None, max_len: int | None = None) -> Any:
    """z.string() with .min() / .max(), lengths counted as JavaScript counts them (UTF-16)."""

    def check(value: str) -> str:
        length = js_length(value)
        if min_len is not None and length < min_len:
            raise ValueError(f"String must contain at least {min_len} character(s)")
        if max_len is not None and length > max_len:
            raise ValueError(f"String must contain at most {max_len} character(s)")
        return value

    return Annotated[StrictStr, AfterValidator(check)]
