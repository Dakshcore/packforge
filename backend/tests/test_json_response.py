"""Responses are written exactly as Express writes them (JSON.stringify), not as json.dumps would."""

import pytest
from fastapi import APIRouter

from app.main import create_app
from app.schema import ApiModel
from tests.helpers import client_for, make_settings


class Price(ApiModel):
    unit_price_inr: float
    qty: int


def json_app():
    app = create_app(make_settings())
    router = APIRouter()

    @router.get("/numbers")
    async def numbers() -> dict[str, object]:
        return {
            "whole": 80.0,
            "nan": float("nan"),
            "inf": float("-inf"),
            "negzero": -0.0,
            "big": 1e16,
            "small": 1e-7,
            "huge": 1e21,
            "10": "ten",
            "2": "two",
            "text": "café — \U0001f600",
        }

    @router.get("/model")
    async def model() -> Price:
        return Price(unit_price_inr=12.0, qty=100)

    app.include_router(router)
    return app


@pytest.fixture
async def client():
    async with client_for(json_app()) as c:
        yield c


async def test_numbers_keys_and_text_match_json_stringify(client) -> None:
    response = await client.get("/numbers")
    assert response.status_code == 200
    assert response.headers["content-type"] == "application/json; charset=utf-8"
    assert response.content.decode("utf-8") == (
        '{"2":"two","10":"ten","whole":80,"nan":null,"inf":null,"negzero":0,'
        '"big":10000000000000000,"small":1e-7,"huge":1e+21,"text":"café — \U0001f600"}'
    )


async def test_response_models_go_through_the_same_writer(client) -> None:
    response = await client.get("/model")
    assert response.content == b'{"unitPriceInr":12,"qty":100}'


async def test_error_bodies_too(client) -> None:
    response = await client.get("/nope")
    assert response.content == b'{"message":"Cannot GET /nope","error":"Not Found","statusCode":404}'
