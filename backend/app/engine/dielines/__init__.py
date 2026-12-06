"""The dieline engine in Python: 10 parametric templates and their exporters.

A port of packages/dielines (index.ts, core.ts, templates.ts, templates2.ts,
exporters.ts, cf2.ts), checked against the TS engine's own output: every
graph, issue list, hash and export must be identical, byte for byte
(tests/test_dielines.py). The browser still runs the TS copy, so a change to
a template has to be made in both copies; see "Changing a template" in
PORTING_NOTES.md.

Not ported: fold.ts (the 3D fold solver). Only the browser uses it.

    inst = instantiate("STE", {"L": 90, "W": 40, "H": 150})
    inst.graph, inst.issues        # the PanelGraph and its validation issues
    to_svg(inst.graph)             # or to_dxf, to_cf2, to_proof_pdf

The graph returned here is the TS object as it is in memory: plain floats,
including Infinity, NaN and -0.0 when params overflow. PythonEngineClient
(app/engine/local.py) turns it into what the API sends, the same JSON values
the bridge returned.
"""

import math
from dataclasses import dataclass

from app.domain.shared import DomainError, canonical_hash
from app.domain.shared.js import OBJECT_PROTOTYPE_KEYS, js_double
from app.engine.dielines.core import Builder, Params, polygon_area, sheet_bounds, validate_graph
from app.engine.dielines.exporters import CF2_LAYER_CODES, to_cf2, to_dxf, to_proof_pdf, to_svg
from app.engine.dielines.templates import mailer_box, rsc_shipper, straight_tuck_end
from app.engine.dielines.templates2 import (
    auto_bottom,
    flat_pouch,
    half_slotted_tray,
    reverse_tuck_end,
    sleeve,
    two_piece,
    wrap_label,
)
from app.engine.types import PanelGraph, TemplateInfo, ValidationIssue


@dataclass(frozen=True)
class TemplateDef:
    code: str
    family: str
    name: str
    build: Builder
    required: tuple[str, ...]


@dataclass(frozen=True)
class Dieline:
    """instantiate()'s result: the graph and its validation issues."""

    graph: PanelGraph
    issues: list[ValidationIssue]


_DEFS = [
    TemplateDef("STE", "tuck-end", "Straight Tuck End", straight_tuck_end, ("L", "W", "H")),
    TemplateDef("RTE", "tuck-end", "Reverse Tuck End", reverse_tuck_end, ("L", "W", "H")),
    TemplateDef("AUTO_BOTTOM", "auto-bottom", "Auto-Bottom Box", auto_bottom, ("L", "W", "H")),
    TemplateDef("MAILER", "mailer", "Roll-End Tuck-Top Mailer", mailer_box, ("L", "W", "H")),
    TemplateDef("RSC", "shipper", "Regular Slotted Container", rsc_shipper, ("L", "W", "H")),
    TemplateDef("TRAY", "tray", "Half-Slotted Tray", half_slotted_tray, ("L", "W", "H")),
    TemplateDef("TWO_PIECE", "two-piece", "Two-Piece Rigid", two_piece, ("L", "W", "H")),
    TemplateDef("SLEEVE", "sleeve", "Sleeve / Band", sleeve, ("L", "W", "bandHeight")),
    TemplateDef("POUCH", "pouch", "Flat Pouch", flat_pouch, ("width", "height")),
    TemplateDef("LABEL", "label", "Wrap Label", wrap_label, ("height",)),
]
# In the TS order: GET /templates lists them in this order.
REGISTRY: dict[str, TemplateDef] = {d.code: d for d in _DEFS}


def list_templates() -> list[TemplateInfo]:
    """REGISTRY as GET /templates lists it."""
    return [{"code": d.code, "family": d.family, "name": d.name, "required": list(d.required)} for d in _DEFS]


def instantiate(code: str, params: dict[str, object]) -> Dieline:
    """Build the template's graph from the params and validate it.

    Raises DomainError with the TS message for an unknown template or a
    required param that is not a positive finite number. Problems with the
    resulting design (a tuck flap too deep, ...) are issues, not errors.
    """
    definition = REGISTRY.get(code)
    if definition is None:
        # `REGISTRY[code]` in TS. For a name every JavaScript object inherits
        # ("constructor", "toString", "__proto__", ...) it finds a function or
        # Object.prototype instead of undefined, gets past `if (!def)` and then
        # fails on `for (const r of def.required)`. Same message here.
        if code in OBJECT_PROTOTYPE_KEYS:
            raise DomainError("def.required is not iterable")
        raise DomainError("Unknown dieline template: " + code)
    for r in definition.required:
        if not _positive_number(params.get(r)):
            raise DomainError("Param " + r + " must be a positive number")
    p = Params(params)
    if code == "LABEL" and not (p.opt("wrapWidth", 0.0) > 0) and not (p.opt("diameter", 0.0) > 0):
        raise DomainError("LABEL requires wrapWidth or diameter")
    graph = definition.build(p)
    return Dieline(graph=graph, issues=validate_graph(graph))


def _positive_number(v: object) -> bool:
    """`typeof v === "number" && isFinite(v) && v > 0`. Booleans and strings are not numbers."""
    if isinstance(v, bool) or not isinstance(v, int | float):
        return False
    number = js_double(v)  # an int too big for a double is Infinity, as in JavaScript
    return math.isfinite(number) and number > 0


def graph_hash(g: PanelGraph) -> str:
    """fnv1a(JSON.stringify(g)): the same function as the design version hash."""
    return canonical_hash(g)


def panel_areas(g: PanelGraph) -> dict[str, float]:
    """{panel id: abs(polygon area)}, for POST /designs/:id/compliance.

    Built like `new Map(...)` in TS: if two panels shared an id, the later one
    would win (no template has that).
    """
    return {p["id"]: abs(polygon_area(p["polygon"])) for p in g["panels"]}


def printed_area_mm2(g: PanelGraph) -> float:
    """The area that gets printed: the panels whose role is body, base or lid.

    From packages/cost (model.ts printedAreaMm2), which the TS API called on
    the instantiated graph; it lives here because it only reads the graph.
    """
    a = 0.0
    for p in g["panels"]:
        if p["role"] in ("body", "base", "lid"):
            a += abs(polygon_area(p["polygon"]))
    return a


__all__ = [
    "CF2_LAYER_CODES",
    "REGISTRY",
    "Dieline",
    "TemplateDef",
    "graph_hash",
    "instantiate",
    "list_templates",
    "panel_areas",
    "polygon_area",
    "printed_area_mm2",
    "sheet_bounds",
    "to_cf2",
    "to_dxf",
    "to_proof_pdf",
    "to_svg",
    "validate_graph",
]
