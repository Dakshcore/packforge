"""app/zod.py: request field types that accept and refuse what zod 3.25 does."""

import json
from typing import Annotated, Any, Literal

import pytest
from pydantic import Field, ValidationError

from app.schema import ApiModel
from app.zod import ZBool, ZFinite, ZInt, ZNumber, ZStr, zstr


class Example(ApiModel):
    name: zstr(min_len=1, max_len=3)  # type: ignore[valid-type]
    qty: Annotated[ZInt, Field(gt=0)] = 1
    price: ZFinite = 0
    any_number: ZNumber = 0
    flag: ZBool = False
    note: ZStr = None  # type: ignore[assignment]  # z.string().optional()
    kind: Literal["a", "b"] = "a"
    extra: Any = None


def ok(body: str) -> Example:
    return Example.model_validate(json.loads(body))


def refused(body: str) -> None:
    with pytest.raises(ValidationError):
        Example.model_validate(json.loads(body))


def test_accepted() -> None:
    assert ok('{"name": "abc"}').note is None
    assert ok('{"name": "x", "qty": 5.0}').qty == 5  # 5.0 is an integer in JavaScript
    assert isinstance(ok('{"name": "x", "qty": 5.0}').qty, int)
    assert ok('{"name": "x", "anyNumber": 1e400}').any_number == float("inf")  # z.number() allows Infinity
    assert ok('{"name": "x", "extra": null}').extra is None
    assert ok('{"name": "x", "flag": true, "kind": "b", "price": 2.5}').price == 2.5


@pytest.mark.parametrize(
    "body",
    [
        "{}",
        '{"name": ""}',
        '{"name": "abcd"}',
        '{"name": "a\U0001f600x"}',  # 4 UTF-16 units: too long for max 3
        '{"name": 5}',
        '{"name": "x", "qty": "5"}',
        '{"name": "x", "qty": 0}',
        '{"name": "x", "qty": 1.5}',
        '{"name": "x", "qty": true}',
        '{"name": "x", "price": 1e400}',
        '{"name": "x", "price": "2"}',
        '{"name": "x", "anyNumber": false}',
        '{"name": "x", "flag": "true"}',
        '{"name": "x", "flag": 1}',
        '{"name": "x", "note": null}',  # .optional() is not .nullable()
        '{"name": "x", "kind": "c"}',
    ],
)
def test_refused(body: str) -> None:
    refused(body)
