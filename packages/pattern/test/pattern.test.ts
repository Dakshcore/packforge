import { test } from "node:test";
import assert from "node:assert/strict";
import { createPattern, draftTeeBlock, gradedBlocks, DEFAULT_GRADES, DEFAULT_SEAM, toCutPiece, nest } from "../src/index.ts";
import type { MeasurementSpec, FabricSpec } from "../src/index.ts";

const base: MeasurementSpec = {
  chestCircumferenceMm: 1000, bodyLengthMm: 700, sleeveLengthMm: 200,
  shoulderWidthMm: 440, neckCircumferenceMm: 400, hemCircumferenceMm: 980,
};
const fabric: FabricSpec = { kind: "single-jersey", gsm: 180, usableWidthMm: 1600, shrinkagePct: 3 };

test("block drafting: half-chest = chest/2 + ease/2", () => {
  const blk = draftTeeBlock({ family: "tee", measurements: base, ease: { chestEaseMm: 100, hemEaseMm: 40, armholeEaseMm: 50 } });
  assert.equal(blk.halfChestMm, 550);
  assert.equal(blk.armholeDepthMm, 240 + 25);
  assert.equal(blk.pieces.length, 3);
});

test("grading: L chest = M chest + 50, symmetric with S", () => {
  const blocks = gradedBlocks(base, { chestEaseMm: 100, hemEaseMm: 40, armholeEaseMm: 50 }, DEFAULT_GRADES);
  const m = blocks.get("M")!, l = blocks.get("L")!, s = blocks.get("S")!;
  assert.equal(l.halfChestMm - m.halfChestMm, 25);
  assert.equal(m.halfChestMm - s.halfChestMm, 25);
});

test("cut pieces: seam allowance grows bounding box, area positive", () => {
  const blk = draftTeeBlock({ family: "tee", measurements: base, ease: { chestEaseMm: 100, hemEaseMm: 40, armholeEaseMm: 50 } });
  const cp = toCutPiece(blk.pieces[0]!, "M", DEFAULT_SEAM);
  assert.ok(cp.areaMm2 > 0);
  assert.ok(cp.widthMm > 550, "sa inflates width");
});

test("nesting: all pieces placed, inside marker, utilization 40-95%", () => {
  const inst = createPattern({ styleName: "Core Tee", baseSize: base, fabric });
  assert.equal(inst.pieceCount, 16); // (front + back + 2 sleeves) x 4 sizes, sleeve qty 2 expanded
  for (const pl of inst.nest.placements) {
    assert.ok(pl.x >= 0 && pl.y >= 0);
    assert.ok(pl.x + pl.w <= inst.nest.fabricWidthMm + 0.01, "within width");
  }
  assert.ok(inst.nest.utilizationPct > 40 && inst.nest.utilizationPct < 95, "util " + inst.nest.utilizationPct);
});

test("tech pack: consumption sane, chart covers all sizes", () => {
  const inst = createPattern({ styleName: "Core Tee", baseSize: base, fabric });
  const tp = inst.techPack;
  assert.ok(tp.fabricConsumptionMPerGarment > 0.5 && tp.fabricConsumptionMPerGarment < 3, "m/gmt " + tp.fabricConsumptionMPerGarment);
  assert.ok(tp.fabricKgPerGarment > 0.1 && tp.fabricKgPerGarment < 1);
  for (const row of tp.measurementChart) assert.ok(Object.keys(row.values).length >= 4);
  assert.equal(tp.seams.length, 5);
});

test("negative: piece wider than fabric throws", () => {
  const blk = draftTeeBlock({ family: "tee", measurements: base, ease: { chestEaseMm: 100, hemEaseMm: 40, armholeEaseMm: 50 } });
  const cp = toCutPiece(blk.pieces[0]!, "M", DEFAULT_SEAM);
  assert.throws(() => nest([cp], 300));
});

test("determinism: identical input, identical marker", () => {
  const a = createPattern({ styleName: "Core Tee", baseSize: base, fabric });
  const b = createPattern({ styleName: "Core Tee", baseSize: base, fabric });
  assert.deepEqual(a.nest, b.nest);
  assert.equal(a.techPack.fabricConsumptionMPerGarment, b.techPack.fabricConsumptionMPerGarment);
});
