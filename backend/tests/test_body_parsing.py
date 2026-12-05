"""Request bodies are read the way Express's JSON body parser reads them."""

import json
import math
from collections.abc import AsyncIterator

import httpx
import pytest
from fastapi import APIRouter, Request

from app.main import create_app
from app.middleware import JsonBodyError, parse_json_body
from app.schema import ApiModel
from tests.helpers import client_for, make_settings

LIMIT = 1000  # a small limit keeps the size tests fast

router = APIRouter()


class Required(ApiModel):
    name: str


class AllOptional(ApiModel):
    design_version_hash: str | None = None


@router.post("/required")
async def required(body: Required) -> Required:
    return body


@router.post("/optional")
async def optional(body: AllOptional) -> AllOptional:
    return body


@router.post("/raw")
async def raw(request: Request) -> dict[str, str | None]:
    raw_body: bytes | None = request.state.raw_body
    return {"raw": None if raw_body is None else raw_body.decode("latin-1")}


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings(json_body_limit_bytes=LIMIT))
    app.include_router(router)
    async with client_for(app) as c:
        yield c


def post_raw(
    client: httpx.AsyncClient,
    path: str,
    content: bytes | str,
    content_type: str = "application/json",
    **headers: str,
):
    return client.post(path, content=content, headers={"content-type": content_type, **headers})


# --- an empty or non-JSON body is treated as {} ---


async def test_empty_body_is_an_empty_object(client: httpx.AsyncClient) -> None:
    response = await client.post("/optional")
    assert response.status_code == 200
    assert response.json() == {"designVersionHash": None}


async def test_empty_body_fails_validation_per_field_not_as_missing_body(client: httpx.AsyncClient) -> None:
    response = await client.post("/required")
    assert response.status_code == 400
    assert [issue["path"] for issue in response.json()["issues"]] == ["name"]


async def test_non_json_content_types_are_ignored(client: httpx.AsyncClient) -> None:
    for content_type in ("text/plain", "application/x-www-form-urlencoded"):
        response = await post_raw(client, "/optional", "designVersionHash=abc", content_type)
        assert response.status_code == 200
        assert response.json() == {"designVersionHash": None}


async def test_json_content_type_with_parameters_is_still_json(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/required", '{"name":"Box"}', "Application/JSON; charset=utf-8")
    assert response.json() == {"name": "Box"}


# --- bad JSON is a 400 in shape A, before routing ---


async def test_invalid_json_is_400_bad_request(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/required", '{"name": }')
    assert response.status_code == 400
    body = response.json()
    assert body["error"] == "Bad Request"
    assert body["statusCode"] == 400
    assert "position 9" in body["message"]


async def test_invalid_json_is_rejected_even_on_unknown_routes(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/no-such-route", "{oops")
    assert response.status_code == 400


@pytest.mark.parametrize("content", ['"just a string"', "42", "null", "   "])
async def test_strict_mode_only_accepts_objects_and_arrays(client: httpx.AsyncClient, content: str) -> None:
    response = await post_raw(client, "/optional", content)
    assert response.status_code == 400
    assert response.json()["error"] == "Bad Request"


async def test_leading_whitespace_is_fine(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/required", ' \n\t{"name": "Box"}')
    assert response.json() == {"name": "Box"}


@pytest.mark.parametrize("constant", ["NaN", "Infinity", "-Infinity"])
def test_nan_and_infinity_are_not_json(constant: str) -> None:
    with pytest.raises(JsonBodyError):
        parse_json_body(f'{{"x": {constant}}}')


async def test_utf8_byte_order_mark_is_dropped(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/required", b'\xef\xbb\xbf{"name":"Box"}')
    assert response.json() == {"name": "Box"}


# --- size, charset and encoding ---


async def test_body_over_the_limit_is_413_in_shape_b(client: httpx.AsyncClient) -> None:
    content = json.dumps({"name": "x" * LIMIT})
    response = await post_raw(client, "/required", content)
    assert response.status_code == 413
    assert response.json() == {"statusCode": 413, "message": "request entity too large"}


async def test_body_over_the_limit_without_content_length_is_also_413(client: httpx.AsyncClient) -> None:
    async def chunks() -> AsyncIterator[bytes]:
        yield b'{"name": "'
        yield b"x" * LIMIT
        yield b'"}'

    response = await client.post("/required", content=chunks(), headers={"content-type": "application/json"})
    assert "content-length" not in response.request.headers
    assert response.status_code == 413


async def test_body_exactly_at_the_limit_is_accepted(client: httpx.AsyncClient) -> None:
    content = '{"name": "' + "x" * (LIMIT - 12) + '"}'
    assert len(content) == LIMIT
    response = await post_raw(client, "/required", content)
    assert response.status_code == 200


async def test_non_utf_charset_is_415(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/required", '{"name":"Box"}', "application/json; charset=latin1")
    assert response.status_code == 415
    assert response.json() == {"statusCode": 415, "message": 'unsupported charset "LATIN1"'}


async def test_utf16_body_is_decoded(client: httpx.AsyncClient) -> None:
    content = '{"name":"Bøx"}'.encode("utf-16")
    response = await post_raw(client, "/required", content, "application/json; charset=utf-16")
    assert response.json() == {"name": "Bøx"}


async def test_compressed_bodies_are_refused(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/required", b"\x1f\x8b", **{"content-encoding": "gzip"})
    assert response.status_code == 415
    assert response.json() == {"statusCode": 415, "message": 'unsupported content encoding "gzip"'}


# --- raw bytes are kept for webhook signatures ---


async def test_raw_body_is_kept_exactly(client: httpx.AsyncClient) -> None:
    content = '{ "b": 1,  "a": [ 1.50 ] }'
    response = await post_raw(client, "/raw", content)
    assert response.json() == {"raw": content}


async def test_raw_body_is_none_when_the_body_is_not_json(client: httpx.AsyncClient) -> None:
    response = await post_raw(client, "/raw", "hello", "text/plain")
    assert response.json() == {"raw": None}


async def test_absurdly_deep_nesting_is_400_not_a_crash() -> None:
    app = create_app(make_settings())  # default 100 KB limit, deep enough to hit Python's limit
    app.include_router(router)
    async with client_for(app) as default_client:
        response = await post_raw(default_client, "/optional", "[" * 20_000 + "]" * 20_000)
    assert response.status_code == 400
    assert response.json()["message"] == "JSON is nested too deeply"


# --- integers, read as JSON.parse reads them (doubles) ---


@pytest.mark.parametrize(
    ("text", "value"),
    [
        ("12", 12),
        ("-7", -7),
        ("999999999999999", 999999999999999),  # 15 digits: exact either way
        # Past 2**53 JavaScript rounds; Node prints these values for JSON.parse of the same text.
        ("9007199254740993", 9007199254740992),
        ("123456789012345678901234567890", 123456789012345677877719597056),
        ("1" + "0" * 400, math.inf),  # too big for a double
        ("1" * 5000, math.inf),  # Python's int() would refuse more than 4,300 digits
        ("-" + "9" * 400, -math.inf),
    ],
)
def test_integers_are_read_as_javascript_reads_them(text: str, value: float) -> None:
    assert parse_json_body(f'{{"n": {text}}}') == {"n": value}


def test_negative_zero_stays_negative() -> None:
    n = parse_json_body('{"n": -0}')["n"]
    assert n == 0 and math.copysign(1, n) == -1
