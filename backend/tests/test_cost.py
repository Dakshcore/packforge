"""The cost model, sustainability score and material swap (packages/cost/test/cost.test.ts, plus fixtures).

The fixture files hold each input as JSON text and the TS result as JSON text
(tools/dump_cost_fixtures.mjs). The tests run the Python port on the same
input and compare the JSON text character for character.

The printed area comes from the dieline engine. `FakeEngine` answers with the
areas the TS code computed for exactly those templates and parameters, so the
cost arithmetic is compared with the TS code end to end.
"""

import json
import math
from collections.abc import Callable
from typing import Any

import pytest

from app.domain.cost import (
    INHERITED_SUBSTRATE,
    SUBSTRATES,
    CostEngine,
    CostInput,
    SwapBaseline,
    estimate_cost,
    lookup_substrate,
    material_swap,
    printed_area_mm2,
    substrates_json,
    sustainability_score,
)
from app.domain.shared import DomainError
from app.domain.shared.js import (
    OBJECT_PROTOTYPE_KEYS,
    js_div,
    js_math_max,
    js_math_min,
    js_number_to_string,
    js_stringify,
)
from tests.helpers import load_fixture

MATERIALS = load_fixture("cost_materials.json")
MODEL = load_fixture("cost_model.json")
SUSTAINABILITY = load_fixture("cost_sustainability.json")


def _mark_special_numbers(value: Any) -> Any:
    """NaN, ±Infinity and -0 as {"$num": ...}, as the fixture script writes them (JSON has none of them).

    (The same helper as in test_rules.py.)
    """
    if isinstance(value, float):
        if math.isnan(value):
            return {"$num": "NaN"}
        if math.isinf(value):
            return {"$num": "Infinity" if value > 0 else "-Infinity"}
        if value == 0 and math.copysign(1.0, value) < 0:
            return {"$num": "-0"}
        return value
    if isinstance(value, dict):
        return {key: _mark_special_numbers(item) for key, item in value.items()}
    if isinstance(value, list):
        return [_mark_special_numbers(item) for item in value]
    return value


def encode(value: Any) -> str:
    return js_stringify(_mark_special_numbers(value))


def outcome(fn: Callable[[], Any]) -> dict[str, str]:
    """{"result": JSON text} or {"throws": message}, like the fixture script records."""
    try:
        return {"result": encode(fn())}
    except DomainError as error:
        return {"throws": str(error)}


def expected(case: dict[str, Any]) -> dict[str, str]:
    return {key: case[key] for key in ("result", "throws") if key in case}


class FakeEngine:
    """Answers printed_area_mm2 with the TS code's result for the same template and parameters."""

    def __init__(self) -> None:
        self.answers = {(entry["templateCode"], entry["params"]): entry for entry in MODEL["areas"]}
        self.calls: list[tuple[str, str]] = []

    async def printed_area_mm2(self, template_code: str, params: dict[str, float]) -> float:
        # js_stringify writes the parameters as JSON.stringify did in the fixture script.
        key = (template_code, js_stringify(params))
        self.calls.append(key)
        answer = self.answers[key]
        if "throws" in answer:
            raise DomainError(answer["throws"])
        return float(answer["area"])


def fake_engine() -> FakeEngine:
    engine = FakeEngine()
    _: CostEngine = engine  # FakeEngine has the interface estimate_cost needs
    return engine


TS_TEST_INPUT = CostInput.model_validate(json.loads(MODEL["estimate"][0]["input"]))


# --- ported from cost.test.ts ---


async def test_unit_price_falls_as_quantity_rises_and_tooling_amortizes() -> None:
    tiers = await estimate_cost(TS_TEST_INPUT, fake_engine())
    assert len(tiers) == 5
    for i in range(1, len(tiers)):
        assert tiers[i]["unitPriceInr"] < tiers[i - 1]["unitPriceInr"], f"tier {i}"
    assert tiers[0]["breakdown"]["dieToolingInr"] > tiers[4]["breakdown"]["dieToolingInr"] * 100


async def test_over_target_flag_fires_at_low_tiers() -> None:
    tiers = await estimate_cost(TS_TEST_INPUT, fake_engine())
    assert tiers[0]["overTarget"]
    assert not tiers[-1]["overTarget"]


def test_sustainability_kraft_beats_metallized_and_suggestions_fire() -> None:
    kraft = sustainability_score("KRAFT", 4)
    met = sustainability_score("MET_PET", 4)
    assert kraft["score"] > met["score"] + 20
    assert len(met["suggestions"]) >= 2
    assert kraft["score"] <= 100


async def test_material_swap_kraft_is_cheaper_and_greener_than_sbs() -> None:
    tiers = await estimate_cost(TS_TEST_INPUT, fake_engine())
    swap = material_swap(
        SwapBaseline(substrate="SBS", unit_price_inr=tiers[2]["unitPriceInr"], colors=4), "KRAFT"
    )
    assert swap["deltaInr"] < 0
    assert swap["deltaScore"] > 0


async def test_unknown_substrate_throws() -> None:
    with pytest.raises(DomainError):
        await estimate_cost(TS_TEST_INPUT.model_copy(update={"substrate": "UNOBTAINIUM"}), fake_engine())
    assert SUBSTRATES["SBS"].price_per_kg_inr > 0


# --- behaviour worth pinning down on its own ---


async def test_ste_printed_area_sanity_value() -> None:
    engine = fake_engine()
    assert await engine.printed_area_mm2("STE", {"L": 90, "W": 40, "H": 150}) == 39000


async def test_unknown_substrate_is_reported_before_the_engine_is_called() -> None:
    engine = fake_engine()
    bad = TS_TEST_INPUT.model_copy(update={"substrate": "UNOBTAINIUM", "template_code": "NOPE"})
    with pytest.raises(DomainError, match="^unknown substrate: UNOBTAINIUM$"):
        await estimate_cost(bad, engine)
    assert engine.calls == []


async def test_engine_errors_pass_through_unchanged() -> None:
    with pytest.raises(DomainError, match="^Unknown dieline template: NOPE$"):
        await estimate_cost(TS_TEST_INPUT.model_copy(update={"template_code": "NOPE"}), fake_engine())


async def test_tier_keys_are_in_the_typescript_order() -> None:
    tier = (await estimate_cost(TS_TEST_INPUT, fake_engine()))[0]
    assert list(tier) == ["qty", "unitPriceInr", "overTarget", "breakdown"]
    assert list(tier["breakdown"]) == [
        "substrateInr", "printingInr", "finishingInr", "dieToolingInr",
        "setupAmortizedInr", "wastageInr", "freightInr", "marginInr",
    ]  # fmt: skip


async def test_half_cents_round_up_like_math_round() -> None:
    """500 / 100000 = 0.005: Math.round gives 0.01, Python's round() would give 0.0."""
    tiers = await estimate_cost(TS_TEST_INPUT.model_copy(update={"qty_tiers": [100000]}), fake_engine())
    assert tiers[0]["breakdown"]["setupAmortizedInr"] == 0.01


async def test_inherited_names_compute_nan_instead_of_failing() -> None:
    """Oddity kept: SUBSTRATES["constructor"] and FINISH_SETUP_INR["constructor"] exist in JavaScript."""
    tier = (
        await estimate_cost(TS_TEST_INPUT.model_copy(update={"substrate": "constructor"}), fake_engine())
    )[0]
    assert math.isnan(tier["unitPriceInr"]) and tier["overTarget"] is False
    tier = (await estimate_cost(TS_TEST_INPUT.model_copy(update={"finishes": ["toString"]}), fake_engine()))[
        0
    ]
    assert math.isnan(tier["breakdown"]["finishingInr"]) and not math.isnan(tier["breakdown"]["substrateInr"])
    assert math.isnan(sustainability_score("__proto__", 4)["score"])


def test_js_helpers() -> None:
    assert js_div(1, 0) == math.inf and js_div(-1, 0) == -math.inf and js_div(1, -0.0) == -math.inf
    assert math.isnan(js_div(0, 0)) and math.isnan(js_div(math.nan, 0))
    assert math.isnan(js_math_min(100, math.nan)) and math.isnan(js_math_max(math.nan, 0))
    assert math.copysign(1, js_math_max(-0.0, 0)) == 1 and math.copysign(1, js_math_min(0, -0.0)) == -1
    # Why: Python's min/max let NaN through or not depending on the argument order.
    assert min(100, math.nan) == 100


# --- against the TS output ---


def test_substrates_json_matches_typescript() -> None:
    assert js_stringify(substrates_json()) == MATERIALS["substrates"]


def test_object_prototype_names_match_javascript() -> None:
    assert sorted(OBJECT_PROTOTYPE_KEYS) == MATERIALS["objectPrototypeNames"]


@pytest.mark.parametrize("case", MATERIALS["lookups"], ids=lambda case: repr(case["code"]))
def test_lookup_matches_typescript(case: dict[str, Any]) -> None:
    found = lookup_substrate(case["code"])
    assert (found is not None) == case["found"]
    if found is not None and case["code"] not in SUBSTRATES:
        assert found is INHERITED_SUBSTRATE


@pytest.mark.parametrize("case", MODEL["printedArea"], ids=lambda case: case["name"])
def test_printed_area_of_a_graph_matches_typescript(case: dict[str, Any]) -> None:
    area = printed_area_mm2(json.loads(case["graph"]))
    assert js_number_to_string(area) == case["area"] and math.copysign(1, area) == math.copysign(
        1, float(case["area"])
    )


@pytest.mark.parametrize("case", MODEL["estimate"], ids=lambda case: case["name"])
async def test_estimate_matches_typescript(case: dict[str, Any]) -> None:
    cost_input = CostInput.model_validate(json.loads(case["input"]))
    engine = fake_engine()
    try:
        result = {"result": encode(await estimate_cost(cost_input, engine))}
    except DomainError as error:
        result = {"throws": str(error)}
    assert result == expected(case)
    expected_calls = (
        [(cost_input.template_code, js_stringify(cost_input.params))] if case["engineCalled"] else []
    )
    assert engine.calls == expected_calls


@pytest.mark.parametrize(
    "case", SUSTAINABILITY["score"], ids=lambda case: f"{case['substrate']!r}-{case['colors']}"
)
def test_sustainability_matches_typescript(case: dict[str, Any]) -> None:
    assert outcome(lambda: sustainability_score(case["substrate"], case["colors"])) == expected(case)


@pytest.mark.parametrize(
    "case", SUSTAINABILITY["swap"], ids=lambda case: f"{case['base']}->{case['candidate']!r}"
)
def test_material_swap_matches_typescript(case: dict[str, Any]) -> None:
    base = SwapBaseline.model_validate(json.loads(case["base"]))
    assert outcome(lambda: material_swap(base, case["candidate"])) == expected(case)


def test_the_engine_client_provides_what_the_cost_model_needs() -> None:
    """CostEngine (here) and app.engine's EngineClient were written in parallel; keep them in step."""
    import inspect

    from app.engine import EngineClient

    assert inspect.signature(CostEngine.printed_area_mm2) == inspect.signature(EngineClient.printed_area_mm2)
