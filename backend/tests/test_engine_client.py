"""HttpEngineClient without the bridge: what it sends, and how it reads answers.

The bridge's answers are faked with httpx.MockTransport, so these tests run
without Node. tests/test_engine_bridge.py runs the same client against the
real bridge.
"""

import inspect
import json
import math
from collections.abc import Callable
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app.config import get_settings
from app.domain.shared import DomainError
from app.engine import (
    AiProviderError,
    AiProviderMisconfigured,
    EngineClient,
    EngineUnavailable,
    HttpEngineClient,
    PythonEngineClient,
    ai_env_from_settings,
    get_engine_client,
)
from app.main import create_app
from tests.helpers import make_settings

STE = {"L": 90, "W": 40, "H": 150}


def fake_bridge(handler: Callable[[httpx.Request], httpx.Response], **kwargs: Any) -> HttpEngineClient:
    return HttpEngineClient("http://bridge.test", transport=httpx.MockTransport(handler), **kwargs)


def answer(status: int, body: object) -> Callable[[httpx.Request], httpx.Response]:
    return lambda request: httpx.Response(status, json=body)


# ---------------------------------------------------------------- settings ---


def test_bridge_url_setting(monkeypatch: pytest.MonkeyPatch) -> None:
    assert make_settings().engine_bridge_url == "http://127.0.0.1:4100"
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/db")
    monkeypatch.setenv("ENGINE_BRIDGE_URL", "http://127.0.0.1:5999")
    assert get_settings().engine_bridge_url == "http://127.0.0.1:5999"


def test_ai_env_holds_only_the_ai_settings_that_are_set() -> None:
    assert ai_env_from_settings(make_settings()) == {"AI_PROVIDER": "mock"}
    settings = make_settings(
        ai_provider="remote",
        replicate_api_token="r8_x",
        openai_api_key="sk-x",
        openai_model="gpt-x",
        stripe_secret_key="sk_live_never_sent",
    )
    assert ai_env_from_settings(settings) == {
        "AI_PROVIDER": "remote",
        "REPLICATE_API_TOKEN": "r8_x",
        "OPENAI_API_KEY": "sk-x",
        "OPENAI_MODEL": "gpt-x",
    }
    # An empty value is left out, as the TS code treats "" like a missing variable.
    assert ai_env_from_settings(make_settings(ai_provider="", openai_model="")) == {}


async def test_create_app_has_an_engine_client() -> None:
    # Python dielines by default, with the bridge for preflight and AI.
    app = create_app(make_settings(engine_bridge_url="http://127.0.0.1:5999/", openai_api_key="k"))
    client = app.state.engine_client
    assert isinstance(client, PythonEngineClient)
    assert client.bridge.base_url == "http://127.0.0.1:5999"
    assert client.bridge._ai_env == {"AI_PROVIDER": "mock", "OPENAI_API_KEY": "k"}
    request = type("FakeRequest", (), {"app": app})()
    assert get_engine_client(request) is client  # type: ignore[arg-type]
    await client.aclose()
    await app.state.engine.dispose()


async def test_dieline_engine_bridge_sends_everything_to_the_bridge() -> None:
    app = create_app(make_settings(engine_bridge_url="http://127.0.0.1:5999/", dieline_engine="bridge"))
    client = app.state.engine_client
    assert isinstance(client, HttpEngineClient)
    assert client.base_url == "http://127.0.0.1:5999"
    await client.aclose()
    await app.state.engine.dispose()


def test_dieline_engine_refuses_other_values() -> None:
    with pytest.raises(ValidationError):
        make_settings(dieline_engine="cpp")


# ---------------------------------------------------------------- protocol ---

# The interface other prompts build on. Changing it means changing them too:
# in particular printed_area_mm2 is what the cost port (app/domain/cost) calls.
PROTOCOL_METHODS = {
    "templates": "(self) -> list[app.engine.types.TemplateInfo]",
    "instantiate": "(self, template_code: str, params: dict[str, float]) -> app.engine.types.DielineInstance",
    "sheet_bounds": "(self, template_code: str, params: dict[str, float]) -> app.engine.types.Bounds",
    "panel_areas_mm2": "(self, template_code: str, params: dict[str, float]) -> dict[str, float]",
    "printed_area_mm2": "(self, template_code: str, params: dict[str, float]) -> float",
    "to_svg": "(self, template_code: str, params: dict[str, float]) -> str",
    "to_dxf": "(self, template_code: str, params: dict[str, float]) -> str",
    "to_cf2": "(self, template_code: str, params: dict[str, float], order_name: str | None = None) -> str",
    "to_proof_pdf": "(self, template_code: str, params: dict[str, float], title: str) -> bytes",
    "run_preflight": "(self, doc: dict[str, typing.Any]) -> app.engine.types.PreflightReport",
    "ai_provider_name": "(self) -> str",
    "generate_direction_set": "(self, request: app.engine.types.DirectionRequest)"
    " -> app.engine.types.GeneratedDirections",
    "generate_panel_artwork": "(self, request: app.engine.types.ArtworkRequest)"
    " -> app.engine.types.GeneratedArtwork",
}


def protocol_methods(cls: type) -> dict[str, Callable[..., Any]]:
    return {
        name: member
        for name, member in vars(cls).items()
        if inspect.iscoroutinefunction(member) and not name.startswith("_") and name != "aclose"
    }


def test_engine_client_protocol_is_the_agreed_interface() -> None:
    methods = protocol_methods(EngineClient)
    assert {name: str(inspect.signature(fn)) for name, fn in methods.items()} == PROTOCOL_METHODS


def test_http_engine_client_implements_every_protocol_method() -> None:
    assert isinstance(HttpEngineClient("http://x"), EngineClient)


def test_python_engine_client_implements_every_protocol_method() -> None:
    assert isinstance(PythonEngineClient(HttpEngineClient("http://x")), EngineClient)
    mine = protocol_methods(HttpEngineClient)
    assert set(mine) == set(PROTOCOL_METHODS)
    for name, fn in protocol_methods(EngineClient).items():
        assert inspect.signature(mine[name]) == inspect.signature(fn), name


# ------------------------------------------------------- what is sent ---


async def test_requests_are_json_posts_to_one_endpoint_per_function() -> None:
    seen: list[tuple[str, str, dict[str, Any], str | None]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content)
        seen.append((request.method, request.url.path, body, request.headers.get("content-type")))
        results: dict[str, Any] = {
            "/dielines/templates": [],
            "/dielines/to-svg": "<svg/>",
            "/dielines/to-cf2": "RE,1\n",
            "/dielines/to-proof-pdf": {"pdfBase64": "JVBERi0="},
            "/preflight/run-preflight": {"checks": [], "overallPass": True, "generatedAt": "x"},
            "/ai/provider-name": {"name": "mock-procedural-v1"},
        }
        return httpx.Response(200, json={"result": results[request.url.path]})

    engine = fake_bridge(handler, ai_env={"AI_PROVIDER": "mock"})
    await engine.templates()
    await engine.to_svg("STE", STE)
    await engine.to_cf2("STE", STE)
    await engine.to_cf2("STE", STE, "order-1")
    assert await engine.to_proof_pdf("STE", STE, "t") == b"%PDF-"
    await engine.run_preflight({"id": "d1", "panels": []})
    await engine.ai_provider_name()
    await engine.aclose()
    assert seen == [
        ("POST", "/dielines/templates", {}, "application/json"),
        ("POST", "/dielines/to-svg", {"templateCode": "STE", "params": STE}, "application/json"),
        # Without an order name the key is left out, so the TS default applies.
        ("POST", "/dielines/to-cf2", {"templateCode": "STE", "params": STE}, "application/json"),
        (
            "POST",
            "/dielines/to-cf2",
            {"templateCode": "STE", "params": STE, "orderName": "order-1"},
            "application/json",
        ),
        (
            "POST",
            "/dielines/to-proof-pdf",
            {"templateCode": "STE", "params": STE, "title": "t"},
            "application/json",
        ),
        ("POST", "/preflight/run-preflight", {"doc": {"id": "d1", "panels": []}}, "application/json"),
        ("POST", "/ai/provider-name", {"env": {"AI_PROVIDER": "mock"}}, "application/json"),
    ]


async def test_ai_calls_send_the_ai_settings_and_wait_longer() -> None:
    seen: list[httpx.Request] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        if request.url.path == "/ai/generate-direction-set":
            return httpx.Response(200, json={"result": {"provider": "p", "directions": []}})
        if request.url.path == "/ai/generate-panel-artwork":
            return httpx.Response(200, json={"result": {"provider": "p", "svg": "<svg/>"}})
        return httpx.Response(200, json={"result": "<svg/>"})

    env = {"AI_PROVIDER": "remote", "OPENAI_API_KEY": "k"}
    engine = fake_bridge(handler, ai_env=env, timeout=7, ai_timeout=99)
    request: Any = {"productName": "P"}
    directions = await engine.generate_direction_set(request)
    artwork = await engine.generate_panel_artwork(request)
    await engine.to_svg("STE", STE)
    await engine.aclose()
    assert (directions.provider, directions.directions, artwork.svg) == ("p", [], "<svg/>")
    assert [json.loads(r.content) for r in seen[:2]] == [{"env": env, "request": request}] * 2
    assert [r.extensions["timeout"]["read"] for r in seen] == [99, 99, 7]


async def test_numbers_that_are_not_json_are_refused_before_sending() -> None:
    engine = fake_bridge(answer(200, {"result": 0}))
    with pytest.raises(ValueError, match="JSON"):
        await engine.printed_area_mm2("STE", {"L": math.nan, "W": 40, "H": 150})
    await engine.aclose()


# ------------------------------------------------------- how answers map ---


async def test_domain_error_keeps_the_engine_message() -> None:
    engine = fake_bridge(
        answer(422, {"error": {"kind": "domain", "message": "Unknown dieline template: NOPE"}})
    )
    with pytest.raises(DomainError) as caught:
        await engine.instantiate("NOPE", {})
    assert type(caught.value) is DomainError
    assert str(caught.value) == "Unknown dieline template: NOPE"
    await engine.aclose()


async def test_provider_and_config_errors() -> None:
    provider = {"error": {"kind": "provider", "provider": "replicate:a/b", "message": "HTTP 401"}}
    engine = fake_bridge(answer(502, provider))
    with pytest.raises(AiProviderError) as caught:
        await engine.generate_panel_artwork({})  # type: ignore[typeddict-item]
    assert (caught.value.provider, caught.value.message, str(caught.value)) == (
        "replicate:a/b",
        "HTTP 401",
        "HTTP 401",
    )

    config = {"error": {"kind": "config", "message": "AI_PROVIDER must be mock or remote, got flux"}}
    engine = fake_bridge(answer(500, config))
    with pytest.raises(AiProviderMisconfigured, match="^AI_PROVIDER must be mock or remote, got flux$"):
        await engine.ai_provider_name()
    await engine.aclose()


@pytest.mark.parametrize(
    ("status", "body"),
    [
        (400, {"error": {"kind": "bad_request", "message": "missing field: params"}}),
        (404, {"error": {"kind": "not_found", "message": "no such endpoint: POST /x"}}),
        (500, {"error": {"kind": "internal", "message": "boom"}}),
        (500, {"error": {"kind": "domain", "message": 42}}),  # message is not text
        (502, {"error": {"kind": "provider", "message": "no provider name"}}),
        (200, {"something": "else"}),  # e.g. another server on that port
        (200, ["result"]),
        (404, {"message": "Cannot POST /cost/printed-area-mm2", "error": "Not Found", "statusCode": 404}),
    ],
)
async def test_answers_that_are_not_engine_errors_are_engine_unavailable(status: int, body: object) -> None:
    engine = fake_bridge(answer(status, body))
    with pytest.raises(EngineUnavailable):
        await engine.printed_area_mm2("STE", STE)
    await engine.aclose()


async def test_body_that_is_not_json_is_engine_unavailable() -> None:
    engine = fake_bridge(lambda request: httpx.Response(502, text="<html>Bad Gateway</html>"))
    with pytest.raises(EngineUnavailable, match="not JSON"):
        await engine.to_svg("STE", STE)
    engine = fake_bridge(lambda request: httpx.Response(200, content=b"\xff\xfe{"))
    with pytest.raises(EngineUnavailable, match="not JSON"):
        await engine.to_svg("STE", STE)
    await engine.aclose()


CALLS: dict[str, Callable[[HttpEngineClient], Any]] = {
    "templates": lambda e: e.templates(),
    "instantiate": lambda e: e.instantiate("STE", STE),
    "sheet_bounds": lambda e: e.sheet_bounds("STE", STE),
    "panel_areas_mm2": lambda e: e.panel_areas_mm2("STE", STE),
    "printed_area_mm2": lambda e: e.printed_area_mm2("STE", STE),
    "to_svg": lambda e: e.to_svg("STE", STE),
    "to_dxf": lambda e: e.to_dxf("STE", STE),
    "to_proof_pdf": lambda e: e.to_proof_pdf("STE", STE, "title"),
    "run_preflight": lambda e: e.run_preflight({}),
    "ai_provider_name": lambda e: e.ai_provider_name(),
    "generate_direction_set": lambda e: e.generate_direction_set({}),  # type: ignore[typeddict-item]
}


@pytest.mark.parametrize(
    ("method", "result"),
    [
        ("to_svg", 42),
        ("to_dxf", None),
        ("templates", {"STE": {}}),
        ("instantiate", {"graph": {}, "issues": []}),  # no graphHash
        ("printed_area_mm2", "39000"),
        ("printed_area_mm2", True),
        ("printed_area_mm2", None),  # what JSON.stringify makes of NaN
        ("sheet_bounds", {"minX": 0, "minY": 0, "maxX": 1}),
        ("panel_areas_mm2", [["front", 1, 2]]),
        ("panel_areas_mm2", [[1, 2]]),
        ("to_proof_pdf", {"pdfBase64": "not base64!"}),
        ("to_proof_pdf", "JVBERi0="),
        ("run_preflight", []),
        ("ai_provider_name", {"name": None}),
        ("generate_direction_set", {"provider": "p", "directions": {}}),
    ],
)
async def test_results_of_the_wrong_shape_are_engine_unavailable(method: str, result: object) -> None:
    engine = fake_bridge(answer(200, {"result": result}))
    with pytest.raises(EngineUnavailable, match="unexpected result|invalid base64"):
        await CALLS[method](engine)
    await engine.aclose()


async def test_numbers_that_json_cannot_hold_arrive_as_strings() -> None:
    engine = fake_bridge(
        answer(200, {"result": [["a", "Infinity"], ["b", "-Infinity"], ["c", "NaN"], ["a", 5]]})
    )
    areas = await engine.panel_areas_mm2("STE", STE)
    # A repeated panel id keeps its first position and its last value, like a JS Map.
    assert list(areas) == ["a", "b", "c"]
    assert areas["a"] == 5.0 and areas["b"] == -math.inf and math.isnan(areas["c"])
    engine = fake_bridge(answer(200, {"result": 39000}))
    area = await engine.printed_area_mm2("STE", STE)
    assert area == 39000 and isinstance(area, float)
    await engine.aclose()


async def test_transport_failures_are_engine_unavailable() -> None:
    def refuse(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("connection refused", request=request)

    def hang(request: httpx.Request) -> httpx.Response:
        raise httpx.ReadTimeout("timed out", request=request)

    def drop(request: httpx.Request) -> httpx.Response:
        raise httpx.RemoteProtocolError("server disconnected", request=request)

    for handler, text in ((refuse, "unreachable"), (hang, "timed out"), (drop, "failed on")):
        engine = fake_bridge(handler)
        with pytest.raises(EngineUnavailable, match=text):
            await engine.instantiate("STE", STE)
        await engine.aclose()


async def test_nothing_listening_is_engine_unavailable() -> None:
    # Port 9 ("discard") has nothing listening, as in tests/helpers.py.
    engine = HttpEngineClient("http://127.0.0.1:9")
    with pytest.raises(EngineUnavailable, match="unreachable"):
        await engine.instantiate("STE", STE)
    await engine.aclose()


async def test_closed_client_opens_a_new_connection_pool_on_next_use() -> None:
    engine = fake_bridge(answer(200, {"result": "<svg/>"}))
    assert await engine.to_svg("STE", STE) == "<svg/>"
    await engine.aclose()
    await engine.aclose()  # closing twice is fine
    assert await engine.to_svg("STE", STE) == "<svg/>"
    await engine.aclose()
