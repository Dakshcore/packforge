// PackForge Universal - K3 Pattern-Nesting kernel (Wave 2: garments).
// Law #1 generalized: blocks are deterministic drafting math; AI styles, never structures.
export type GarmentFamily = "tee" | "kurta" | "hoodie" | "tank" | "kids-tee";
export type FabricKind = "single-jersey" | "rib" | "fleece" | "woven-cotton" | "denim";
export type GrainDirection = "along-length" | "across-width";
export interface MeasurementSpec {
  chestCircumferenceMm: number;
  bodyLengthMm: number;
  sleeveLengthMm: number;
  shoulderWidthMm: number;
  neckCircumferenceMm: number;
  hemCircumferenceMm: number;
}
export interface EaseSpec { chestEaseMm: number; hemEaseMm: number; armholeEaseMm: number }
export interface GradeRule { sizeLabel: string; chestDeltaMm: number; lengthDeltaMm: number; sleeveDeltaMm: number; shoulderDeltaMm: number; neckDeltaMm: number }
export interface FabricSpec { kind: FabricKind; gsm: number; usableWidthMm: number; shrinkagePct: number }
export interface SeamAllowanceMm { sideSeam: number; shoulderSeam: number; armhole: number; hem: number; neckline: number; sleeveCap: number; sleeveUnderarm: number }
export const DEFAULT_SEAM: SeamAllowanceMm = {
  sideSeam: 10, shoulderSeam: 10, armhole: 8, hem: 20, neckline: 8, sleeveCap: 8, sleeveUnderarm: 8,
};
export const DEFAULT_GRADES: GradeRule[] = [
  { sizeLabel: "S", chestDeltaMm: -50, lengthDeltaMm: -15, sleeveDeltaMm: -10, shoulderDeltaMm: -12, neckDeltaMm: -5 },
  { sizeLabel: "M", chestDeltaMm: 0, lengthDeltaMm: 0, sleeveDeltaMm: 0, shoulderDeltaMm: 0, neckDeltaMm: 0 },
  { sizeLabel: "L", chestDeltaMm: 50, lengthDeltaMm: 15, sleeveDeltaMm: 10, shoulderDeltaMm: 12, neckDeltaMm: 5 },
  { sizeLabel: "XL", chestDeltaMm: 100, lengthDeltaMm: 30, sleeveDeltaMm: 20, shoulderDeltaMm: 24, neckDeltaMm: 10 },
];
