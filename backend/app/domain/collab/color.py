"""Colour feedback loop (packages/collab/src/color.ts, spec 5.12).

After a sample is delivered, the user records how the print's colour compared
with the on-screen render. Per-factory calibration offsets accumulate and are
applied to FUTURE renders for that factory. Kept simple: brightness and
saturation only.

No API route uses this yet (only the CLI demo in apps/cli); it is ported so
the whole package is available.
"""

from typing import NotRequired, TypedDict

from app.domain.shared.js import js_json_number, js_math_max, js_math_min, js_math_round


class CalibrationOffset(TypedDict):
    brightness: float  # -1..1, added
    saturation: float  # -1..1, a multiplier delta


class ColorFeedback(TypedDict):
    orderId: str
    designVersionHash: str
    observedBrightnessDelta: float  # +1 = the print came out brighter than the render
    observedSaturationDelta: float
    note: NotRequired[str]
    photoAssetId: NotRequired[str]


MAX_OFFSET = 0.35


def _clamp1(v: float) -> float:
    # Math.max/Math.min, not Python's max/min: they differ for NaN (see shared/js.py).
    return js_math_max(-MAX_OFFSET, js_math_min(MAX_OFFSET, v))


def apply_feedback(current: CalibrationOffset, fb: ColorFeedback) -> CalibrationOffset:
    """The new offsets: an exponential moving average (newest observation 30%, history 70%), clamped."""

    def blend(hist: float, obs: float) -> int | float:
        return js_json_number(_clamp1(hist * 0.7 + obs * 0.3))

    return {
        "brightness": blend(current["brightness"], fb["observedBrightnessDelta"]),
        "saturation": blend(current["saturation"], fb["observedSaturationDelta"]),
    }


def corrected_render(rgb: list[float], cal: CalibrationOffset) -> list[int | float]:
    """Render-side correction: pre-compensate so the print MATCHES the on-screen render.

    Each channel is rounded (Math.round: halves up) and clamped to 0..255. The
    arithmetic is written in the TS order so the floats round the same way.
    """
    lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2]

    def adj(c: float) -> int | float:
        shifted = c + cal["brightness"] * 255 * (lum / 255) + (c - lum) * cal["saturation"]
        return js_json_number(js_math_max(0, js_math_min(255, js_math_round(shifted))))

    return [adj(rgb[0]), adj(rgb[1]), adj(rgb[2])]
