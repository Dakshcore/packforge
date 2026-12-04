import type { MeasurementSpec, GradeRule } from "./grammar.ts";
import { draftTeeBlock, type GarmentBlock } from "./blocks.ts";
// Grading: apply per-size deltas to the base measurements, re-draft the block.
// Re-drafting (vs offsetting edges) keeps every size internally consistent.
export function gradeMeasurements(base: MeasurementSpec, rule: GradeRule): MeasurementSpec {
  return {
    chestCircumferenceMm: base.chestCircumferenceMm + rule.chestDeltaMm,
    bodyLengthMm: base.bodyLengthMm + rule.lengthDeltaMm,
    sleeveLengthMm: base.sleeveLengthMm + rule.sleeveDeltaMm,
    shoulderWidthMm: base.shoulderWidthMm + rule.shoulderDeltaMm,
    neckCircumferenceMm: base.neckCircumferenceMm + rule.neckDeltaMm,
    hemCircumferenceMm: base.hemCircumferenceMm + rule.chestDeltaMm * 0.6,
  };
}
export function gradedBlocks(base: MeasurementSpec, ease: import("./grammar.ts").EaseSpec, grades: GradeRule[]): Map<string, GarmentBlock> {
  const out = new Map<string, GarmentBlock>();
  for (const g of grades) {
    out.set(g.sizeLabel, draftTeeBlock({ family: "tee", measurements: gradeMeasurements(base, g), ease }));
  }
  return out;
}
