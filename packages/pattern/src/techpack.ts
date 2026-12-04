import type { FabricSpec, MeasurementSpec, GradeRule, SeamAllowanceMm } from "./grammar.ts";
import type { NestResult } from "./nesting.ts";
export interface BomLine { component: string; spec: string; consumption: string }
export interface MeasurementRow { point: string; values: Record<string, number> }
export interface TechPack {
  styleName: string;
  bom: BomLine[];
  fabricConsumptionMPerGarment: number;
  fabricKgPerGarment: number;
  measurementChart: MeasurementRow[];
  seams: Array<{ operation: string; isoClass: string; allowanceMm: number }>;
  notes: string[];
}
// Marker efficiency heuristic: single-size marker on the nest; multi-size markers
// typically gain 3-8% utilization (documented, factory-configurable later).
export function buildTechPack(opts: {
  styleName: string;
  fabric: FabricSpec;
  nest: NestResult;
  base: MeasurementSpec;
  grades: GradeRule[];
  seam: SeamAllowanceMm;
}): TechPack {
  const { fabric, nest, base, grades, seam } = opts;
  const markerAreaM2 = (nest.markerLengthMm * nest.fabricWidthMm) / 1e6;
  const garmentsPerMarker = nest.totalPieces / 4; // front+back+2 sleeves
  const mPerGarment = markerAreaM2 / garmentsPerMarker * (1 + fabric.shrinkagePct / 100);
  const kgPerGarment = mPerGarment * fabric.usableWidthMm / 1000 * fabric.gsm / 1000;
  const chart: MeasurementRow[] = [
    { point: "1/2 chest (flat)", values: vals(base.chestCircumferenceMm / 2, grades, g => (base.chestCircumferenceMm + g.chestDeltaMm) / 2) },
    { point: "body length (HPS)", values: vals(base.bodyLengthMm, grades, g => base.bodyLengthMm + g.lengthDeltaMm) },
    { point: "sleeve length", values: vals(base.sleeveLengthMm, grades, g => base.sleeveLengthMm + g.sleeveDeltaMm) },
    { point: "shoulder width", values: vals(base.shoulderWidthMm, grades, g => base.shoulderWidthMm + g.shoulderDeltaMm) },
    { point: "neck width", values: vals(base.neckCircumferenceMm * 0.38, grades, g => (base.neckCircumferenceMm + g.neckDeltaMm) * 0.38) },
  ];
  const r2 = (v: number): number => Math.round(v * 100) / 100;
  return {
    styleName: opts.styleName,
    bom: [
      { component: "Main fabric", spec: fabric.kind + " " + fabric.gsm + "gsm", consumption: r2(mPerGarment) + " m/garment (" + r2(kgPerGarment) + " kg)" },
      { component: "Neck rib", spec: "rib 2x2, cut width 55mm", consumption: "neck circ + 5%" },
      { component: "Thread", spec: "poly core spun 40/2", consumption: "approx 90 m" },
      { component: "Care label", spec: "satin, loop-fixed", consumption: "1 pc" },
    ],
    fabricConsumptionMPerGarment: r2(mPerGarment),
    fabricKgPerGarment: r2(kgPerGarment),
    measurementChart: chart,
    seams: [
      { operation: "side seam", isoClass: "ISO 4915 class 515 (4-thread overlock)", allowanceMm: seam.sideSeam },
      { operation: "shoulder", isoClass: "ISO 4915 class 515 + tape", allowanceMm: seam.shoulderSeam },
      { operation: "armhole", isoClass: "ISO 4915 class 515", allowanceMm: seam.armhole },
      { operation: "hem", isoClass: "ISO 4915 class 406 (coverstitch)", allowanceMm: seam.hem },
      { operation: "neckline", isoClass: "rib attachment, class 406 topstitch", allowanceMm: seam.neckline },
    ],
    notes: [
      "Marker: single-size, utilization " + nest.utilizationPct + "% at " + (nest.fabricWidthMm / 10) + "cm width.",
      "Shrinkage " + fabric.shrinkagePct + "% pre-applied to consumption; patterns cut to net + allowance.",
      "Grain: all pieces along-length; verify stripe matching if yarn-dyed.",
    ],
  };
}
function vals(base: number, grades: GradeRule[], f: (g: GradeRule) => number): Record<string, number> {
  const out: Record<string, number> = {};
  if (grades.length === 0) { out.M = Math.round(base * 10) / 10; return out; }
  for (const g of grades) out[g.sizeLabel] = Math.round(f(g) * 10) / 10;
  return out;
}
