"""Dieline geometry basics and the validation rules (packages/dielines/src/core.ts).

Millimetres, y pointing up, the sheet origin at the bottom left, and every
coordinate rounded to 0.01 mm.

All numbers here are Python floats. Python floats are the same 64-bit doubles
JavaScript uses, so + - * / give identical results, bit for bit, as long as
the order of the operations is the same. That is why the code below keeps the
TS operation order exactly, even where reordering would look tidier: for
example `g + W + L + W + L` is ((((g + W) + L) + W) + L), and changing it can
change the last digit. Three things do differ between the languages, and the
helpers from app.domain.shared.js cover them:
- math.floor returns an int and raises on Infinity or NaN: js_math_floor.
- min() and max() mishandle NaN: js_math_min / js_math_max.
- Python ints are exact at any size: params go through js_double first.

Infinity and NaN do happen. A huge param (L = 1e306) makes the sheet width
overflow to Infinity, and Infinity - Infinity is NaN. The TS code carries them
along without failing, and so does this port: validate_graph then reports the
broken geometry as issues, as the TS code does.
"""

import math
from collections.abc import Callable
from typing import Literal

from app.domain.shared import DomainError
from app.domain.shared.js import js_double, js_math_floor, js_math_max, js_math_min
from app.engine.types import Bounds, Crease, Panel, PanelGraph, PanelRole, ValidationIssue, Vec2


def round2(v: float) -> float:
    """Round to 0.01 mm: Math.floor(v * 100 + 0.5) / 100.

    Not Python's round(), which rounds halves to even and works on the decimal
    value. This takes the float v * 100, adds 0.5 and floors, so halves go up
    and the float's binary error decides near-ties, exactly as in TS.
    """
    return js_math_floor(v * 100 + 0.5) / 100


def pt(x: float, y: float) -> Vec2:
    """A point with both coordinates rounded to 0.01 mm."""
    return {"x": round2(x), "y": round2(y)}


def rect(x0: float, y0: float, x1: float, y1: float) -> list[Vec2]:
    """The four corners, counter-clockwise from (x0, y0) when x0 < x1 and y0 < y1."""
    return [pt(x0, y0), pt(x1, y0), pt(x1, y1), pt(x0, y1)]


def bd(panel_id: str, name: str, role: PanelRole, poly: list[Vec2]) -> Panel:
    """A panel (bd() in templates.ts)."""
    return {"id": panel_id, "name": name, "role": role, "polygon": poly}


def cr(
    crease_id: str, ax: float, ay: float, bx: float, by: float, fold: int, parent: str, child: str
) -> Crease:
    """A crease (cr() in templates.ts): the hinge a -> b, folding `child` against `parent`."""
    return {
        "id": crease_id,
        "a": pt(ax, ay),
        "b": pt(bx, by),
        "foldAngleDeg": fold,
        "parentId": parent,
        "childId": child,
    }


def bbox_of(pts: list[Vec2]) -> Bounds:
    """The bounding box of the points.

    Starts from an empty box (Infinity, -Infinity), so no points give an
    "inside-out" box. A NaN coordinate never wins a comparison, so it is
    skipped, in Python as in JavaScript.
    """
    min_x, min_y, max_x, max_y = math.inf, math.inf, -math.inf, -math.inf
    for p in pts:
        if p["x"] < min_x:
            min_x = p["x"]
        if p["y"] < min_y:
            min_y = p["y"]
        if p["x"] > max_x:
            max_x = p["x"]
        if p["y"] > max_y:
            max_y = p["y"]
    return {"minX": min_x, "minY": min_y, "maxX": max_x, "maxY": max_y}


def sheet_bounds(g: PanelGraph) -> Bounds:
    """The bounding box of the cut lines.

    Can differ from g["sheet"], which each template declares for itself.
    """
    return bbox_of([p for loop in g["cutLoops"] for p in loop])


def polygon_area(pts: list[Vec2]) -> float:
    """The signed area (shoelace formula): positive for a counter-clockwise polygon."""
    a = 0.0
    for i in range(len(pts)):
        p, q = pts[i], pts[(i + 1) % len(pts)]
        a += p["x"] * q["y"] - q["x"] * p["y"]
    return a / 2


def _issue(rule: str, severity: Literal["error", "warning"], message: str) -> ValidationIssue:
    return {"rule": rule, "severity": severity, "message": message}


def validate_graph(g: PanelGraph) -> list[ValidationIssue]:
    """The clearance and validity checks for each template family.

    Problems with the design are returned as issues; the caller decides what
    to do with them. Only a graph without a usable param raises (see P below).
    """
    issues: list[ValidationIssue] = []
    for panel in g["panels"]:
        if not (polygon_area(panel["polygon"]) > 0):
            issues.append(_issue("POLYGON_WINDING", "error", "Panel " + panel["id"] + " is not CCW"))
    sb = sheet_bounds(g)
    if not math.isfinite(sb["minX"]) or sb["maxX"] - sb["minX"] <= 0:
        issues.append(_issue("SHEET_EMPTY", "error", "Empty cut geometry"))

    code = g["templateCode"]

    # Every builder stamps its full parameter set on the graph. A missing or
    # infinite value would turn a check into NaN > x (always false) and hide
    # the issue, so stop instead. Python evaluates the operands of each check
    # left to right, as JavaScript does, so the same param is reported.
    def P(k: str) -> float:  # the TS name
        v = g["params"].get(k)
        if isinstance(v, bool) or not isinstance(v, int | float) or not math.isfinite(v):
            raise DomainError(code + " graph is missing param " + k)
        return v

    carton = code in ("STE", "RTE", "AUTO_BOTTOM")
    if carton:
        if P("tuckDepth") + P("boardThickness") > P("W"):
            issues.append(_issue("TUCK_CLEARANCE", "error", "Tuck flap does not fit inside W"))
        if P("dustFlapDepth") > P("tuckDepth") - 1:
            issues.append(_issue("DUST_CLEARANCE", "warning", "Dust flaps may bind against tuck flap"))
        if P("glueTabWidth") < 15:
            issues.append(_issue("MIN_GLUE_TAB", "error", "Glue tab below 15 mm minimum"))
        if P("H") > 3 * P("L"):
            issues.append(
                _issue("ASPECT", "warning", "Very tall carton: check grain and filling-line stability")
            )
    if code == "MAILER":
        if P("lidDepth") < P("W"):
            issues.append(_issue("LID_COVERAGE", "error", "Lid does not cover base depth"))
        if P("tuckDepth") > 0.8 * P("H"):
            issues.append(_issue("TUCK_DEPTH", "warning", "Tuck flap deeper than 0.8H may bow open"))
    if code == "RSC":
        if P("flapDepth") * 2 > js_math_max(P("L"), P("W")) + 0.01:
            issues.append(_issue("FLAP_OVERLAP", "warning", "Outer flaps overlap beyond centre"))
        if P("W") > P("L"):
            issues.append(_issue("ASPECT", "warning", "W > L: swap dimensions so outer flaps meet at centre"))
        if P("jointWidth") < 15:
            issues.append(_issue("MIN_JOINT", "error", "Manufacturer joint below 15 mm"))
    if code == "TRAY" and P("H") > js_math_min(P("L"), P("W")):
        issues.append(_issue("WALL_BOW", "warning", "Walls taller than the smallest footprint side may bow"))
    if code == "TWO_PIECE" and P("lidWallHeight") < 0.35 * P("H"):
        issues.append(
            _issue("LID_SLIP", "warning", "Lid wall below 35 percent of base wall: lid may slip off")
        )
    if code in ("SLEEVE", "LABEL") and P("overlap") < 15:
        issues.append(_issue("MIN_LAP", "error", "Glue lap below 15 mm minimum"))
    if code == "POUCH" and (P("sealBand") < 8 or P("sealBand") > 15):
        issues.append(_issue("SEAL_BAND", "warning", "Seal band outside the typical 8-15 mm range"))
    return issues


class Params:
    """The params object a builder reads, with JavaScript's rules for reading it.

    instantiate() has already checked the required params (positive finite
    numbers). The optional ones are read with `p.key ?? default`: only a
    missing key or null falls back to the default; 0 and negative numbers are
    used as given. Every number is converted with js_double, so a Python int
    is rounded the way JavaScript rounds it and the arithmetic stays in floats.

    An optional param that is not a number (a string, true, a list) raises
    TypeError. JavaScript would coerce it ("16" + 40 is the string "1640"),
    but no caller can send one: the API accepts only finite numbers as params
    (FiniteRecord), and stored designs were checked the same way.
    """

    def __init__(self, values: dict[str, object]) -> None:
        self._values = values

    def req(self, key: str) -> float:
        """`p.key` for a required param (already checked by instantiate())."""
        return _as_number(key, self._values[key])

    def opt(self, key: str, default: float) -> float:
        """`p.key ?? default`."""
        value = self._values.get(key)
        return default if value is None else _as_number(key, value)

    def given(self, key: str) -> float | None:
        """`p.key` for an optional param, None when it would be null or undefined.

        For defaults that are computed only when needed, like
        `p.tuckDepth ?? (p.W - t - 1)`.
        """
        value = self._values.get(key)
        return None if value is None else _as_number(key, value)


def _as_number(key: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, int | float):
        raise TypeError(f"dieline param {key} must be a number, got {value!r}")
    return js_double(value)


# A template builder: params in, graph out (templates.py, templates2.py).
Builder = Callable[[Params], PanelGraph]
