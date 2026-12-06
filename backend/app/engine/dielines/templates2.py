"""The other seven templates: RTE, AUTO_BOTTOM, TRAY, TWO_PIECE, SLEEVE, POUCH,
LABEL (packages/dielines/src/templates2.ts).

Same rules as templates.py: pure functions params -> PanelGraph, mm, y up,
0.01 mm rounding, counter-clockwise panel polygons, arithmetic in TS order.
"""

import math

from app.domain.shared import DomainError
from app.domain.shared.js import js_math_max, js_math_min
from app.engine.dielines.core import Params, bd, cr, pt, rect, round2
from app.engine.types import Crease, Panel, PanelGraph, Vec2


def _carton_cols(g: float, L: float, W: float) -> tuple[float, float, float, float, float]:
    """The x of each vertical crease of a four-panel tube after a glue tab of width g."""
    return g, g + W, g + W + L, g + W + L + W, g + W + L + W + L


def _carton_depths(p: Params) -> tuple[float, float, float, float]:
    """(t, g, tuck, dust) as RTE and AUTO_BOTTOM compute them, the same as STE."""
    t = p.opt("boardThickness", 0.5)
    g = p.opt("glueTabWidth", 16.0)
    W = p.req("W")
    given = p.given("tuckDepth")
    tuck = round2(given if given is not None else W - t - 1)
    given = p.given("dustFlapDepth")
    dust = round2(given if given is not None else js_math_min(W * 0.75, tuck - 1))
    return t, g, tuck, dust


def reverse_tuck_end(p: Params) -> PanelGraph:
    """Reverse Tuck End: the top tuck hinges from the FRONT panel, the bottom tuck
    from the BACK panel (the opposite of STE), so one end can be sealed shut.
    Dust flaps on both side panels at each end; the front-bottom and back-top
    edges stay flat.
    """
    t, g, tuck, dust = _carton_depths(p)
    L, W, H = p.req("L"), p.req("W"), p.req("H")
    ch, taper, d = 6.0, 2.0, 3.0
    x1, x2, x3, x4, x5 = _carton_cols(g, L, W)
    panels: list[Panel] = [
        bd("glue-tab", "Glue tab", "glue-tab", [pt(x1, 0), pt(x1, H), pt(0, H - ch), pt(0, ch)]),
        bd("side-left", "Side panel (left)", "body", rect(x1, 0, x2, H)),
        bd("front", "Front panel", "body", rect(x2, 0, x3, H)),
        bd("side-right", "Side panel (right)", "body", rect(x3, 0, x4, H)),
        bd("back", "Back panel", "body", rect(x4, 0, x5, H)),
        bd("dust-top-left", "Dust flap (top left)", "dust-flap",
           [pt(x1, H), pt(x2, H), pt(x2 - d, H + dust), pt(x1 + d, H + dust)]),
        bd("tuck-top-front", "Top tuck (front)", "tuck-flap",
           [pt(x2, H), pt(x3, H), pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck)]),
        bd("dust-top-right", "Dust flap (top right)", "dust-flap",
           [pt(x3, H), pt(x4, H), pt(x4 - d, H + dust), pt(x3 + d, H + dust)]),
        bd("tuck-bottom-back", "Bottom tuck (back)", "tuck-flap",
           [pt(x4, 0), pt(x4 + taper, -tuck), pt(x5 - taper, -tuck), pt(x5, 0)]),
        bd("dust-bottom-right", "Dust flap (bottom right)", "dust-flap",
           [pt(x3, 0), pt(x3 + d, -dust), pt(x4 - d, -dust), pt(x4, 0)]),
        bd("dust-bottom-left", "Dust flap (bottom left)", "dust-flap",
           [pt(x1, 0), pt(x1 + d, -dust), pt(x2 - d, -dust), pt(x2, 0)]),
    ]  # fmt: skip
    creases: list[Crease] = [
        cr("hinge-glue", x1, 0, x1, H, -90, "side-left", "glue-tab"),
        cr("v-front", x2, 0, x2, H, 90, "side-left", "front"),
        cr("v-right", x3, 0, x3, H, 90, "front", "side-right"),
        cr("v-back", x4, 0, x4, H, 90, "side-right", "back"),
        cr("h-dust-top-left", x1, H, x2, H, -90, "side-left", "dust-top-left"),
        cr("h-tuck-top-front", x2, H, x3, H, -90, "front", "tuck-top-front"),
        cr("h-dust-top-right", x3, H, x4, H, -90, "side-right", "dust-top-right"),
        cr("h-tuck-bottom-back", x4, 0, x5, 0, 90, "back", "tuck-bottom-back"),
        cr("h-dust-bottom-right", x3, 0, x4, 0, 90, "side-right", "dust-bottom-right"),
        cr("h-dust-bottom-left", x1, 0, x2, 0, 90, "side-left", "dust-bottom-left"),
    ]
    loop: list[Vec2] = [pt(0, ch), pt(x1, 0)]
    loop += [pt(x1 + d, -dust), pt(x2 - d, -dust), pt(x2, 0)]
    loop += [pt(x3, 0)]
    loop += [pt(x3 + d, -dust), pt(x4 - d, -dust), pt(x4, 0)]
    loop += [pt(x4 + taper, -tuck), pt(x5 - taper, -tuck), pt(x5, 0)]
    loop += [pt(x5, H), pt(x4, H)]
    loop += [pt(x4 - d, H + dust), pt(x3 + d, H + dust), pt(x3, H)]
    loop += [pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck), pt(x2, H)]
    loop += [pt(x2 - d, H + dust), pt(x1 + d, H + dust), pt(x1, H)]
    loop += [pt(0, H - ch)]
    return {
        "templateCode": "RTE",
        "templateVersion": "rte-1",
        "params": {
            "L": L, "W": W, "H": H,
            "boardThickness": t, "tuckDepth": tuck, "dustFlapDepth": dust, "glueTabWidth": g,
        },
        "units": "mm",
        "sheet": {"minX": 0.0, "minY": -tuck, "maxX": x5, "maxY": H + tuck},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": ["glue-tab"],
        "grainHint": "vertical",
    }  # fmt: skip


def auto_bottom(p: Params) -> PanelGraph:
    """Auto-bottom (crash-lock) carton, v1 hinge model.

    Two half-depth major flaps meet at the centre; two tapered glue wings bond
    to them. The crash-lock diagonal creases come later as VAL marks (phase 3,
    DECISIONS D14). The top closes like RTE.
    """
    t, g, tuck, dust = _carton_depths(p)
    L, W, H = p.req("L"), p.req("W"), p.req("H")
    ch, taper, d, wi = 6.0, 2.0, 3.0, 1.5
    x1, x2, x3, x4, x5 = _carton_cols(g, L, W)
    hm = round2(W / 2)
    hw = round2(W / 2 * 0.92)
    panels: list[Panel] = [
        bd("glue-tab", "Glue tab", "glue-tab", [pt(x1, 0), pt(x1, H), pt(0, H - ch), pt(0, ch)]),
        bd("side-left", "Side panel (left)", "body", rect(x1, 0, x2, H)),
        bd("front", "Front panel", "body", rect(x2, 0, x3, H)),
        bd("side-right", "Side panel (right)", "body", rect(x3, 0, x4, H)),
        bd("back", "Back panel", "body", rect(x4, 0, x5, H)),
        bd("dust-top-left", "Dust flap (top left)", "dust-flap",
           [pt(x1, H), pt(x2, H), pt(x2 - d, H + dust), pt(x1 + d, H + dust)]),
        bd("tuck-top-front", "Top tuck (front)", "tuck-flap",
           [pt(x2, H), pt(x3, H), pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck)]),
        bd("dust-top-right", "Dust flap (top right)", "dust-flap",
           [pt(x3, H), pt(x4, H), pt(x4 - d, H + dust), pt(x3 + d, H + dust)]),
        bd("major-front", "Auto-bottom major (front)", "bottom-flap", rect(x2, -hm, x3, 0)),
        bd("major-back", "Auto-bottom major (back)", "bottom-flap", rect(x4, -hm, x5, 0)),
        bd("wing-left", "Auto-bottom wing (left)", "glue-tab",
           [pt(x1, 0), pt(x1 + wi, -hw), pt(x2 - wi, -hw), pt(x2, 0)]),
        bd("wing-right", "Auto-bottom wing (right)", "glue-tab",
           [pt(x3, 0), pt(x3 + wi, -hw), pt(x4 - wi, -hw), pt(x4, 0)]),
    ]  # fmt: skip
    creases: list[Crease] = [
        cr("hinge-glue", x1, 0, x1, H, -90, "side-left", "glue-tab"),
        cr("v-front", x2, 0, x2, H, 90, "side-left", "front"),
        cr("v-right", x3, 0, x3, H, 90, "front", "side-right"),
        cr("v-back", x4, 0, x4, H, 90, "side-right", "back"),
        cr("h-dust-top-left", x1, H, x2, H, -90, "side-left", "dust-top-left"),
        cr("h-tuck-top-front", x2, H, x3, H, -90, "front", "tuck-top-front"),
        cr("h-dust-top-right", x3, H, x4, H, -90, "side-right", "dust-top-right"),
        cr("h-major-front", x2, 0, x3, 0, 90, "front", "major-front"),
        cr("h-major-back", x4, 0, x5, 0, 90, "back", "major-back"),
        cr("h-wing-left", x1, 0, x2, 0, 90, "side-left", "wing-left"),
        cr("h-wing-right", x3, 0, x4, 0, 90, "side-right", "wing-right"),
    ]
    loop: list[Vec2] = [pt(0, ch), pt(x1, 0)]
    loop += [pt(x1 + wi, -hw), pt(x2 - wi, -hw), pt(x2, 0)]
    loop += [pt(x2, -hm), pt(x3, -hm), pt(x3, 0)]
    loop += [pt(x3 + wi, -hw), pt(x4 - wi, -hw), pt(x4, 0)]
    loop += [pt(x4, -hm), pt(x5, -hm), pt(x5, 0)]
    loop += [pt(x5, H), pt(x4, H)]
    loop += [pt(x4 - d, H + dust), pt(x3 + d, H + dust), pt(x3, H)]
    loop += [pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck), pt(x2, H)]
    loop += [pt(x2 - d, H + dust), pt(x1 + d, H + dust), pt(x1, H)]
    loop += [pt(0, H - ch)]
    return {
        "templateCode": "AUTO_BOTTOM",
        "templateVersion": "autobottom-1",
        "params": {
            "L": L, "W": W, "H": H,
            "boardThickness": t, "tuckDepth": tuck, "dustFlapDepth": dust, "glueTabWidth": g,
        },
        "units": "mm",
        "sheet": {"minX": 0.0, "minY": -hm, "maxX": x5, "maxY": H + tuck},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": ["glue-tab", "wing-left", "wing-right"],
        "grainHint": "vertical",
    }  # fmt: skip


def half_slotted_tray(p: Params) -> PanelGraph:
    """Half-slotted tray (HST): a base and four walls with mitred corners
    (shared corner edges, no corner tabs in v1)."""
    L, W, H = p.req("L"), p.req("W"), p.req("H")
    panels: list[Panel] = [
        bd("base", "Base", "base", rect(0, 0, L, W)),
        bd("wall-front", "Front wall", "body", rect(0, -H, L, 0)),
        bd("wall-back", "Back wall", "body", rect(0, W, L, W + H)),
        bd("wall-left", "Left wall", "body", rect(-H, 0, 0, W)),
        bd("wall-right", "Right wall", "body", rect(L, 0, L + H, W)),
    ]
    creases: list[Crease] = [
        cr("h-front", 0, 0, L, 0, -90, "base", "wall-front"),
        cr("h-back", 0, W, L, W, 90, "base", "wall-back"),
        cr("h-left", 0, 0, 0, W, 90, "base", "wall-left"),
        cr("h-right", L, 0, L, W, -90, "base", "wall-right"),
    ]
    loop: list[Vec2] = [
        pt(0, -H), pt(L, -H), pt(L, 0), pt(L + H, 0), pt(L + H, W), pt(L, W),
        pt(L, W + H), pt(0, W + H), pt(0, W), pt(-H, W), pt(-H, 0), pt(0, 0),
    ]  # fmt: skip
    return {
        "templateCode": "TRAY",
        "templateVersion": "tray-1",
        "params": {"L": L, "W": W, "H": H},
        "units": "mm",
        "sheet": {"minX": -H, "minY": -H, "maxX": L + H, "maxY": W + H},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": [],
        "grainHint": "vertical",
    }


def two_piece(p: Params) -> PanelGraph:
    """Two-piece rigid box (base + lid): two separate trays on one sheet.

    The lid walls wrap outside the base walls; the clearance c grows the lid
    footprint by c on every side.
    """
    L, W, H = p.req("L"), p.req("W"), p.req("H")
    c = p.opt("clearance", 1.5)
    hl = round2(H * p.opt("lidWallFraction", 0.55))
    L2, W2 = round2(L + 2 * c), round2(W + 2 * c)
    gx = round2(L + H + 20)
    panels: list[Panel] = [
        bd("base", "Base", "base", rect(0, 0, L, W)),
        bd("b-front", "Base front wall", "body", rect(0, -H, L, 0)),
        bd("b-back", "Base back wall", "body", rect(0, W, L, W + H)),
        bd("b-left", "Base left wall", "body", rect(-H, 0, 0, W)),
        bd("b-right", "Base right wall", "body", rect(L, 0, L + H, W)),
        bd("lid", "Lid top", "lid", rect(gx, 0, gx + L2, W2)),
        bd("l-front", "Lid front wall", "body", rect(gx, -hl, gx + L2, 0)),
        bd("l-back", "Lid back wall", "body", rect(gx, W2, gx + L2, W2 + hl)),
        bd("l-left", "Lid left wall", "body", rect(gx - hl, 0, gx, W2)),
        bd("l-right", "Lid right wall", "body", rect(gx + L2, 0, gx + L2 + hl, W2)),
    ]
    creases: list[Crease] = [
        cr("bh-front", 0, 0, L, 0, -90, "base", "b-front"),
        cr("bh-back", 0, W, L, W, 90, "base", "b-back"),
        cr("bh-left", 0, 0, 0, W, 90, "base", "b-left"),
        cr("bh-right", L, 0, L, W, -90, "base", "b-right"),
        cr("lh-front", gx, 0, gx + L2, 0, -90, "lid", "l-front"),
        cr("lh-back", gx, W2, gx + L2, W2, 90, "lid", "l-back"),
        cr("lh-left", gx, 0, gx, W2, 90, "lid", "l-left"),
        cr("lh-right", gx + L2, 0, gx + L2, W2, -90, "lid", "l-right"),
    ]
    lb: list[Vec2] = [
        pt(0, -H), pt(L, -H), pt(L, 0), pt(L + H, 0), pt(L + H, W), pt(L, W),
        pt(L, W + H), pt(0, W + H), pt(0, W), pt(-H, W), pt(-H, 0), pt(0, 0),
    ]  # fmt: skip
    ll: list[Vec2] = [
        pt(gx, -hl), pt(gx + L2, -hl), pt(gx + L2, 0), pt(gx + L2 + hl, 0), pt(gx + L2 + hl, W2),
        pt(gx + L2, W2), pt(gx + L2, W2 + hl), pt(gx, W2 + hl), pt(gx, W2), pt(gx - hl, W2),
        pt(gx - hl, 0), pt(gx, 0),
    ]  # fmt: skip
    return {
        "templateCode": "TWO_PIECE",
        "templateVersion": "twopiece-1",
        "params": {"L": L, "W": W, "H": H, "lidWallHeight": hl, "clearance": c},
        "units": "mm",
        "sheet": {
            "minX": -H,
            "minY": -js_math_max(H, hl),
            "maxX": gx + L2 + hl,
            "maxY": js_math_max(W + H, W2 + hl),
        },
        "panels": panels,
        "creases": creases,
        "cutLoops": [lb, ll],
        "gluePanels": [],
        "grainHint": "vertical",
    }


def sleeve(p: Params) -> PanelGraph:
    """Sleeve / band: a flat strip that wraps the box perimeter 2(L + W) plus a
    glue lap; four vertical creases fold it around the box."""
    L, W = p.req("L"), p.req("W")
    Bh = p.req("bandHeight")
    o = p.opt("overlap", 18.0)
    T = round2(o + W + L + W + L)
    panels: list[Panel] = [
        bd("lap", "Glue lap", "glue-tab", rect(0, 0, o, Bh)),
        bd("side-1", "Side panel 1", "body", rect(o, 0, o + W, Bh)),
        bd("front", "Front panel", "body", rect(o + W, 0, o + W + L, Bh)),
        bd("side-2", "Side panel 2", "body", rect(o + W + L, 0, o + W + L + W, Bh)),
        bd("back", "Back panel", "body", rect(o + W + L + W, 0, T, Bh)),
    ]
    creases: list[Crease] = [
        cr("c-lap", o, 0, o, Bh, -90, "side-1", "lap"),
        cr("c1", o + W, 0, o + W, Bh, 90, "side-1", "front"),
        cr("c2", o + W + L, 0, o + W + L, Bh, 90, "front", "side-2"),
        cr("c3", o + W + L + W, 0, o + W + L + W, Bh, 90, "side-2", "back"),
    ]
    loop: list[Vec2] = [pt(0, 2), pt(o, 0), pt(T, 0), pt(T, Bh), pt(o, Bh), pt(0, Bh - 2)]
    return {
        "templateCode": "SLEEVE",
        "templateVersion": "sleeve-1",
        "params": {"L": L, "W": W, "bandHeight": Bh, "overlap": o},
        "units": "mm",
        "sheet": {"minX": 0.0, "minY": 0.0, "maxX": T, "maxY": Bh},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": ["lap"],
        "grainHint": "horizontal",
    }


def flat_pouch(p: Params) -> PanelGraph:
    """Flat pouch (3-side seal), v1 film model: front web + seal band + back web
    in one outline, with a tear notch on each side.

    The seal edges are 180-degree creases, so the fold viewer shows the pouch
    closing flat onto itself (DECISIONS D15).
    """
    W, H = p.req("width"), p.req("height")
    s = p.opt("sealBand", 10.0)
    TH = round2(2 * H + s)
    n, nh = 1.5, 2.0
    mid = round2(H + s / 2)
    panels: list[Panel] = [
        bd("front", "Front web", "body", rect(0, 0, W, H)),
        bd("seal", "Bottom seal band", "joint-tab", rect(0, H, W, H + s)),
        bd("back", "Back web", "body", rect(0, H + s, W, TH)),
    ]
    creases: list[Crease] = [
        cr("seal-hinge", 0, H, W, H, 180, "front", "seal"),
        cr("back-hinge", 0, H + s, W, H + s, 180, "front", "back"),
    ]
    loop: list[Vec2] = [
        pt(0, 0), pt(W, 0), pt(W, mid - nh), pt(W - n, mid), pt(W, mid + nh),
        pt(W, TH), pt(0, TH), pt(0, mid + nh), pt(n, mid), pt(0, mid - nh),
    ]  # fmt: skip
    return {
        "templateCode": "POUCH",
        "templateVersion": "pouch-1",
        "params": {"width": W, "height": H, "sealBand": s},
        "units": "mm",
        "sheet": {"minX": 0.0, "minY": 0.0, "maxX": W, "maxY": TH},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": [],
        "grainHint": "vertical",
    }


def wrap_label(p: Params) -> PanelGraph:
    """Wrap label: a rectangle as wide as the circumference (pi x diameter, or
    wrapWidth when given) plus a glue lap, with one lap hinge.

    instantiate() already requires a positive wrapWidth or diameter, but a
    negative wrapWidth next to a positive diameter gets past that check (the
    given wrapWidth wins here), as does one that rounds to 0. Both end here.
    """
    given = p.given("wrapWidth")
    Cw = round2(given if given is not None else math.pi * p.opt("diameter", 0.0))
    if not (Cw > 0):
        raise DomainError("wrapLabel: provide wrapWidth or diameter")
    Bh = p.req("height")
    o = p.opt("overlap", 15.0)
    T = round2(Cw + o)
    panels: list[Panel] = [
        bd("body", "Label body", "body", rect(o, 0, T, Bh)),
        bd("lap", "Glue lap", "glue-tab", rect(0, 0, o, Bh)),
    ]
    creases: list[Crease] = [cr("lap-hinge", o, 0, o, Bh, -90, "body", "lap")]
    loop: list[Vec2] = [pt(0, 2), pt(o, 0), pt(T, 0), pt(T, Bh), pt(o, Bh), pt(0, Bh - 2)]
    return {
        "templateCode": "LABEL",
        "templateVersion": "label-1",
        "params": {"wrapWidth": Cw, "height": Bh, "overlap": o},
        "units": "mm",
        "sheet": {"minX": 0.0, "minY": 0.0, "maxX": T, "maxY": Bh},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": ["lap"],
        "grainHint": "horizontal",
    }
