"""Error bodies must match the TS API exactly (CONTRACT.md section 2).

These tests add throwaway routes that raise each kind of error, because the
real routes arrive in later prompts.
"""

from collections.abc import AsyncIterator
from typing import Annotated

import httpx
import pytest
from fastapi import APIRouter, Query

from app import errors
from app.errors import BodyHttpError, HttpError, PlainHttpError
from app.main import create_app
from app.schema import ApiModel
from tests.helpers import client_for, make_settings

router = APIRouter()


class Panel(ApiModel):
    panel_id: str


class Payload(ApiModel):
    name: str
    panels: list[Panel] = []


@router.get("/raise/a")
async def raise_shape_a() -> None:
    raise HttpError(404, "design not found")


@router.get("/raise/b")
async def raise_shape_b() -> None:
    raise PlainHttpError(402, "insufficient credits: have 4, need 5 for export")


@router.get("/raise/c")
async def raise_shape_c() -> None:
    raise BodyHttpError(422, {"message": "dieline failed validation", "issues": [{"code": "E1"}]})


@router.get("/raise/502")
async def raise_bad_gateway() -> None:
    raise PlainHttpError(502, "prepress service unreachable")


@router.get("/raise/crash")
async def crash() -> None:
    raise RuntimeError("secret internal detail")


@router.post("/echo", status_code=201)
async def echo(body: Payload) -> Payload:
    return body


@router.get("/query")
async def query(limit: Annotated[int, Query()]) -> dict[str, int]:
    return {"limit": limit}


@pytest.fixture
async def client() -> AsyncIterator[httpx.AsyncClient]:
    app = create_app(make_settings())
    app.include_router(router)
    async with client_for(app) as c:
        yield c


@pytest.fixture
def sentry_reports(monkeypatch: pytest.MonkeyPatch) -> list[BaseException]:
    reported: list[BaseException] = []
    monkeypatch.setattr(errors.sentry_sdk, "capture_exception", reported.append)
    return reported


async def test_shape_a(client: httpx.AsyncClient) -> None:
    response = await client.get("/raise/a")
    assert response.status_code == 404
    assert response.json() == {"message": "design not found", "error": "Not Found", "statusCode": 404}
    assert list(response.json()) == ["message", "error", "statusCode"]  # NestJS's key order


async def test_shape_b(client: httpx.AsyncClient) -> None:
    response = await client.get("/raise/b")
    assert response.status_code == 402
    assert response.json() == {
        "statusCode": 402,
        "message": "insufficient credits: have 4, need 5 for export",
    }


async def test_shape_c(client: httpx.AsyncClient) -> None:
    response = await client.get("/raise/c")
    assert response.status_code == 422
    assert response.json() == {"message": "dieline failed validation", "issues": [{"code": "E1"}]}


@pytest.mark.parametrize(
    ("status", "reason"),
    [
        (400, "Bad Request"),
        (401, "Unauthorized"),
        (403, "Forbidden"),
        (409, "Conflict"),
        (422, "Unprocessable Entity"),
    ],
)
def test_shape_a_reason_phrases_match_nestjs(status: int, reason: str) -> None:
    assert HttpError(status, "x").body == {"message": "x", "error": reason, "statusCode": status}


def test_shape_a_refuses_statuses_the_ts_api_only_raises_as_shape_b() -> None:
    with pytest.raises(ValueError, match="PlainHttpError"):
        HttpError(402, "insufficient credits")


async def test_unknown_route_is_nests_404(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope/x%20y?a=1&b=2")
    assert response.status_code == 404
    assert response.json() == {
        "message": "Cannot GET /nope/x%20y?a=1&b=2",
        "error": "Not Found",
        "statusCode": 404,
    }


async def test_unknown_route_message_keeps_the_trailing_slash(client: httpx.AsyncClient) -> None:
    response = await client.get("/nope/")
    assert response.json()["message"] == "Cannot GET /nope/"


async def test_wrong_method_is_404_not_405(client: httpx.AsyncClient) -> None:
    response = await client.delete("/health")
    assert response.status_code == 404
    assert response.json() == {"message": "Cannot DELETE /health", "error": "Not Found", "statusCode": 404}


async def test_crash_is_a_generic_500_and_goes_to_sentry(
    client: httpx.AsyncClient, sentry_reports: list[BaseException]
) -> None:
    response = await client.get("/raise/crash")
    assert response.status_code == 500
    assert response.json() == {"statusCode": 500, "message": "Internal server error"}
    assert "secret" not in response.text
    assert [type(e) for e in sentry_reports] == [RuntimeError]


async def test_raised_5xx_goes_to_sentry_but_4xx_does_not(
    client: httpx.AsyncClient, sentry_reports: list[BaseException]
) -> None:
    await client.get("/raise/a")
    await client.get("/raise/b")
    assert sentry_reports == []
    response = await client.get("/raise/502")
    assert response.json() == {"statusCode": 502, "message": "prepress service unreachable"}
    assert len(sentry_reports) == 1


async def test_bad_input_is_400_validation_failed_not_fastapis_422(client: httpx.AsyncClient) -> None:
    response = await client.post("/echo", json={"name": 5, "panels": [{"panelId": "front"}, {}]})
    assert response.status_code == 400
    body = response.json()
    assert body["message"] == "validation failed"
    assert set(body) == {"message", "issues"}
    assert [issue["path"] for issue in body["issues"]] == ["name", "panels.1.panelId"]
    assert all(isinstance(issue["message"], str) and issue["message"] for issue in body["issues"])


async def test_bad_query_parameter_uses_the_same_400(client: httpx.AsyncClient) -> None:
    response = await client.get("/query", params={"limit": "lots"})
    assert response.status_code == 400
    assert response.json()["message"] == "validation failed"
    assert [issue["path"] for issue in response.json()["issues"]] == ["limit"]


async def test_a_body_that_is_not_an_object_fails_at_the_root_path(client: httpx.AsyncClient) -> None:
    response = await client.post("/echo", json=[1, 2])
    assert response.status_code == 400
    assert [issue["path"] for issue in response.json()["issues"]] == [""]


async def test_camel_case_in_and_out_and_unknown_fields_dropped(client: httpx.AsyncClient) -> None:
    response = await client.post(
        "/echo", json={"name": "Box", "panels": [{"panelId": "front", "x": 1}], "junk": 1}
    )
    assert response.status_code == 201
    assert response.json() == {"name": "Box", "panels": [{"panelId": "front"}]}
