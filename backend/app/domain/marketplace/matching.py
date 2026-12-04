"""Match engine (packages/marketplace/src/matching.ts, spec 5.11).

Capability fit + distance + rating, with a plain-language explanation. The TS
comment says the API uses PostGIS for radius queries; it does not, it scans
every verified factory with this haversine (D34).

Parity details worth knowing before changing anything here:
- Numbers in reasons and explanations print the JavaScript way
  (`js_number_to_string`): a sheet width of 720.0 from the database reads
  "sheet 720x1020", not "sheet 720.0x1020.0".
- Distances use Math.sin/cos/asin. Python's versions can differ from Node's
  in the last bit; the result is rounded to whole km, so this only shows when
  a distance lands within about 1e-11 km of a half kilometre (PORTING_NOTES.md).
- The `near` point is not range-checked by the API, so latitudes like 1e400
  (Infinity) reach this code; then the distance, the score and the reason
  text are NaN, exactly as in JavaScript.
- Results are sorted by score only: an ineligible factory can rank above an
  eligible one.
"""

import math
from typing import NotRequired, TypedDict

from app.domain.marketplace._js import (
    js_asin,
    js_cos,
    js_sin,
    js_sort,
    js_sqrt,
)
from app.domain.marketplace.types import Factory, PrintProcess
from app.domain.shared.js import (
    js_div,
    js_double,
    js_math_max,
    js_math_min,
    js_math_round,
    js_number_to_string,
    js_truthy,
)


class LatLng(TypedDict):
    lat: float
    lng: float


class NearPoint(TypedDict):
    lat: float
    lng: float
    radiusKm: float


class MatchRequest(TypedDict):
    process: PrintProcess
    substrate: str
    sheetW: float  # required sheet size (mm)
    sheetH: float
    qty: int
    finishes: list[str]
    certificationsRequired: list[str]
    dielineFamily: str
    near: NotRequired[NearPoint]


class MatchResult(TypedDict):
    factory: Factory
    score: float  # 0..1 (NaN when the distance is NaN, see the module docstring)
    eligible: bool
    reasons: list[str]
    disqualifications: list[str]


def haversine_km(a: LatLng, b: LatLng) -> float:
    """Great-circle distance between two points, rounded to whole km (Math.round: halves go up).

    Written operation by operation like the TS expression, because floating-point
    results depend on the order: ((b.lat - a.lat) * PI) / 180, and so on.
    """
    radius = 6371
    a_lat, a_lng = js_double(a["lat"]), js_double(a["lng"])
    b_lat, b_lng = js_double(b["lat"]), js_double(b["lng"])
    d_lat = (b_lat - a_lat) * math.pi / 180
    d_lng = (b_lng - a_lng) * math.pi / 180
    # TS writes `Math.sin(x) ** 2`. V8 computes that as exactly sin * sin;
    # Python's `** 2` goes through C's pow(), which is not guaranteed to.
    sin_lat = js_sin(d_lat / 2)
    sin_lng = js_sin(d_lng / 2)
    cos_product = js_cos(a_lat * math.pi / 180) * js_cos(b_lat * math.pi / 180)
    s = sin_lat * sin_lat + cos_product * (sin_lng * sin_lng)
    return js_math_round(2 * radius * js_asin(js_sqrt(s)))


def match_factories(req: MatchRequest, factories: list[Factory]) -> list[MatchResult]:
    """Score every factory against the request, best score first (ties keep the input order).

    Every factory is returned, eligible or not; `disqualifications` says why
    one is not eligible. The API passes only verified factories.
    """
    out: list[MatchResult] = []
    for f in factories:
        dis: list[str] = []
        reasons: list[str] = []
        if f["status"] != "verified":
            dis.append("not verified")
        has_proc = req["process"] in f["processes"]
        if has_proc:
            reasons.append(req["process"] + " press")
        else:
            dis.append("no " + req["process"] + " press")
        has_sub = req["substrate"] in f["substrates"]
        if has_sub:
            reasons.append(req["substrate"] + " stock")
        else:
            dis.append("no " + req["substrate"])
        sheet = f["maxSheetSizeMm"]
        fits_wide = js_double(sheet["w"]) >= js_double(req["sheetW"])
        fits_sheet = fits_wide and js_double(sheet["h"]) >= js_double(req["sheetH"])
        if fits_sheet:
            reasons.append("sheet " + js_number_to_string(sheet["w"]) + "x" + js_number_to_string(sheet["h"]))
        else:
            dis.append("sheet too small")
        meets_qty = js_double(req["qty"]) >= js_double(f["minQty"])
        if meets_qty:
            reasons.append("MOQ " + js_number_to_string(f["minQty"]))
        else:
            dis.append("below MOQ " + js_number_to_string(f["minQty"]))
        missing_cert = [c for c in req["certificationsRequired"] if c not in f["certifications"]]
        has_certs = len(missing_cert) == 0
        if not has_certs:
            dis.append("missing certs: " + ",".join(missing_cert))
        # Duplicates in the request are kept: ["foil", "foil"] gives "in-house foil+foil".
        finish_hits = [x for x in req["finishes"] if x in f["finishes"]]
        if len(finish_hits) > 0:
            reasons.append("in-house " + "+".join(finish_hits))
        has_family = req["dielineFamily"] in f["dielineFamilies"]
        if not has_family:
            dis.append("no " + req["dielineFamily"] + " experience")
        # Capability fit: six hard checks plus the share of requested finishes done in-house.
        finish_fit = 1 if len(req["finishes"]) == 0 else len(finish_hits) / len(req["finishes"])
        cap_hits = sum(1 for ok in (has_proc, has_sub, fits_sheet, meets_qty, has_certs, has_family) if ok)
        cap_hits += finish_fit
        cap_den = 7
        cap_fit = js_math_min(1, cap_hits / cap_den)
        geo_fit = 0.5
        near = req.get("near")
        # `if (req.near)`: absent or null means no distance; note an empty object {}
        # would count as present in JavaScript (js_truthy), unlike in Python.
        if near is not None and js_truthy(near):
            d = haversine_km(near, f["location"])
            geo_fit = js_math_max(0, 1 - js_div(d, js_double(near["radiusKm"])))
            reasons.append(js_number_to_string(d) + "km from your location")
        rating_fit = js_double(f["rating"]) / 5
        score = js_math_round((cap_fit * 0.6 + geo_fit * 0.25 + rating_fit * 0.15) * 1000) / 1000
        out.append(
            {
                "factory": f,
                "score": score,
                "eligible": len(dis) == 0,
                "reasons": reasons,
                "disqualifications": dis,
            }
        )
    # `out.sort((a, b) => b.score - a.score)`. A NaN score makes the comparator
    # return NaN, which both languages treat as "equal" (see js_sort).
    return js_sort(out, lambda a, b: b["score"] - a["score"])


def explain_match(m: MatchResult) -> str:
    """One line for the buyer: why the factory matched, or why it is not eligible."""
    if len(m["disqualifications"]) > 0:
        return m["factory"]["legalName"] + ": not eligible - " + ", ".join(m["disqualifications"])
    return "Matched: " + ", ".join(m["reasons"]) + " (score " + js_number_to_string(m["score"]) + ")"
