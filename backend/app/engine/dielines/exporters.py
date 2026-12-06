"""Dieline exporters: layered SVG, DXF R12, the 1:1 vector proof PDF
(packages/dielines/src/exporters.ts) and CF2 (cf2.ts).

The output must be the TS output byte for byte: stored exports, die-makers'
files and the tests all compare text. Three details make that work:
- Numbers are printed with JavaScript's rules. f2() is
  (Math.round(v * 100) / 100).toString(): Math.round rounds halves up (not to
  even like Python's round), and String(number) prints 90 for 90.0, 1e+21 for
  1e21, NaN and Infinity as words. js_math_round and js_number_to_string do
  both. CF2's sheet size uses toFixed(2), which rounds differently again
  (js_to_fixed).
- The PDF is built as a JavaScript string, whose length counts UTF-16 units
  (an emoji counts 2): the /Length entry, the xref offsets and startxref all
  use that count (js_length).
- The PDF bytes are the low byte of each UTF-16 unit ("é" becomes 0xE9, "中"
  becomes 0x2D). That mangles text outside Latin-1, as in TS; only the title
  can contain such text.

PDF/X-4 through Ghostscript and an ICC profile is phase 3 (Law #5: never fake
print standards).
"""

import re

from app.domain.shared.js import (
    js_length,
    js_math_ceil,
    js_math_round,
    js_number_to_string,
    js_to_fixed,
    utf16_units,
)
from app.engine.dielines.core import sheet_bounds
from app.engine.types import PanelGraph, Vec2


def f2(v: float) -> str:
    """A coordinate with at most two decimals, printed as JavaScript prints it."""
    return js_number_to_string(js_math_round(v * 100) / 100)


def to_svg(g: PanelGraph) -> str:
    """The dieline as layered SVG: CUT (magenta), CREASE (blue, dashed) and an empty ARTWORK group.

    The viewBox is the cut outline plus a 5 mm margin. SVG's y axis points
    down, so every y is flipped (h - y).
    """
    b, m = sheet_bounds(g), 5
    w, h = b["maxX"] - b["minX"] + 2 * m, b["maxY"] - b["minY"] + 2 * m
    ox, oy = -b["minX"] + m, -b["minY"] + m

    def path(pts: list[Vec2]) -> str:
        return "M " + " L ".join(f2(p["x"] + ox) + " " + f2(h - (p["y"] + oy)) for p in pts) + " Z"

    def line(a: Vec2, b2: Vec2) -> str:
        return (
            "M " + f2(a["x"] + ox) + " " + f2(h - (a["y"] + oy))
            + " L " + f2(b2["x"] + ox) + " " + f2(h - (b2["y"] + oy))
        )  # fmt: skip

    crease_ds = [line(c["a"], c["b"]) for c in g["creases"]]
    return "\n".join(
        [
            '<?xml version="1.0" encoding="UTF-8"?>',
            '<svg xmlns="http://www.w3.org/2000/svg" width="' + f2(w) + 'mm" height="' + f2(h)
            + 'mm" viewBox="0 0 ' + f2(w) + " " + f2(h) + '">',
            "<title>PackForge dieline " + g["templateCode"] + " v" + g["templateVersion"] + "</title>",
            '<g id="CUT" data-spot-color="CUT" data-overprint="true" fill="none" stroke="#FF00AA"'
            ' stroke-width="0.25">',
            '<path d="' + " ".join(path(loop) for loop in g["cutLoops"]) + '"/>',
            "</g>",
            '<g id="CREASE" data-spot-color="CREASE" data-overprint="true" fill="none" stroke="#0066FF"'
            ' stroke-width="0.25" stroke-dasharray="3 2">',
            "".join('<path d="' + d + '"/>' for d in crease_ds),
            "</g>",
            '<g id="ARTWORK" data-placeholder="true"/>',
            "</svg>",
        ]
    )  # fmt: skip


def to_dxf(g: PanelGraph) -> str:
    """DXF R12 (AC1009) in mm: one LINE per cut segment and per crease.

    Layers: CUT (colour 1, red), CREASE (5, blue), PERF (3, green), VAL (4,
    cyan). PERF and VAL are declared but nothing is drawn on them yet.
    """
    o: list[str] = []
    o += ["0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009"]
    o += ["9", "$INSUNITS", "70", "4", "0", "ENDSEC"]
    o += ["0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", "4"]
    for name, colour in (("CUT", 1), ("CREASE", 5), ("PERF", 3), ("VAL", 4)):
        o += ["0", "LAYER", "2", name, "70", "0", "62", str(colour), "6", "CONTINUOUS"]
    o += ["0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES"]

    def seg(a: Vec2, b: Vec2, layer: str) -> None:
        o.extend(
            ["0", "LINE", "8", layer, "10", f2(a["x"]), "20", f2(a["y"]), "11", f2(b["x"]), "21", f2(b["y"])]
        )

    for loop in g["cutLoops"]:
        for i in range(len(loop)):
            seg(loop[i], loop[(i + 1) % len(loop)], "CUT")
    for c in g["creases"]:
        seg(c["a"], c["b"], "CREASE")
    o += ["0", "ENDSEC", "0", "EOF"]
    return "\n".join(o) + "\n"


def to_proof_pdf(g: PanelGraph, title: str) -> bytes:
    """A minimal but real PDF 1.4 proof at 1:1 print scale: the cut lines in
    magenta, creases in dashed blue, a title line and a print note.

    Coordinates are PDF points (72 per inch): mm x 72 / 25.4, with a 30 pt
    margin. Parentheses and backslashes are removed from the title, since they
    would end or escape the PDF string it is written into.
    """
    k, m = 72 / 25.4, 30
    b = sheet_bounds(g)
    pw = js_math_ceil((b["maxX"] - b["minX"]) * k + 2 * m)
    ph = js_math_ceil((b["maxY"] - b["minY"]) * k + 2 * m + 20)

    def X(v: float) -> str:  # X and Y: the TS names
        return f2((v - b["minX"]) * k + m)

    def Y(v: float) -> str:
        return f2((v - b["minY"]) * k + m + 10)

    c: list[str] = ["0.5 w", "1 0 0.66 RG"]
    for loop in g["cutLoops"]:
        d = ""
        for i, p in enumerate(loop):
            d += ("" if i == 0 else " ") + X(p["x"]) + " " + Y(p["y"]) + (" m" if i == 0 else " l")
        c.append(d + " h S")
    c.append("0 0 1 RG [3 3] 0 d")
    for crease in g["creases"]:
        a, b2 = crease["a"], crease["b"]
        c.append(X(a["x"]) + " " + Y(a["y"]) + " m " + X(b2["x"]) + " " + Y(b2["y"]) + " l S")
    c.append(
        "[] 0 d 0 0 0 rg BT /F1 12 Tf " + str(m) + " " + js_number_to_string(ph - 18)
        + " Td (PackForge 1:1 dieline proof - " + re.sub(r"[()\\]", "", title) + ") Tj ET"
    )  # fmt: skip
    c.append(
        "BT /F1 8 Tf " + str(m) + " 12 Td (Print at 100% scale. Magenta = CUT, blue dashed = CREASE.) Tj ET"
    )
    content = "\n".join(c)
    objs = [
        "<< /Type /Catalog /Pages 2 0 R >>",
        "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 " + js_number_to_string(pw) + " "
        + js_number_to_string(ph) + "] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
        "<< /Length " + str(js_length(content)) + " >>\nstream\n" + content + "\nendstream",
        "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ]  # fmt: skip
    # Offsets are counted in UTF-16 units of the text so far, like pdf.length.
    pdf = "%PDF-1.4\n"
    size = js_length(pdf)
    offsets: list[int] = []
    for i, body in enumerate(objs):
        offsets.append(size)
        part = str(i + 1) + " 0 obj\n" + body + "\nendobj\n"
        pdf += part
        size += js_length(part)
    xref_pos = size
    pdf += "xref\n0 " + str(len(objs) + 1) + "\n0000000000 65535 f \n"
    for off in offsets:
        pdf += str(off).rjust(10, "0") + " 00000 n \n"
    pdf += (
        "trailer\n<< /Size "
        + str(len(objs) + 1)
        + " /Root 1 0 R >>\nstartxref\n"
        + str(xref_pos)
        + "\n%%EOF\n"
    )
    return bytes(unit & 0xFF for unit in utf16_units(pdf))


# Layer codes in CF2: CV = cut, CR = crease, PF = perf, VL = val.
CF2_LAYER_CODES = {"CUT": "CV", "CREASE": "CR", "PERF": "PF", "VAL": "VL"}


def to_cf2(g: PanelGraph, order_name: str | None = None) -> str:
    """CF2 (CFF2-style die interchange) for die-makers: the common comma-record
    dialect, RE/DD/UN/SC/IR/OI/SI headers and then one LI record per line.

    DXF remains the main die exchange format; some CAM programs expect PM
    rather than PF for perforations. Without an order name the order is
    "PackForge-<templateCode>". Note that the SI record uses the sheet the
    template declares (g["sheet"]), not the cut outline's bounds, and
    toFixed(2) rather than f2().
    """
    o = ["RE,1", "DD,w,0", "UN,3,4,1,MM", "SC,0,0,1000,1000", "IR,0,0"]
    o.append("OI," + (order_name if order_name is not None else "PackForge-" + g["templateCode"]) + ",1,0")
    sheet = g["sheet"]
    w = js_to_fixed(sheet["maxX"] - sheet["minX"], 2)
    h = js_to_fixed(sheet["maxY"] - sheet["minY"], 2)
    o.append("SI,0,0," + w + "," + h)

    def seg(a: Vec2, b: Vec2, code: str) -> None:
        o.append("LI," + f2(a["x"]) + "," + f2(a["y"]) + "," + f2(b["x"]) + "," + f2(b["y"]) + "," + code)

    for loop in g["cutLoops"]:
        for i in range(len(loop)):
            seg(loop[i], loop[(i + 1) % len(loop)], CF2_LAYER_CODES["CUT"])
    for c in g["creases"]:
        seg(c["a"], c["b"], CF2_LAYER_CODES["CREASE"])
    return "\n".join(o) + "\n"
