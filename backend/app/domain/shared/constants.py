"""Cross-package constants (packages/shared/src/constants.ts). Single source of truth."""

from typing import Literal

SPOT_COLOR_NAMES = ("CUT", "CREASE", "PERF", "VAL")
SpotColorName = Literal["CUT", "CREASE", "PERF", "VAL"]

# Screen-preview colours for spot layers (print uses separations, not RGB).
SPOT_COLOR_PREVIEW: dict[str, str] = {
    "CUT": "#FF00AA",
    "CREASE": "#0066FF",
    "PERF": "#00AA66",
    "VAL": "#FF8800",
}

MIN_GLUE_TAB_MM = 15
DEFAULT_BLEED_MM = 3
DEFAULT_SAFE_ZONE_MM = 5
BARCODE_QUIET_ZONE_MM = 2.5
MIN_EFFECTIVE_DPI = 300
DEFAULT_TAC_LIMIT_PCT = 300

QTY_TIERS = (100, 500, 1000, 5000, 25000)

MM_PER_INCH = 25.4
PT_PER_MM = 72 / MM_PER_INCH

PERFORMANCE_BUDGETS_MS = {
    "dielineInstantiate": 300,
    "render3dFirstPaint": 2000,
    "aiDirectionSet": 60000,
    "pdfx4Export": 30000,
}
