import type { VesselParams } from "./grammar.ts";
import { MATERIAL_PROCESS, type MoldRoute } from "./grammar.ts";
import { crossSection, totalHeightMm } from "./profile.ts";
import { capacityMl, solveHeightForVolume } from "./solve.ts";
import { validateVessel, draftAngleDeg, type Issue } from "./moldability.ts";
import { toStl } from "./stl.ts";
export * from "./grammar.ts";
export * from "./necks.ts";
export * from "./profile.ts";
export * from "./solve.ts";
export * from "./moldability.ts";
export * from "./stl.ts";
export interface VesselTemplates { [code: string]: () => VesselParams }
// Presets: the everyday primary containers. Params are the deterministic contract; AI varies aesthetics.
export const VESSEL_TEMPLATES: VesselTemplates = {
  "PERFUME-ATOMIZER-50": () => ({
    templateCode: "PERFUME-ATOMIZER-50", targetVolumeMl: 50, bodyHeightMm: 70, wallThicknessMm: 1.2,
    baseWallMultiplier: 2, material: "glass-soda-lime",
    neck: { style: "crimp", outerDiameterMm: 13.0, heightMm: 11.9 },
    shoulder: { style: "rounded", heightMm: 12 }, body: { style: "cylindrical", diameterMm: 32 },
    base: { style: "concave", concavityMm: 2 },
  }),
  "DROPPER-18-30ML": () => ({
    templateCode: "DROPPER-18-30ML", targetVolumeMl: 30, bodyHeightMm: 60, wallThicknessMm: 1.4,
    baseWallMultiplier: 2, material: "glass-soda-lime",
    neck: { style: "dropper", outerDiameterMm: 17.6, heightMm: 15.9 },
    shoulder: { style: "straight", heightMm: 8 }, body: { style: "cylindrical", diameterMm: 30 },
    base: { style: "flat" },
  }),
  "CREAM-JAR-50": () => ({
    templateCode: "CREAM-JAR-50", targetVolumeMl: 50, bodyHeightMm: 32, wallThicknessMm: 2.2,
    baseWallMultiplier: 1.8, material: "pp",
    neck: { style: "screw", outerDiameterMm: 37.9, heightMm: 19.0 },
    shoulder: { style: "rounded", heightMm: 4 }, body: { style: "cylindrical", diameterMm: 44 },
    base: { style: "flat" },
  }),
  "BOSTON-ROUND-100": () => ({
    templateCode: "BOSTON-ROUND-100", targetVolumeMl: 100, bodyHeightMm: 95, wallThicknessMm: 1.6,
    baseWallMultiplier: 2, material: "glass-soda-lime",
    neck: { style: "screw", outerDiameterMm: 19.9, heightMm: 14.3 },
    shoulder: { style: "ogive", heightMm: 16 }, body: { style: "cylindrical", diameterMm: 38 },
    base: { style: "push-up", concavityMm: 3 },
  }),
};
export interface VesselInstance {
  params: VesselParams;
  capacityMl: number;
  heightMm: number;
  draftDeg: number;
  mold: MoldRoute;
  issues: Issue[];
  profilePoints: number;
  toStl: (segments?: number) => string;
}
// Orchestrator: solve height to hit target volume, then validate manufacturability.
export function createVessel(input: VesselParams, opts?: { solveVolume?: boolean }): VesselInstance {
  const params = opts?.solveVolume === false ? input : solveHeightForVolume(input);
  const issues = validateVessel(params);
  return {
    params,
    capacityMl: capacityMl(params),
    heightMm: totalHeightMm(params),
    draftDeg: Math.round(draftAngleDeg(params) * 100) / 100,
    mold: MATERIAL_PROCESS[params.material],
    issues,
    profilePoints: crossSection(params).length,
    toStl: (segments?: number) => toStl(params, segments),
  };
}
