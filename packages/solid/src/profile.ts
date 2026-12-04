import type { VesselParams } from "./grammar.ts";
export interface Pt2 { r: number; z: number }
// Outer body radius at normalized height t (0=base, 1=shoulder start).
export function bodyRadius(p: VesselParams, t: number): number {
  const R = p.body.diameterMm / 2;
  switch (p.body.style) {
    case "cylindrical": return R;
    case "tapered": {
      const k = p.body.taperRatio ?? 0.8;
      return R * (k + (1 - k) * t);
    }
    case "oval": return R;
    case "hourglass": return R * (1 - 0.28 * Math.sin(Math.PI * t));
  }
}
// Shoulder interpolates body radius -> neck outer radius over shoulder.heightMm.
export function shoulderRadius(p: VesselParams, t: number): number {
  const r0 = bodyRadius(p, 1);
  const r1 = p.neck.outerDiameterMm / 2;
  const s = p.shoulder.style;
  if (s === "straight" || s === "step") return r0 + (r1 - r0) * t;
  if (s === "rounded") return r0 + (r1 - r0) * (1 - Math.cos(Math.PI * t)) / 2;
  return r0 + (r1 - r0) * t * t; // ogive
}
export function baseWallMm(p: VesselParams): number {
  return p.wallThicknessMm * p.baseWallMultiplier;
}
export function totalHeightMm(p: VesselParams): number {
  return p.bodyHeightMm + p.shoulder.heightMm + p.neck.heightMm;
}
// Closed cross-section polyline (r,z): outer wall up, over rim, inner wall down, inner base.
export function crossSection(p: VesselParams, steps = 20): Pt2[] {
  const w = p.wallThicknessMm;
  const bw = baseWallMm(p);
  const rN = p.neck.outerDiameterMm / 2;
  const zS = p.bodyHeightMm;
  const zT = totalHeightMm(p);
  const pts: Pt2[] = [{ r: 0, z: 0 }, { r: bodyRadius(p, 0), z: 0 }];
  for (let i = 1; i <= steps; i++) pts.push({ r: bodyRadius(p, i / steps), z: (i / steps) * zS });
  for (let i = 1; i <= 8; i++) pts.push({ r: shoulderRadius(p, i / 8), z: zS + (i / 8) * p.shoulder.heightMm });
  pts.push({ r: rN, z: zT });
  pts.push({ r: rN - w, z: zT });
  for (let i = 8; i >= 1; i--) pts.push({ r: Math.max(shoulderRadius(p, i / 8) - w, 0.5), z: zS + (i / 8) * p.shoulder.heightMm });
  for (let i = steps; i >= 1; i--) pts.push({ r: Math.max(bodyRadius(p, i / steps) - w, 0.5), z: (i / steps) * zS });
  pts.push({ r: 0, z: bw });
  return pts;
}
