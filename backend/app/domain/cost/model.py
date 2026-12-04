"""Deterministic costing model (packages/cost/src/model.ts, spec 5.8). Currency INR.

No machine learning: plain arithmetic with an auditable breakdown. Every
calculation below keeps the TS operation order and runs on floats, so each
step rounds exactly as JavaScript's does; the fixture tests compare the
results with the TS code's, digit for digit.

The one change from the TS code: the dieline geometry. The TS function calls
`instantiate(templateCode, params)` from packages/dielines and sums the panel
areas itself. Here the dieline engine is a separate component (app/engine,
prompt 5), reached through the `CostEngine` interface below, so
`estimate_cost` is async and takes the engine as an argument.

Results are plain dicts with keys in the TS order. Some values can be NaN or
Infinity (see PORTING_NOTES.md, prompt 4c): the route must write those as
null, as JavaScript's JSON.stringify does, for example by rendering the
response with app.domain.shared.js.js_stringify.
"""

import math
from typing import Any, Protocol, TypedDict

from app.domain.cost._js import OBJECT_PROTOTYPE_KEYS, js_div, js_double
from app.domain.cost.materials import lookup_substrate
from app.domain.shared import DomainError, JsNumber
from app.domain.shared.js import js_math_round
from app.schema import ApiModel


class CostEngine(Protocol):
    """The part of the dieline engine the cost model needs. app.engine's EngineClient provides it."""

    async def printed_area_mm2(self, template_code: str, params: dict[str, float]) -> float:
        """packages/cost's printedAreaMm2(instantiate(templateCode, params).graph).

        That is the summed |polygon area| of the panels whose role is "body",
        "base" or "lid" (see `printed_area_mm2` below). Where instantiate
        throws (unknown template, missing parameter), this raises DomainError
        with the same message.
        """
        ...


class CostBreakdown(TypedDict):
    substrateInr: float
    printingInr: float
    finishingInr: float
    dieToolingInr: float
    setupAmortizedInr: float
    wastageInr: float
    freightInr: float
    marginInr: float


class CostTier(TypedDict):
    # Key order of the TS object literal (overTarget before breakdown).
    qty: float
    unitPriceInr: float
    overTarget: bool
    breakdown: CostBreakdown


class CostInput(ApiModel):
    """The TS `CostInput` interface. The API's request model adds the limits (gsm > 0, ...)."""

    template_code: str
    params: dict[str, JsNumber]
    substrate: str
    gsm: JsNumber
    colors: JsNumber
    finishes: list[str]
    qty_tiers: list[JsNumber]
    target_unit_cost_inr: JsNumber | None = None
    waste_pct: JsNumber | None = None
    freight_per_kg_inr: JsNumber | None = None
    margin_pct: JsNumber | None = None


def _polygon_area(points: list[dict[str, Any]]) -> float:
    """Signed area (shoelace formula), as packages/dielines' polygonArea computes it."""
    a = 0.0
    n = len(points)
    for i in range(n):
        p = points[i]
        q = points[(i + 1) % n]
        a += js_double(p["x"]) * js_double(q["y"]) - js_double(q["x"]) * js_double(p["y"])
    return a / 2


def printed_area_mm2(graph: dict[str, Any]) -> float:
    """Printed area = sum of the body/base/lid panel areas of a dieline graph (JSON).

    Flaps and tabs are on the same sheet but priced through the sheet
    utilisation factor in estimate_cost. The engine's
    `printed_area_mm2(template_code, params)` is this function applied to
    the graph its instantiate builds.
    """
    a = 0.0
    for p in graph["panels"]:
        if p["role"] in ("body", "base", "lid"):
            a += abs(_polygon_area(p["polygon"]))
    return a


PLATE_COST_INR = 1200
DIE_COST_INR = 4500
FINISH_SETUP_INR: dict[str, float] = {"foil": 2500, "emboss": 3500, "spot-uv": 1800}
FINISH_UNIT_INR: dict[str, float] = {"foil": 1.2, "emboss": 1.5, "spot-uv": 0.8}


def _finish_price(table: dict[str, float], finish: str) -> float:
    """`table[finish] ?? 0`, as the TS reduce adds it.

    An unknown finish costs 0. An inherited name ("constructor", "toString",
    ...) finds a function or Object.prototype on the JavaScript object, and
    adding that to the running total turns the total into text
    ("0function Object() { [native code] }"). Every later use of that total
    gives NaN, so NaN here gives the same results (PORTING_NOTES.md, prompt 4c).
    """
    if finish in table:
        return table[finish]
    if finish in OBJECT_PROTOTYPE_KEYS:
        return math.nan
    return 0


def _r2(v: float) -> float:
    """Math.round(v * 100) / 100: two decimals, halves rounded up."""
    return js_math_round(v * 100) / 100


async def estimate_cost(cost_input: CostInput, engine: CostEngine) -> list[CostTier]:
    """One price tier per quantity in qty_tiers, in the given order.

    Raises DomainError("unknown substrate: <code>") before the engine is
    called, and passes on the engine's DomainError for a bad template or
    parameters. The API runs it inside invalid(), so both become 422.
    """
    sub = lookup_substrate(cost_input.substrate)
    if sub is None:
        raise DomainError("unknown substrate: " + cost_input.substrate)
    printed_area = await engine.printed_area_mm2(cost_input.template_code, cost_input.params)
    area_m2 = (js_double(printed_area) * 1.35) / 1e6  # 1.35 sheet-utilisation factor
    weight_kg = (area_m2 * js_double(cost_input.gsm)) / 1000
    # `x ?? default`: only a missing value takes the default; 0 stays 0.
    waste = js_double(8 if cost_input.waste_pct is None else cost_input.waste_pct) / 100
    freight = (
        js_double(45 if cost_input.freight_per_kg_inr is None else cost_input.freight_per_kg_inr) * weight_kg
    )
    margin_pct = js_double(0 if cost_input.margin_pct is None else cost_input.margin_pct)
    colors = js_double(cost_input.colors)
    price_per_kg = js_double(sub.price_per_kg_inr)
    # reduce((n, f) => n + (TABLE[f] ?? 0), 0): summed left to right from 0.
    finish_setup: float = 0
    finish_unit: float = 0
    for f in cost_input.finishes:
        finish_setup = finish_setup + _finish_price(FINISH_SETUP_INR, f)
    for f in cost_input.finishes:
        finish_unit = finish_unit + _finish_price(FINISH_UNIT_INR, f)

    out: list[CostTier] = []
    for qty in cost_input.qty_tiers:
        q = js_double(qty)
        substrate_inr = weight_kg * price_per_kg * (1 + waste)
        printing_inr = colors * 0.35 + js_div(colors * PLATE_COST_INR, q)
        finishing_inr = finish_unit + js_div(finish_setup, q)
        die_tooling_inr = js_div(DIE_COST_INR, q)
        # Oddity kept: both branches are 0, so finishes never add setup cost here.
        # The "0 +" stays: it turns a -0 from 500 / -Infinity into 0, as in JavaScript.
        setup_amortized_inr = (0 if finish_setup > 0 else 0) + js_div(500, q)  # press setup baseline
        # Reported, but not part of the subtotal: substrate_inr already includes the waste.
        wastage_inr = substrate_inr * waste
        subtotal = (
            substrate_inr + printing_inr + finishing_inr + die_tooling_inr + setup_amortized_inr + freight
        )
        margin_inr = subtotal * (margin_pct / 100)
        unit = js_math_round((subtotal + margin_inr) * 100) / 100
        out.append(
            {
                "qty": qty,
                "unitPriceInr": unit,
                # NaN > x is false in both languages, so a NaN price is never over target.
                "overTarget": cost_input.target_unit_cost_inr is not None
                and unit > js_double(cost_input.target_unit_cost_inr),
                "breakdown": {
                    "substrateInr": _r2(substrate_inr),
                    "printingInr": _r2(printing_inr),
                    "finishingInr": _r2(finishing_inr),
                    "dieToolingInr": _r2(die_tooling_inr),
                    "setupAmortizedInr": _r2(setup_amortized_inr),
                    "wastageInr": _r2(wastage_inr),
                    "freightInr": _r2(freight),
                    "marginInr": _r2(margin_inr),
                },
            }
        )
    return out
