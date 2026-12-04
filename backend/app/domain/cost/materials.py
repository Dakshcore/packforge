"""Substrate database: the deterministic costing inputs (packages/cost/src/materials.ts).

Prices are indicative INR/kg defaults; factory profiles override them in Phase 4.

`GET /substrates` returns SUBSTRATES as JSON: `substrates_json()`. The dict
order and the field order below are the TS order, which the JSON keeps.

Looking a code up: use `lookup_substrate(code)`, not `SUBSTRATES.get(code)`.
The TS code writes `SUBSTRATES[code]`, and on a JavaScript object that also
finds the names every object inherits ("constructor", "toString",
"__proto__", ...). Such a lookup is truthy, so the TS API accepts those names
as substrate codes and computes with fields that are all undefined (results
come out as NaN, which JSON shows as null). lookup_substrate reproduces that
(PORTING_NOTES.md, prompt 4c).
"""

import math
from typing import Literal

from pydantic import ConfigDict

from app.domain.shared import JsNumber
from app.domain.shared.js import OBJECT_PROTOTYPE_KEYS
from app.schema import ApiModel

SubstrateFamily = Literal["paper", "board", "film", "foil-laminate"]


class Substrate(ApiModel):
    model_config = ConfigDict(frozen=True)

    name: str
    family: SubstrateFamily
    price_per_kg_inr: JsNumber
    recyclability: JsNumber  # 0..1
    recycled_content_pct: JsNumber  # typical
    plastic_free: bool
    mono_material: bool


SUBSTRATES: dict[str, Substrate] = {
    "SBS": Substrate(
        name="SBS board", family="board", price_per_kg_inr=145, recyclability=0.9,
        recycled_content_pct=10, plastic_free=True, mono_material=True,
    ),
    "KRAFT": Substrate(
        name="Kraft board", family="board", price_per_kg_inr=120, recyclability=0.95,
        recycled_content_pct=60, plastic_free=True, mono_material=True,
    ),
    "RECYCLED_BOARD": Substrate(
        name="Recycled greyboard", family="board", price_per_kg_inr=110, recyclability=0.9,
        recycled_content_pct=90, plastic_free=True, mono_material=True,
    ),
    "CORRUGATED": Substrate(
        name="Corrugated kraft", family="paper", price_per_kg_inr=95, recyclability=0.95,
        recycled_content_pct=70, plastic_free=True, mono_material=True,
    ),
    "MONO_PE": Substrate(
        name="Mono-PE film", family="film", price_per_kg_inr=165, recyclability=0.6,
        recycled_content_pct=0, plastic_free=False, mono_material=True,
    ),
    "MET_PET": Substrate(
        name="Metallized PET laminate", family="foil-laminate", price_per_kg_inr=210, recyclability=0.25,
        recycled_content_pct=0, plastic_free=False, mono_material=False,
    ),
}  # fmt: skip

# What `SUBSTRATES[code]` gives the TS code for an inherited name: a truthy
# value whose substrate fields are all undefined. In every expression the cost
# code uses, undefined behaves like NaN for numbers (arithmetic gives NaN,
# comparisons are false) and like false for the two flags (`!undefined` is
# true, `undefined ? 15 : 0` is 0). So NaN and False reproduce the TS results
# exactly. Never shown to clients; name and family are never read.
INHERITED_SUBSTRATE = Substrate.model_construct(
    name=None,
    family=None,
    price_per_kg_inr=math.nan,
    recyclability=math.nan,
    recycled_content_pct=math.nan,
    plastic_free=False,
    mono_material=False,
)


def lookup_substrate(code: str) -> Substrate | None:
    """`SUBSTRATES[code]` as the TS code sees it; None where JavaScript gives undefined.

    The TS checks `if (!SUBSTRATES[code])` become `if lookup_substrate(code) is None`.
    """
    if code in SUBSTRATES:
        return SUBSTRATES[code]
    if code in OBJECT_PROTOTYPE_KEYS:
        return INHERITED_SUBSTRATE
    return None


def substrates_json() -> dict[str, dict[str, object]]:
    """SUBSTRATES as the JSON body of GET /substrates, keys and fields in the TS order."""
    return {code: substrate.model_dump(by_alias=True) for code, substrate in SUBSTRATES.items()}
