"""Sustainability score 0-100, improvement suggestions and the material-swap simulator.

Port of packages/cost/src/sustainability.ts (spec 5.8). Results are plain
dicts in the TS key order. For a substrate code that is an inherited
JavaScript name ("constructor", ...) the numbers come out NaN, as in the TS
code (see materials.py); the route must write them as null.
"""

from typing import TypedDict

from app.domain.cost._js import js_div, js_double, js_math_max, js_math_min
from app.domain.cost.materials import Substrate, lookup_substrate
from app.domain.shared import DomainError, JsNumber
from app.domain.shared.js import js_math_round
from app.schema import ApiModel


class SustainabilityParts(TypedDict):
    recyclability: float
    monoBonus: float
    recycledBonus: float
    plasticFreeBonus: float
    inkPenalty: float


class SustainabilityResult(TypedDict):
    score: float
    parts: SustainabilityParts
    suggestions: list[str]


class SwapBaseline(ApiModel):
    """The current material: `base` in the TS materialSwap(base, candidate)."""

    substrate: str
    unit_price_inr: JsNumber
    colors: JsNumber


class MaterialSwapResult(TypedDict):
    substrate: str
    estUnitPriceInr: float
    deltaInr: float
    deltaScore: float


def _known_substrate(code: str) -> Substrate:
    s = lookup_substrate(code)
    if s is None:
        raise DomainError("unknown substrate: " + code)
    return s


def sustainability_score(substrate: str, colors: float) -> SustainabilityResult:
    s = _known_substrate(substrate)
    c = js_double(colors)
    recyclability = js_math_round(js_double(s.recyclability) * 50)
    mono_bonus = 15 if s.mono_material else 0
    recycled_bonus = js_math_round((js_double(s.recycled_content_pct) / 100) * 15)
    plastic_free_bonus = 10 if s.plastic_free else 0
    ink_penalty = (c - 4) * 3 if c > 4 else 0
    # Math.max(0, Math.min(100, ...)): clamps to 0..100, but NaN stays NaN.
    score = js_math_max(
        0, js_math_min(100, recyclability + mono_bonus + recycled_bonus + plastic_free_bonus - ink_penalty)
    )
    suggestions: list[str] = []
    if not s.mono_material:
        suggestions.append("Switch to a mono-material substrate for kerbside recyclability")
    if not s.plastic_free:
        suggestions.append("Paper/board alternative removes plastic EPR category")
    if c > 4:
        suggestions.append("Reduce to 4 colours (or use CMYK process) to cut ink penalty")
    if js_double(s.recycled_content_pct) < 30:
        suggestions.append("Specify >=30% recycled content for EPR credit")
    return {
        "score": score,
        "parts": {
            "recyclability": recyclability,
            "monoBonus": mono_bonus,
            "recycledBonus": recycled_bonus,
            "plasticFreeBonus": plastic_free_bonus,
            "inkPenalty": ink_penalty,
        },
        "suggestions": suggestions,
    }


def material_swap(base: SwapBaseline, candidate: str) -> MaterialSwapResult:
    """Estimated unit price and score change if `candidate` replaced the base substrate.

    The price is scaled by the ratio of the two prices per kg only. Raises
    DomainError("unknown substrate: <code>") for the base code first, then for
    the candidate. (The API's route checks both codes itself before calling,
    with the shorter message "unknown substrate".)
    """
    a = sustainability_score(base.substrate, base.colors)
    b = sustainability_score(candidate, base.colors)
    # Both lookups succeed here: sustainability_score has already refused unknown codes.
    ra = js_double(_known_substrate(base.substrate).price_per_kg_inr)
    rb = js_double(_known_substrate(candidate).price_per_kg_inr)
    unit_price = js_double(base.unit_price_inr)
    est_unit = unit_price * js_div(rb, ra)
    return {
        "substrate": candidate,
        "estUnitPriceInr": js_math_round(est_unit * 100) / 100,
        "deltaInr": js_math_round((est_unit - unit_price) * 100) / 100,
        "deltaScore": b["score"] - a["score"],
    }
