import type { MeasurementSpec, EaseSpec, FabricSpec, GradeRule, SeamAllowanceMm, GarmentFamily } from "./grammar.ts";
import { DEFAULT_SEAM, DEFAULT_GRADES } from "./grammar.ts";
import { draftTeeBlock } from "./blocks.ts";
import { gradedBlocks } from "./grade.ts";
import { toCutPiece, type CutPiece } from "./pieces.ts";
import { nest, type NestResult } from "./nesting.ts";
import { buildTechPack, type TechPack } from "./techpack.ts";
export * from "./grammar.ts";
export * from "./blocks.ts";
export * from "./grade.ts";
export * from "./pieces.ts";
export * from "./nesting.ts";
export * from "./techpack.ts";
export interface PatternInstance {
  family: GarmentFamily;
  sizes: string[];
  pieces: CutPiece[];
  nest: NestResult;
  techPack: TechPack;
  pieceCount: number;
}
export interface PatternInput {
  styleName: string;
  family?: GarmentFamily;
  baseSize: MeasurementSpec;
  ease?: EaseSpec;
  fabric: FabricSpec;
  grades?: GradeRule[];
  seam?: SeamAllowanceMm;
  fabricWidthOverrideMm?: number;
}
// Orchestrator: block -> grade -> cut pieces -> nest -> tech pack. Deterministic end to end.
export function createPattern(input: PatternInput): PatternInstance {
  const ease = input.ease ?? { chestEaseMm: 100, hemEaseMm: 40, armholeEaseMm: 50 };
  const grades = input.grades ?? DEFAULT_GRADES;
  const seam = input.seam ?? DEFAULT_SEAM;
  const blocks = gradedBlocks(input.baseSize, ease, grades);
  const pieces: CutPiece[] = [];
  for (const [size, block] of blocks) {
    for (const bp of block.pieces) {
      for (let q = 0; q < bp.qtyPerGarment; q++) pieces.push(toCutPiece(bp, size, seam));
    }
  }
  const width = input.fabricWidthOverrideMm ?? input.fabric.usableWidthMm;
  const nestResult = nest(pieces, width);
  const techPack = buildTechPack({ styleName: input.styleName, fabric: input.fabric, nest: nestResult, base: input.baseSize, grades, seam });
  return {
    family: input.family ?? "tee",
    sizes: grades.map(g => g.sizeLabel),
    pieces, nest: nestResult, techPack,
    pieceCount: pieces.length,
  };
}
