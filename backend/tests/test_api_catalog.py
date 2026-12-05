"""The catalog routes (app/routers/catalog.py, CONTRACT.md section 5.1) over HTTP.

Ports these cases of apps/api/test/e2e.test.mjs:
- "health is public; everything else needs auth"
- "dev-header auth is refused when not enabled and in production"
- "catalog, dieline and cost endpoints wrap the packages"
- "AI directions spend credits and stop at zero with 402"
and adds a test for every other route and error path in 5.1.

The engine runs in the engine bridge (the `engine_api` fixture); tests that
need no engine use `api`, whose bridge address is unreachable.
"""

from collections.abc import AsyncIterator
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app import ledger
from app.engine import AiProviderError, GeneratedDirections
from app.errors import BodyHttpError, HttpError, PlainHttpError
from app.main import create_app
from app.routers.catalog import DirectionsIn, _run_inline
from tests.conftest import ApiFactory
from tests.dbtools import fetch
from tests.helpers import client_for, make_settings, who

STE = {"templateCode": "STE", "params": {"L": 90, "W": 40, "H": 150}, "substrate": "SBS", "gsm": 350}
DIRECTIONS = {"productName": "Chai", "category": "food", "minimalism": 50}
INTERNAL = {"statusCode": 500, "message": "Internal server error"}


def issue_paths(response: httpx.Response) -> list[str]:
    """The `path` of each issue in a 400 "validation failed" body."""
    body = response.json()
    assert response.status_code == 400, body
    assert body["message"] == "validation failed"
    return [issue["path"] for issue in body["issues"]]


# --- e2e: "health is public; everything else needs auth" ---


async def test_health_is_public_and_everything_else_needs_auth(engine_api: httpx.AsyncClient) -> None:
    assert (await engine_api.get("/health")).json() == {"status": "ok", "db": "ok"}
    assert (await engine_api.get("/templates")).status_code == 200
    assert (await engine_api.get("/projects")).status_code == 401
    # An unknown role is refused, not treated as a Viewer.
    assert (await engine_api.get("/projects", headers=who("u-a", "org-a", "Boss"))).status_code == 401


# --- e2e: "dev-header auth is refused when not enabled and in production" ---


async def test_dev_headers_are_refused_when_not_enabled_and_in_production(api_factory: ApiFactory) -> None:
    async with api_factory(auth_mode=None) as off_api:
        off = await off_api.get("/projects", headers=who("u-a", "org-a"))
    async with api_factory(node_env="production") as prod_api:
        prod = await prod_api.get("/projects", headers=who("u-a", "org-a"))
    assert off.status_code == 401
    assert "authentication is not configured" in off.json()["message"]
    assert prod.status_code == 401


# --- e2e: "catalog, dieline and cost endpoints wrap the packages" ---


async def test_catalog_dieline_and_cost_endpoints_wrap_the_packages(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    templates = (await engine_api.get("/templates")).json()
    assert any(t["code"] == "STE" for t in templates)
    inst = await engine_api.post(
        "/dielines/instantiate", headers=h, json={"templateCode": "STE", "params": STE["params"]}
    )
    assert inst.status_code == 200
    assert len(inst.json()["graph"]["panels"]) > 0
    assert all(c in "0123456789abcdef" for c in inst.json()["graphHash"])
    nope = await engine_api.post(
        "/dielines/instantiate", headers=h, json={"templateCode": "NOPE", "params": {}}
    )
    assert nope.status_code == 422
    assert (
        await engine_api.post("/dielines/instantiate", headers=h, json={"templateCode": "STE"})
    ).status_code == 400
    cost = await engine_api.post(
        "/cost/estimate", headers=h, json={**STE, "colors": 4, "finishes": ["foil"], "qtyTiers": [100, 1000]}
    )
    assert cost.status_code == 200
    assert len(cost.json()["tiers"]) == 2
    assert cost.json()["tiers"][0]["unitPriceInr"] > cost.json()["tiers"][1]["unitPriceInr"]


# --- 2-4: the public catalogue ---


async def test_templates_lists_the_ten_templates_in_registry_order(engine_api: httpx.AsyncClient) -> None:
    response = await engine_api.get("/templates")
    assert response.status_code == 200
    templates = response.json()
    assert [t["code"] for t in templates] == [
        "STE", "RTE", "AUTO_BOTTOM", "MAILER", "RSC", "TRAY", "TWO_PIECE", "SLEEVE", "POUCH", "LABEL",
    ]  # fmt: skip
    assert all(list(t) == ["code", "family", "name", "required"] for t in templates)
    assert {"L", "W", "H"} <= set(templates[0]["required"])


async def test_templates_is_a_500_when_the_engine_is_down(api: httpx.AsyncClient) -> None:
    # The TS API had the engine in-process; here it is the bridge, and a bridge
    # that cannot be reached is a server fault (PORTING_NOTES.md, prompt 5).
    response = await api.get("/templates")
    assert response.status_code == 500
    assert response.json() == INTERNAL


async def test_substrates_and_plans_are_public(api: httpx.AsyncClient) -> None:
    substrates = (await api.get("/substrates")).json()
    assert list(substrates) == ["SBS", "KRAFT", "RECYCLED_BOARD", "CORRUGATED", "MONO_PE", "MET_PET"]
    assert list(substrates["SBS"]) == [
        "name",
        "family",
        "pricePerKgInr",
        "recyclability",
        "recycledContentPct",
        "plasticFree",
        "monoMaterial",
    ]
    plans = (await api.get("/plans")).json()
    assert list(plans) == ["plans", "creditCostPerAction"]
    assert list(plans["plans"]) == ["FREE", "PRO", "BUSINESS"]
    assert plans["plans"]["FREE"] == {
        "code": "FREE", "name": "Free", "monthlyInr": 0, "monthlyCredits": 30, "maxProjects": 3,
        "seats": 1, "whiteLabel": False, "watermarkExports": True,
    }  # fmt: skip
    assert plans["creditCostPerAction"] == {"generation": 10, "render": 2, "export": 5}


# --- 5-6: dielines ---


async def test_instantiate_needs_a_signed_in_caller(engine_api: httpx.AsyncClient) -> None:
    response = await engine_api.post("/dielines/instantiate", json={"templateCode": "STE", "params": {}})
    assert response.status_code == 401


async def test_instantiate_returns_the_graph_its_issues_and_hash(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    body = {"templateCode": "STE", "params": STE["params"]}
    first = await engine_api.post("/dielines/instantiate", headers=h, json=body)
    second = await engine_api.post("/dielines/instantiate", headers=h, json=body)
    assert first.status_code == 200
    assert list(first.json()) == ["graph", "issues", "graphHash"]
    assert first.json()["graph"]["templateCode"] == "STE"
    assert isinstance(first.json()["issues"], list)
    assert first.json()["graphHash"] == second.json()["graphHash"]  # deterministic


async def test_instantiate_refusals(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    nope = await engine_api.post(
        "/dielines/instantiate", headers=h, json={"templateCode": "NOPE", "params": {}}
    )
    assert nope.json() == {
        "message": "Unknown dieline template: NOPE",
        "error": "Unprocessable Entity",
        "statusCode": 422,
    }
    missing = await engine_api.post(
        "/dielines/instantiate", headers=h, json={"templateCode": "STE", "params": {}}
    )
    assert missing.status_code == 422
    assert missing.json()["error"] == "Unprocessable Entity"
    # Bad input is a 400 before any engine call.
    assert issue_paths(await engine_api.post("/dielines/instantiate", headers=h, json={"params": {}})) == [
        "templateCode"
    ]
    empty = await engine_api.post("/dielines/instantiate", headers=h, json={"templateCode": "", "params": {}})
    assert issue_paths(empty) == ["templateCode"]
    # 1e400 is Infinity once parsed: not a finite number.
    infinite = await engine_api.post(
        "/dielines/instantiate",
        headers={**h, "content-type": "application/json"},
        content=b'{"templateCode": "STE", "params": {"L": 1e400}}',
    )
    assert issue_paths(infinite) == ["params.L"]


async def test_instantiate_drops_a_proto_key_from_params(engine_api: httpx.AsyncClient) -> None:
    # zod's z.record leaves "__proto__" out of the object it returns, so the
    # engine never sees it (measured with zod 3.25.76).
    h = who("u-cat", "org-cat")
    plain = await engine_api.post(
        "/dielines/instantiate", headers=h, json={"templateCode": "STE", "params": STE["params"]}
    )
    proto = await engine_api.post(
        "/dielines/instantiate",
        headers={**h, "content-type": "application/json"},
        content=b'{"templateCode": "STE", "params": {"__proto__": 5, "L": 90, "W": 40, "H": 150}}',
    )
    assert proto.status_code == 200
    assert proto.json()["graphHash"] == plain.json()["graphHash"]


async def test_preview_svg(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    response = await engine_api.post(
        "/dielines/preview-svg", headers=h, json={"templateCode": "STE", "params": STE["params"]}
    )
    assert response.status_code == 200
    assert list(response.json()) == ["svg", "issues"]
    assert response.json()["svg"].startswith('<?xml version="1.0" encoding="UTF-8"?>\n<svg ')
    nope = await engine_api.post(
        "/dielines/preview-svg", headers=h, json={"templateCode": "NOPE", "params": {}}
    )
    assert nope.status_code == 422
    assert nope.json()["message"] == "Unknown dieline template: NOPE"
    assert issue_paths(await engine_api.post("/dielines/preview-svg", headers=h, json={})) == [
        "templateCode",
        "params",
    ]
    assert (await engine_api.post("/dielines/preview-svg", json={})).status_code == 401


# --- 7-9: costing and sustainability ---


async def test_cost_estimate(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    body = {**STE, "colors": 4, "qtyTiers": [500], "wastePct": 10, "marginPct": 20, "freightPerKgInr": 0}
    response = await engine_api.post("/cost/estimate", headers=h, json=body)
    assert response.status_code == 200
    assert response.json()["currency"] == "INR"
    assert [tier["qty"] for tier in response.json()["tiers"]] == [500]


async def test_cost_estimate_refusals(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    base = {**STE, "colors": 4, "qtyTiers": [100]}
    unknown = await engine_api.post("/cost/estimate", headers=h, json={**base, "substrate": "GOLD"})
    assert unknown.status_code == 422
    assert unknown.json()["error"] == "Unprocessable Entity"
    nope = await engine_api.post("/cost/estimate", headers=h, json={**base, "templateCode": "NOPE"})
    assert nope.json()["message"] == "Unknown dieline template: NOPE"
    bad = {
        "colors": [{"colors": 13}, {"colors": 1.5}, {"colors": -1}],
        "gsm": [{"gsm": 0}],
        "qtyTiers": [{"qtyTiers": []}],
        "qtyTiers.0": [{"qtyTiers": [0]}, {"qtyTiers": [1.5]}],
        "wastePct": [{"wastePct": 101}],
        "marginPct": [{"marginPct": -1}],
        "freightPerKgInr": [{"freightPerKgInr": -0.5}],
        "targetUnitCostInr": [{"targetUnitCostInr": 0}],
        "finishes.0": [{"finishes": [1]}],
    }
    for path, changes in bad.items():
        for change in changes:
            response = await engine_api.post("/cost/estimate", headers=h, json={**base, **change})
            assert issue_paths(response) == [path], change


async def test_sustainability(api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    response = await api.post("/cost/sustainability", headers=h, json={"substrate": "KRAFT", "colors": 2})
    assert response.status_code == 200
    assert isinstance(response.json()["score"], int | float)
    unknown = await api.post("/cost/sustainability", headers=h, json={"substrate": "GOLD", "colors": 2})
    assert unknown.status_code == 422
    assert unknown.json()["error"] == "Unprocessable Entity"
    assert issue_paths(
        await api.post("/cost/sustainability", headers=h, json={"substrate": "", "colors": 13})
    ) == [
        "substrate",
        "colors",
    ]
    assert (
        await api.post("/cost/sustainability", json={"substrate": "KRAFT", "colors": 2})
    ).status_code == 401


async def test_material_swap(api: httpx.AsyncClient) -> None:
    h = who("u-cat", "org-cat")
    body = {"substrate": "SBS", "colors": 4, "unitPriceInr": 12.5, "candidate": "KRAFT"}
    response = await api.post("/cost/material-swap", headers=h, json=body)
    assert response.status_code == 200
    assert isinstance(response.json(), dict)
    for change in ({"substrate": "GOLD"}, {"candidate": "GOLD"}):
        unknown = await api.post("/cost/material-swap", headers=h, json={**body, **change})
        assert unknown.json() == {
            "message": "unknown substrate",
            "error": "Unprocessable Entity",
            "statusCode": 422,
        }
    assert issue_paths(
        await api.post("/cost/material-swap", headers=h, json={**body, "unitPriceInr": 0})
    ) == ["unitPriceInr"]


# --- 10: AI directions ---


async def test_ai_directions_spend_credits_and_stop_at_zero_with_402(
    engine_api: httpx.AsyncClient, tables_url: str
) -> None:
    """e2e: "AI directions spend credits and stop at zero with 402"."""
    h = who("u-ai", "org-ai")
    balances = []
    for _ in range(3):
        response = await engine_api.post("/ai/directions", headers=h, json=DIRECTIONS)
        assert response.status_code == 200, response.json()
        assert response.json()["provider"] == "mock-procedural-v1"
        assert len(response.json()["directions"]) == 6
        balances.append(response.json()["creditsRemaining"])
    assert balances == [20, 10, 0]
    broke = await engine_api.post("/ai/directions", headers=h, json=DIRECTIONS)
    assert broke.status_code == 402
    assert broke.json() == {
        "statusCode": 402,
        "message": "insufficient credits: have 0, need 10 for generation",
    }
    entries = (await engine_api.get("/billing/ledger", headers=h)).json()
    assert len(entries) == 4
    assert entries[-1]["balanceAfter"] == 0
    assert [e["refId"] for e in entries] == [None, "directions:1", "directions:1", "directions:1"]
    viewer = await engine_api.post(
        "/ai/directions", headers=who("u-ai-view", "org-ai", "Viewer"), json=DIRECTIONS
    )
    assert viewer.status_code == 403
    rows = await fetch(
        tables_url, """SELECT action, "entityType", "entityId", data FROM "AuditEvent" ORDER BY seq"""
    )
    assert rows == [("ai.directions", "Org", "org-ai", {"provider": "mock-procedural-v1", "count": 6})] * 3


async def test_ai_directions_answer_and_options(engine_api: httpx.AsyncClient) -> None:
    h = who("u-ai2", "org-ai2")
    body = {**DIRECTIONS, "count": 8, "baseSeed": 7, "brandPalette": ["#aa0000"], "toneWords": ["warm"]}
    response = await engine_api.post("/ai/directions", headers=h, json=body)
    assert response.status_code == 200
    assert list(response.json()) == ["provider", "directions", "creditsRemaining"]
    assert len(response.json()["directions"]) == 8
    assert response.json()["creditsRemaining"] == 20
    assert (await engine_api.get("/billing/ledger", headers=h)).json()[-1]["refId"] == "directions:7"


async def test_ai_directions_async_flag_is_ignored_without_a_queue(engine_api: httpx.AsyncClient) -> None:
    # Without REDIS_URL the TS Jobs.run runs inline and answers the result: no 202.
    response = await engine_api.post(
        "/ai/directions", headers=who("u-ai3", "org-ai3"), json={**DIRECTIONS, "async": True}
    )
    assert response.status_code == 200
    assert response.json()["creditsRemaining"] == 20


async def test_ai_directions_bad_input_comes_before_the_role_check(engine_api: httpx.AsyncClient) -> None:
    viewer = who("u-ai4", "org-ai4", "Viewer")
    bad = {
        "productName": [{"productName": ""}, {"productName": "x" * 121}],
        "category": [{"category": ""}],
        "minimalism": [{"minimalism": 101}, {"minimalism": -1}],
        "count": [{"count": 5}, {"count": 11}, {"count": 6.5}],
        "baseSeed": [{"baseSeed": 1.5}],
        "async": [{"async": "yes"}],
        "toneWords.0": [{"toneWords": [3]}],
    }
    for path, changes in bad.items():
        for change in changes:
            response = await engine_api.post("/ai/directions", headers=viewer, json={**DIRECTIONS, **change})
            assert issue_paths(response) == [path], change
    refused = await engine_api.post("/ai/directions", headers=viewer, json=DIRECTIONS)
    assert refused.json() == {
        "message": "Viewers have read-only access",
        "error": "Forbidden",
        "statusCode": 403,
    }


async def test_ai_directions_misconfigured_provider_is_a_500_before_the_credit_check(
    api_factory: ApiFactory, engine_bridge_url: str
) -> None:
    h = who("u-ai5", "org-ai5")
    async with api_factory(engine_bridge_url=engine_bridge_url) as good:
        for _ in range(3):  # spend the 30 free credits
            assert (await good.post("/ai/directions", headers=h, json=DIRECTIONS)).status_code == 200
        assert (await good.post("/ai/directions", headers=h, json=DIRECTIONS)).status_code == 402
    async with api_factory(engine_bridge_url=engine_bridge_url, ai_provider="flux") as bad:
        response = await bad.post("/ai/directions", headers=h, json=DIRECTIONS)
        assert response.status_code == 500
        assert response.json() == INTERNAL
        # The role check still comes first.
        viewer = await bad.post("/ai/directions", headers=who("u-ai5v", "org-ai5", "Viewer"), json=DIRECTIONS)
        assert viewer.status_code == 403


class FakeEngine:
    """Wraps the bridge client; replaces the direction generator for one test."""

    def __init__(self, real: Any, generate: Any) -> None:
        self._real = real
        self._generate = generate

    def __getattr__(self, name: str) -> Any:
        return getattr(self._real, name)

    async def generate_direction_set(self, request: Any) -> GeneratedDirections:
        return await self._generate(request)


@pytest.fixture
async def fake_engine_app(
    tables_url: str, engine_bridge_url: str
) -> AsyncIterator[tuple[httpx.AsyncClient, Any]]:
    """An app whose engine's generate_direction_set the test sets: `app.state.generate = ...`."""
    app = create_app(
        make_settings(database_url=tables_url, auth_mode="dev-headers", engine_bridge_url=engine_bridge_url)
    )

    async def generate(request: Any) -> GeneratedDirections:
        return await app.state.generate(request)

    app.state.engine_client = FakeEngine(app.state.engine_client, generate)
    async with client_for(app) as client:
        yield client, app


async def test_ai_directions_provider_failure_is_a_502_and_spends_nothing(
    fake_engine_app: tuple[httpx.AsyncClient, Any],
) -> None:
    client, app = fake_engine_app

    async def fail(request: Any) -> GeneratedDirections:
        raise AiProviderError("mock-procedural-v1", "model overloaded")

    app.state.generate = fail
    h = who("u-ai6", "org-ai6")
    response = await client.post("/ai/directions", headers=h, json=DIRECTIONS)
    assert response.status_code == 502
    assert response.json() == {
        "statusCode": 502,
        "message": "direction provider mock-procedural-v1 failed: model overloaded",
    }
    assert (await client.get("/billing", headers=h)).json()["credits"] == 30


async def test_ai_directions_credits_spent_meanwhile_give_a_402_after_generating(
    fake_engine_app: tuple[httpx.AsyncClient, Any],
) -> None:
    # The pre-check passes, then another request spends the credits while the
    # provider works: the job's own spend refuses, in shape B (Jobs.process/unwrap).
    client, app = fake_engine_app
    real = app.state.engine_client._real

    async def drain(request: Any) -> GeneratedDirections:
        async with app.state.sessionmaker() as session, session.begin():
            for n in range(3):
                await ledger.spend(session, "org-ai7", "generation", "other:" + str(n))
        return await real.generate_direction_set(request)

    app.state.generate = drain
    response = await client.post("/ai/directions", headers=who("u-ai7", "org-ai7"), json=DIRECTIONS)
    assert response.json() == {
        "statusCode": 402,
        "message": "insufficient credits: have 0, need 10 for generation",
    }


@pytest.mark.parametrize(
    ("raised", "body"),
    [
        (HttpError(409, "x moved"), {"statusCode": 409, "message": "x moved"}),
        (BodyHttpError(422, {"message": "bad", "issues": []}), {"statusCode": 422, "message": "bad"}),
        (PlainHttpError(402, "no credits"), {"statusCode": 402, "message": "no credits"}),
    ],
)
async def test_errors_from_inline_work_come_back_in_shape_b(raised: Exception, body: dict[str, Any]) -> None:
    async def work() -> None:
        raise raised

    with pytest.raises(PlainHttpError) as caught:
        await _run_inline(work())
    assert caught.value.body == body


async def test_other_exceptions_from_inline_work_are_not_converted() -> None:
    async def work() -> None:
        raise KeyError("boom")

    with pytest.raises(KeyError):
        await _run_inline(work())


# --- a groundwork gap: the issue path for a number field of the wrong type ---


@pytest.mark.xfail(
    strict=True,
    reason="app/zod.py: ZNumber/ZFinite are a StrictInt | StrictFloat union, and Pydantic reports a"
    " union failure once per member, at 'params.L.int' and 'params.L.float'. CONTRACT.md section 2"
    " wants one issue at 'params.L'. Reported to the owner (PORTING_NOTES.md, prompt 7); remove"
    " this marker when app/zod.py is fixed.",
)
@pytest.mark.parametrize(
    ("route", "body", "path"),
    [
        ("/dielines/instantiate", {"templateCode": "STE", "params": {"L": "9"}}, "params.L"),
        ("/cost/material-swap", {"substrate": "SBS", "colors": 2, "unitPriceInr": "12", "candidate": "KRAFT"},
         "unitPriceInr"),
        ("/cost/material-swap", {"substrate": "SBS", "colors": 2, "unitPriceInr": None, "candidate": "KRAFT"},
         "unitPriceInr"),
    ],
)  # fmt: skip
async def test_a_number_of_the_wrong_type_is_one_issue_at_its_path(
    api: httpx.AsyncClient, route: str, body: dict[str, Any], path: str
) -> None:
    response = await api.post(route, headers=who("u-z", "org-z"), json=body)
    assert issue_paths(response) == [path]


async def test_a_number_of_the_wrong_type_is_refused_today(api: httpx.AsyncClient) -> None:
    """What the gap above looks like now: still a 400 "validation failed", with two issues."""
    response = await api.post(
        "/cost/sustainability", headers=who("u-z", "org-z"), json={"substrate": "SBS", "colors": None}
    )
    assert response.status_code == 400
    # colors is a ZInt (not a union), so it is one issue; a ZNumber field gives two.
    assert issue_paths(response) == ["colors"]
    swap = {"substrate": "SBS", "colors": 2, "unitPriceInr": None, "candidate": "KRAFT"}
    response = await api.post("/cost/material-swap", headers=who("u-z", "org-z"), json=swap)
    assert issue_paths(response) == ["unitPriceInr.int", "unitPriceInr.float"]


# --- a groundwork gap: snake_case field names are accepted too ---


@pytest.mark.xfail(
    strict=True,
    reason="app/schema.py: ApiModel has validate_by_name=True, so a request may also use the Python"
    " names ('unit_price_inr'). zod only knows 'unitPriceInr' and drops the other key, so the TS API"
    " answers 400. Reported to the owner (PORTING_NOTES.md, prompt 7); remove this marker when fixed.",
)
async def test_snake_case_field_names_are_dropped_like_unknown_keys(api: httpx.AsyncClient) -> None:
    swap = {"substrate": "SBS", "colors": 2, "unit_price_inr": 10, "candidate": "KRAFT"}
    response = await api.post("/cost/material-swap", headers=who("u-z", "org-z"), json=swap)
    assert issue_paths(response) == ["unitPriceInr"]


@pytest.mark.xfail(
    strict=True,
    reason="app/zod.py: ZInt keeps a JSON integer exact, however long. JavaScript reads a"
    " 400-digit integer as Infinity, which z.number().int() refuses, so the TS API answers 400."
    " Reported to the owner (PORTING_NOTES.md, prompt 7); remove this marker when fixed.",
)
def test_an_integer_too_big_for_a_double_is_refused() -> None:
    with pytest.raises(ValidationError):
        DirectionsIn.model_validate({**DIRECTIONS, "baseSeed": 10**400})


def test_an_integer_too_big_for_a_double_is_accepted_today() -> None:
    assert DirectionsIn.model_validate({**DIRECTIONS, "baseSeed": 10**400}).base_seed == 10**400


async def test_snake_case_field_names_are_accepted_today(api: httpx.AsyncClient) -> None:
    """What the gap above looks like now: the Python name works as well as the JSON name."""
    swap = {"substrate": "SBS", "colors": 2, "unit_price_inr": 10, "candidate": "KRAFT"}
    response = await api.post("/cost/material-swap", headers=who("u-z", "org-z"), json=swap)
    assert response.status_code == 200
