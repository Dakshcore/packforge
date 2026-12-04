/** Cross-package constants. Single source of truth; do not duplicate magic numbers elsewhere. */

export const SPOT_COLOR_NAMES = ['CUT', 'CREASE', 'PERF', 'VAL'] as const;
export type SpotColorName = (typeof SPOT_COLOR_NAMES)[number];

/** Screen-preview colors for spot layers (print uses separations, not RGB). */
export const SPOT_COLOR_PREVIEW: Record<SpotColorName, string> = {
  CUT: '#FF00AA',
  CREASE: '#0066FF',
  PERF: '#00AA66',
  VAL: '#FF8800',
};

export const MIN_GLUE_TAB_MM = 15;
export const DEFAULT_BLEED_MM = 3;
export const DEFAULT_SAFE_ZONE_MM = 5;
export const BARCODE_QUIET_ZONE_MM = 2.5;
export const MIN_EFFECTIVE_DPI = 300;
export const DEFAULT_TAC_LIMIT_PCT = 300;

export const QTY_TIERS = [100, 500, 1000, 5000, 25000] as const;

export const MM_PER_INCH = 25.4;
export const PT_PER_MM = 72 / MM_PER_INCH;

export const PERFORMANCE_BUDGETS_MS = {
  dielineInstantiate: 300,
  render3dFirstPaint: 2000,
  aiDirectionSet: 60000,
  pdfx4Export: 30000,
} as const;
