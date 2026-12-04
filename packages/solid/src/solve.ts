import type { VesselParams } from "./grammar.ts";
import { bodyRadius, shoulderRadius, baseWallMm, totalHeightMm } from "./profile.ts";
// Inner cavity radius at absolute height z (accounts for wall + oval factor).
function innerRadius(p: VesselParams, z: number): number {
  const w = p.wallThicknessMm;
  const zS = p.bodyHeightMm;
  const zShEnd = zS + p.shoulder.heightMm;
  let r: number;
  if (z <= 0) r = bodyRadius(p, 0);
  else if (z < zS) r = bodyRadius(p, z / zS);
  else if (z < zShEnd) r = shoulderRadius(p, (z - zS) / p.shoulder.heightMm);
  else r = p.neck.outerDiameterMm / 2;
  return Math.max(r - w, 0);
}
function ovalFactor(p: VesselParams): number {
  return p.body.style === "oval" ? (p.body.ovalRatio ?? 0.6) : 1;
}
// Capacity in ml via Simpson integration of horizontal section area (1 ml = 1000 mm^3).
export function capacityMl(p: VesselParams, n = 240): number {
  const bw = baseWallMm(p);
  const zTop = totalHeightMm(p) - p.wallThicknessMm; // open rim: fluid to just below rim
  const h = (zTop - bw) / n;
  const area = (z: number): number => {
    const r = innerRadius(p, z);
    return Math.PI * r * r * ovalFactor(p);
  };
  let sum = area(bw) + area(zTop);
  for (let i = 1; i < n; i++) sum += area(bw + i * h) * (i % 2 === 0 ? 2 : 4);
  return (sum * h) / 3 / 1000;
}
// Inverse solve: scale bodyHeightMm (bisection) until capacity hits target within 1%.
export function solveHeightForVolume(p: VesselParams): VesselParams {
  const test = (hh: number): number => capacityMl({ ...p, bodyHeightMm: hh }, 160);
  let lo = 4;
  let hi = 400;
  if (test(lo) > p.targetVolumeMl) return { ...p, bodyHeightMm: lo };
  if (test(hi) < p.targetVolumeMl) return { ...p, bodyHeightMm: hi };
  for (let k = 0; k < 48; k++) {
    const mid = (lo + hi) / 2;
    if (test(mid) < p.targetVolumeMl) lo = mid; else hi = mid;
  }
  const hh = Math.round(((lo + hi) / 2) * 100) / 100;
  return { ...p, bodyHeightMm: hh };
}
