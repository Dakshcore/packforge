import type { MeasurementSpec, EaseSpec, GarmentFamily } from "./grammar.ts";
export interface BlockPoint { x: number; y: number }
export interface BlockPiece { id: string; name: string; qtyPerGarment: number; outline: BlockPoint[]; notchPoints: BlockPoint[] }
export interface BlockInput { family: GarmentFamily; measurements: MeasurementSpec; ease: EaseSpec }
export interface GarmentBlock { family: GarmentFamily; pieces: BlockPiece[]; halfChestMm: number; armholeDepthMm: number }
// Drafting math: simplified industrial knit tee block. All mm, y down from HPS.
// Front/back are FULL panels; sleeve is FULL piece (cut 2). Documented simplification v1.
export function draftTeeBlock(inp: BlockInput): GarmentBlock {
  const m = inp.measurements, e = inp.ease;
  const halfChest = m.chestCircumferenceMm / 2 + e.chestEaseMm / 2;
  const halfHem = m.hemCircumferenceMm / 2 + e.hemEaseMm / 2;
  const armholeDepth = m.chestCircumferenceMm * 0.24 + e.armholeEaseMm / 2;
  const halfShoulder = m.shoulderWidthMm / 2;
  const shoulderSlope = 30;
  const neckWidthHalf = m.neckCircumferenceMm * 0.19;
  const neckDropFront = m.neckCircumferenceMm * 0.14;
  const neckDropBack = neckDropFront * 0.35;
  const L = m.bodyLengthMm;
  const flare = halfHem - halfChest;
  const frontPts: BlockPoint[] = [
    { x: 0, y: neckDropFront },
    { x: neckWidthHalf, y: 0 },
    { x: halfShoulder, y: shoulderSlope },
    { x: halfChest, y: armholeDepth },
    { x: halfChest + flare, y: L },
    { x: 0, y: L },
  ];
  const backPts: BlockPoint[] = [
    { x: 0, y: neckDropBack },
    { x: neckWidthHalf, y: 0 },
    { x: halfShoulder, y: shoulderSlope },
    { x: halfChest, y: armholeDepth },
    { x: halfChest + flare, y: L },
    { x: 0, y: L },
  ];
  const biceps = armholeDepth * 0.78;
  const capHeight = armholeDepth * 0.7;
  const cuffW = biceps * 0.85;
  const SL = m.sleeveLengthMm;
  const sleevePts: BlockPoint[] = [
    { x: 0, y: 0 },
    { x: biceps / 2, y: capHeight },
    { x: cuffW / 2, y: SL },
    { x: -cuffW / 2, y: SL },
    { x: -biceps / 2, y: capHeight },
  ];
  const notch = (pts: BlockPoint[], i: number): BlockPoint => ({ x: pts[i]!.x, y: pts[i]!.y });
  const pieces: BlockPiece[] = [
    { id: "front", name: "Front body", qtyPerGarment: 1, outline: frontPts, notchPoints: [notch(frontPts, 3), notch(frontPts, 4)] },
    { id: "back", name: "Back body", qtyPerGarment: 1, outline: backPts, notchPoints: [notch(backPts, 3), notch(backPts, 4)] },
    { id: "sleeve", name: "Sleeve", qtyPerGarment: 2, outline: sleevePts, notchPoints: [notch(sleevePts, 1), notch(sleevePts, 4)] },
  ];
  return { family: inp.family, pieces, halfChestMm: halfChest, armholeDepthMm: armholeDepth };
}
