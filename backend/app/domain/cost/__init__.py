"""Port of packages/cost: substrates, the cost model, sustainability score and material swap.

Mirrors packages/cost/src/index.ts, which re-exports every module, so
`from app.domain.cost import estimate_cost` works.

How the API uses it (apps/api/src/catalog.controller.ts, designs.controller.ts):
- GET /substrates returns `substrates_json()`.
- POST /cost/estimate returns {"currency": "INR", "tiers": await estimate_cost(input, engine)}
  inside `invalid()`: DomainError (unknown substrate, or the engine's unknown
  template / bad parameter) becomes 422.
- POST /cost/sustainability returns `sustainability_score(...)` inside `invalid()`.
- POST /cost/material-swap first raises DomainError("unknown substrate") when
  `lookup_substrate` finds either code missing, then returns `material_swap(...)`,
  all inside `invalid()`.
- Design routes' `checkMaterials` is `lookup_substrate(code) is None` ->
  DomainError("unknown substrate: " + code).
Results may contain NaN (inherited names such as "constructor" as codes or
finishes); write them as null, e.g. with app.domain.shared.js.js_stringify.
"""

from app.domain.cost.materials import (
    INHERITED_SUBSTRATE,
    SUBSTRATES,
    Substrate,
    SubstrateFamily,
    lookup_substrate,
    substrates_json,
)
from app.domain.cost.model import (
    DIE_COST_INR,
    FINISH_SETUP_INR,
    FINISH_UNIT_INR,
    PLATE_COST_INR,
    CostBreakdown,
    CostEngine,
    CostInput,
    CostTier,
    estimate_cost,
    printed_area_mm2,
)
from app.domain.cost.sustainability import (
    MaterialSwapResult,
    SustainabilityParts,
    SustainabilityResult,
    SwapBaseline,
    material_swap,
    sustainability_score,
)

__all__ = [
    "DIE_COST_INR",
    "FINISH_SETUP_INR",
    "FINISH_UNIT_INR",
    "INHERITED_SUBSTRATE",
    "PLATE_COST_INR",
    "SUBSTRATES",
    "CostBreakdown",
    "CostEngine",
    "CostInput",
    "CostTier",
    "MaterialSwapResult",
    "Substrate",
    "SubstrateFamily",
    "SustainabilityParts",
    "SustainabilityResult",
    "SwapBaseline",
    "estimate_cost",
    "lookup_substrate",
    "material_swap",
    "printed_area_mm2",
    "substrates_json",
    "sustainability_score",
]
