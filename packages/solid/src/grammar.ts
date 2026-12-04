// PackForge Universal - K2 Solid-Parametric kernel (Wave 1: primary containers).
// Law #1 generalized: geometry is deterministic parametrics; AI styles, never structures.
export type NeckStyle = "screw" | "snap" | "crimp" | "dropper" | "pump" | "cork";
export type ShoulderStyle = "straight" | "rounded" | "ogive" | "step";
export type BodyStyle = "cylindrical" | "tapered" | "oval" | "hourglass";
export type BaseStyle = "flat" | "concave" | "push-up" | "footed";
export type VesselMaterial = "glass-soda-lime" | "glass-borosilicate" | "pp" | "pet" | "hdpe" | "aluminium";
export interface NeckFinish { style: NeckStyle; outerDiameterMm: number; heightMm: number; threads?: number }
export interface ShoulderSpec { style: ShoulderStyle; heightMm: number; radiusMm?: number }
export interface BodySpec { style: BodyStyle; diameterMm: number; ovalRatio?: number; taperRatio?: number }
export interface BaseSpec { style: BaseStyle; concavityMm?: number; footDiameterMm?: number }
export interface VesselParams {
  templateCode: string;
  targetVolumeMl: number;
  bodyHeightMm: number;
  wallThicknessMm: number;
  baseWallMultiplier: number;
  material: VesselMaterial;
  neck: NeckFinish;
  shoulder: ShoulderSpec;
  body: BodySpec;
  base: BaseSpec;
}
export interface MoldRoute { process: "glass-blow" | "injection" | "blow-mold" | "deep-draw"; tooling: "mold" | "multi-part-mold" }
export const MATERIAL_PROCESS: Record<VesselMaterial, MoldRoute> = {
  "glass-soda-lime": { process: "glass-blow", tooling: "mold" },
  "glass-borosilicate": { process: "glass-blow", tooling: "mold" },
  "pp": { process: "injection", tooling: "multi-part-mold" },
  "pet": { process: "blow-mold", tooling: "mold" },
  "hdpe": { process: "blow-mold", tooling: "mold" },
  "aluminium": { process: "deep-draw", tooling: "multi-part-mold" },
};
