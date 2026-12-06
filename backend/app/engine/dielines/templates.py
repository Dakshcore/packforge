"""The original three templates: STE, MAILER, RSC (packages/dielines/src/templates.ts).

Each builder is a pure function, params -> PanelGraph, in mm with y up. Panel
polygons are counter-clockwise (validate_graph reports any that are not).

Keep the arithmetic in the TS order (see core.py): the results must match the
TS engine to the last bit, because the browser still runs the TS copy and the
graph hash is computed over the printed numbers.

v1.1 of the TS file: upward-flap polygons are emitted counter-clockwise
(erratum E2), and the mailer lid hinge sign was corrected (erratum E1).
"""

from app.domain.shared.js import js_math_min
from app.engine.dielines.core import Params, bd, cr, pt, rect, round2
from app.engine.types import Crease, Panel, PanelGraph, Vec2


def straight_tuck_end(p: Params) -> PanelGraph:
    """Straight Tuck End carton: a four-panel tube (side, front, side, back) with a
    glue tab, tuck flaps at both ends and dust flaps on the side panels.
    Defaults: tuck = W - t - 1, dust = min(0.75 W, tuck - 1).

    Known flaw, kept on purpose (PORTING_NOTES.md): at each end this draws a
    tuck flap on both the front and the back panel, so the two tucks overlap
    when the box is folded. Fix it in the TS and Python copies together, then
    regenerate the fixtures.
    """
    t = p.opt("boardThickness", 0.5)
    g = p.opt("glueTabWidth", 16.0)
    W = p.req("W")
    given = p.given("tuckDepth")
    tuck = round2(given if given is not None else W - t - 1)
    given = p.given("dustFlapDepth")
    dust = round2(given if given is not None else js_math_min(W * 0.75, tuck - 1))
    L, H = p.req("L"), p.req("H")
    ch, taper, d = 6.0, 2.0, 3.0
    x1 = g
    x2 = g + W
    x3 = g + W + L
    x4 = g + W + L + W
    x5 = g + W + L + W + L
    panels: list[Panel] = [
        bd("glue-tab", "Glue tab", "glue-tab", [pt(x1, 0), pt(x1, H), pt(0, H - ch), pt(0, ch)]),
        bd("side-left", "Side panel (left)", "body", rect(x1, 0, x2, H)),
        bd("front", "Front panel", "body", rect(x2, 0, x3, H)),
        bd("side-right", "Side panel (right)", "body", rect(x3, 0, x4, H)),
        bd("back", "Back panel", "body", rect(x4, 0, x5, H)),
        bd("tuck-top-front", "Top tuck (front)", "tuck-flap",
           [pt(x2, H), pt(x3, H), pt(x3 - taper, H + tuck), pt(x2 + taper, H + tuck)]),
        bd("tuck-top-back", "Top tuck (back)", "tuck-flap",
           [pt(x4, H), pt(x5, H), pt(x5 - taper, H + tuck), pt(x4 + taper, H + tuck)]),
        bd("dust-top-left", "Dust flap (top left)", "dust-flap",
           [pt(x1, H), pt(x2, H), pt(x2 - d, H + dust), pt(x1 + d, H + dust)]),
        bd("dust-top-right", "Dust flap (top right)", "dust-flap",
           [pt(x3, H), pt(x4, H), pt(x4 - d, H + dust), pt(x3 + d, H + dust)]),
        bd("tuck-bottom-front", "Bottom tuck (front)", "tuck-flap",
           [pt(x2, 0), pt(x2 + taper, -tuck), pt(x3 - taper, -tuck), pt(x3, 0)]),
        bd("tuck-bottom-back", "Bottom tuck (back)", "tuck-flap",
           [pt(x4, 0), pt(x4 + taper, -tuck), pt(x5 - taper, -tuck), pt(x5, 0)]),
        bd("dust-bottom-left", "Dust flap (bottom left)", "dust-flap",
           [pt(x1, 0), pt(x1 + d, -dust), pt(x2 - d, -dust), pt(x2, 0)]),
        bd("dust-bottom-right", "Dust flap (bottom right)", "dust-flap",
           [pt(x3, 0), pt(x3 + d, -dust), pt(x4 - d, -dust), pt(x4, 0)]),
    ]  # fmt: skip
    creases: list[Crease] = [
        cr("hinge-glue", x1, 0, x1, H, -90, "side-left", "glue-tab"),
        cr("v-front", x2, 0, x2, H, 90, "side-left", "front"),
        cr("v-right", x3, 0, x3, H, 90, "front", "side-right"),
        cr("v-back", x4, 0, x4, H, 90, "side-right", "back"),
        cr("h-tuck-top-front", x2, H, x3, H, -90, "front", "tuck-top-front"),
        cr("h-tuck-top-back", x4, H, x5, H, -90, "back", "tuck-top-back"),
        cr("h-dust-top-left", x1, H, x2, H, -90, "side-left", "dust-top-left"),
        cr("h-dust-top-right", x3, H, x4, H, -90, "side-right", "dust-top-right"),
        cr("h-tuck-bot-front", x2, 0, x3, 0, 90, "front", "tuck-bottom-front"),
        cr("h-tuck-bot-back", x4, 0, x5, 0, 90, "back", "tuck-bottom-back"),
        cr("h-dust-bot-left", x1, 0, x2, 0, 90, "side-left", "dust-bottom-left"),
        cr("h-dust-bot-right", x3, 0, x4, 0, 90, "side-right", "dust-bottom-right"),
    ]
    # The outline: along the bottom edge left to right (each flap's outer edge
    # inset by `ins` at both ends), up the right side, back along the top.
    spans = [(x1, x2, dust, d), (x2, x3, tuck, taper), (x3, x4, dust, d), (x4, x5, tuck, taper)]
    loop: list[Vec2] = [pt(0, ch), pt(x1, 0)]
    for xa, xb, dd, ins in spans:
        loop += [pt(xa + ins, -dd), pt(xb - ins, -dd), pt(xb, 0)]
    loop.append(pt(x5, H))
    for xa, xb, dd, ins in reversed(spans):
        loop += [pt(xb - ins, H + dd), pt(xa + ins, H + dd), pt(xa, H)]
    loop.append(pt(0, H - ch))
    return {
        "templateCode": "STE",
        "templateVersion": "ste-1",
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


def mailer_box(p: Params) -> PanelGraph:
    """Roll-end tuck-top mailer. Lid = W + clearance; tuck = tuckFraction * H."""
    L, W, H = p.req("L"), p.req("W"), p.req("H")
    lid = round2(W + p.opt("lidClearance", 2.0))
    tuck = round2(H * p.opt("tuckFraction", 0.6))
    T = round2(W + H + lid + tuck)
    panels: list[Panel] = [
        bd("front-wall", "Front wall", "body", rect(0, -H, L, 0)),
        bd("base", "Base", "base", rect(0, 0, L, W)),
        bd("rear-wall", "Rear wall", "body", rect(0, W, L, W + H)),
        bd("lid", "Lid", "lid", rect(0, W + H, L, W + H + lid)),
        bd("tuck-flap", "Tuck flap", "tuck-flap", rect(0, W + H + lid, L, T)),
        bd("wing-left", "Side wing (left)", "wing", rect(-H, 0, 0, W)),
        bd("wing-right", "Side wing (right)", "wing", rect(L, 0, L + H, W)),
    ]
    creases: list[Crease] = [
        cr("h-base-front", 0, 0, L, 0, -90, "base", "front-wall"),
        cr("h-base-rear", 0, W, L, W, 90, "base", "rear-wall"),
        cr("h-rear-lid", 0, W + H, L, W + H, 90, "rear-wall", "lid"),
        cr("h-lid-tuck", 0, W + H + lid, L, W + H + lid, 90, "lid", "tuck-flap"),
        cr("v-wing-left", 0, 0, 0, W, 90, "base", "wing-left"),
        cr("v-wing-right", L, 0, L, W, -90, "base", "wing-right"),
    ]
    loop: list[Vec2] = [
        pt(-H, 0), pt(0, 0), pt(0, -H), pt(L, -H), pt(L, 0), pt(L + H, 0), pt(L + H, W),
        pt(L, W), pt(L, W + H), pt(L, T), pt(0, T), pt(0, W + H), pt(0, W), pt(-H, W),
    ]  # fmt: skip
    return {
        "templateCode": "MAILER",
        "templateVersion": "mailer-1",
        "params": {"L": L, "W": W, "H": H, "lidDepth": lid, "tuckDepth": tuck},
        "units": "mm",
        "sheet": {"minX": -H, "minY": -H, "maxX": L + H, "maxY": T},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": [],
        "grainHint": "horizontal",
    }


def rsc_shipper(p: Params) -> PanelGraph:
    """Regular Slotted Container. All flaps = W/2, so the outer flaps meet at the centre."""
    L, W, H = p.req("L"), p.req("W"), p.req("H")
    J = p.opt("jointWidth", 35.0)
    given = p.given("flapDepth")
    F = round2(given if given is not None else W / 2)
    ch = 6.0
    xs = [J, J + W, J + W + L, J + W + L + W, J + W + L + W + L]
    ids = ["p1", "p2", "p3", "p4"]
    panels: list[Panel] = [
        bd(
            "joint-tab",
            "Manufacturer joint",
            "joint-tab",
            [pt(xs[0], 0), pt(xs[0], H), pt(0, H - ch), pt(0, ch)],
        ),
    ]
    for i in range(4):
        xa, xb = xs[i], xs[i + 1]
        panels.append(bd(ids[i], f"Body panel {i + 1}", "body", rect(xa, 0, xb, H)))
        panels.append(bd("flap-top-" + ids[i], f"Top flap {i + 1}", "top-flap", rect(xa, H, xb, H + F)))
        panels.append(bd("flap-bot-" + ids[i], f"Bottom flap {i + 1}", "bottom-flap", rect(xa, -F, xb, 0)))
    creases: list[Crease] = [
        cr("hinge-joint", xs[0], 0, xs[0], H, -90, "p1", "joint-tab"),
        cr("v1", xs[1], 0, xs[1], H, 90, "p1", "p2"),
        cr("v2", xs[2], 0, xs[2], H, 90, "p2", "p3"),
        cr("v3", xs[3], 0, xs[3], H, 90, "p3", "p4"),
    ]
    for i in range(4):
        xa, xb = xs[i], xs[i + 1]
        creases.append(cr("h-top-" + ids[i], xa, H, xb, H, -90, ids[i], "flap-top-" + ids[i]))
        creases.append(cr("h-bot-" + ids[i], xa, 0, xb, 0, 90, ids[i], "flap-bot-" + ids[i]))
    spans = [(xs[0], xs[1]), (xs[1], xs[2]), (xs[2], xs[3]), (xs[3], xs[4])]
    loop: list[Vec2] = [pt(0, ch), pt(xs[0], 0)]
    for xa, xb in spans:
        loop += [pt(xa, -F), pt(xb, -F), pt(xb, 0)]
    loop.append(pt(xs[4], H))
    for xa, xb in reversed(spans):
        loop += [pt(xb, H + F), pt(xa, H + F), pt(xa, H)]
    loop.append(pt(0, H - ch))
    return {
        "templateCode": "RSC",
        "templateVersion": "rsc-1",
        "params": {"L": L, "W": W, "H": H, "jointWidth": J, "flapDepth": F},
        "units": "mm",
        "sheet": {"minX": 0.0, "minY": -F, "maxX": xs[4], "maxY": H + F},
        "panels": panels,
        "creases": creases,
        "cutLoops": [loop],
        "gluePanels": ["joint-tab"],
        "grainHint": "vertical",
    }
