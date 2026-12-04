// Fold solver: per-panel world transforms for a fold fraction.
// Law #4: what folds in 3D is exactly what cuts in the factory - the
// solver consumes the same PanelGraph the exporters emit, nothing else.
// Sheet space: mm, y-up, z=0. World space: same axes (three.js-friendly).

import type { PanelGraph } from "./core.ts";

export type Vec3 = [number, number, number];
export type Mat4 = Float64Array; // column-major 4x4

export function mIdentity(): Mat4 {
  const m = new Float64Array(16);
  m[0] = 1; m[5] = 1; m[10] = 1; m[15] = 1;
  return m;
}
export function mMul(a: Mat4, b: Mat4): Mat4 {
  const o = new Float64Array(16);
  for (let col = 0; col < 4; col++) {
    for (let row = 0; row < 4; row++) {
      let s = 0;
      for (let k = 0; k < 4; k++) s += a[k * 4 + row]! * b[col * 4 + k]!;
      o[col * 4 + row] = s;
    }
  }
  return o;
}

export function mApply(m: Mat4, p: Vec3): Vec3 {
  const x = p[0], y = p[1], z = p[2];
  return [
    m[0]! * x + m[4]! * y + m[8]! * z + m[12]!,
    m[1]! * x + m[5]! * y + m[9]! * z + m[13]!,
    m[2]! * x + m[6]! * y + m[10]! * z + m[14]!,
  ];
}
// Rotation about arbitrary unit axis through pivot c, by radians (Rodrigues).
export function mRotAxis(axis: Vec3, theta: number, c: Vec3): Mat4 {
  const ax = axis[0], ay = axis[1], az = axis[2];
  const cos = Math.cos(theta), sin = Math.sin(theta), t = 1 - cos;
  const r00 = t * ax * ax + cos,      r01 = t * ax * ay - az * sin, r02 = t * ax * az + ay * sin;
  const r10 = t * ax * ay + az * sin, r11 = t * ay * ay + cos,      r12 = t * ay * az - ax * sin;
  const r20 = t * ax * az - ay * sin, r21 = t * ay * az + ax * sin, r22 = t * az * az + cos;
  const m = new Float64Array(16);
  m[0] = r00; m[4] = r01; m[8] = r02;
  m[1] = r10; m[5] = r11; m[9] = r12;
  m[2] = r20; m[6] = r21; m[10] = r22;
  m[12] = c[0] - (r00 * c[0] + r01 * c[1] + r02 * c[2]);
  m[13] = c[1] - (r10 * c[0] + r11 * c[1] + r12 * c[2]);
  m[14] = c[2] - (r20 * c[0] + r21 * c[1] + r22 * c[2]);
  m[15] = 1;
  return m;
}

function sub3(a: Vec3, b: Vec3): Vec3 {
  return [a[0] - b[0], a[1] - b[1], a[2] - b[2]];
}

function norm3(a: Vec3): Vec3 {
  const l = Math.hypot(a[0], a[1], a[2]) || 1;
  return [a[0] / l, a[1] / l, a[2] / l];
}
// Breadth-first fold-tree walk from root panel(s). Each crease rotates its
// child panel about the WORLD-transformed hinge line by foldAngleDeg * f.
export function solveFold(g: PanelGraph, fraction: number): Map<string, Mat4> {
  const f = Math.max(0, Math.min(1, fraction));
  const isChild = new Set(g.creases.map(c => c.childId));
  const mats = new Map<string, Mat4>();
  const queue: string[] = [];
  for (const p of g.panels) {
    if (!isChild.has(p.id)) { mats.set(p.id, mIdentity()); queue.push(p.id); }
  }
  while (queue.length > 0) {
    const pid = queue.shift() as string;
    const mp = mats.get(pid) as Mat4;
    for (const c of g.creases) {
      if (c.parentId !== pid || mats.has(c.childId)) continue;
      const wa = mApply(mp, [c.a.x, c.a.y, 0]);
      const wb = mApply(mp, [c.b.x, c.b.y, 0]);
      const axis = norm3(sub3(wb, wa));
      const theta = (c.foldAngleDeg * Math.PI / 180) * f;
      mats.set(c.childId, mMul(mRotAxis(axis, theta, wa), mp));
      queue.push(c.childId);
    }
  }
  return mats;
}
export interface FoldedPanel { panelId: string; points: Vec3[] }

export function foldedPanels(g: PanelGraph, fraction: number): FoldedPanel[] {
  const mats = solveFold(g, fraction);
  const out: FoldedPanel[] = [];
  for (const p of g.panels) {
    const m = mats.get(p.id);
    if (!m) continue;
    out.push({ panelId: p.id, points: p.polygon.map(q => mApply(m, [q.x, q.y, 0])) });
  }
  return out;
}
export interface Bounds3 { minX: number; minY: number; minZ: number; maxX: number; maxY: number; maxZ: number }

export function foldedBounds(g: PanelGraph, fraction: number): Bounds3 {
  let minX = Infinity, minY = Infinity, minZ = Infinity;
  let maxX = -Infinity, maxY = -Infinity, maxZ = -Infinity;
  for (const fp of foldedPanels(g, fraction)) {
    for (const p of fp.points) {
      if (p[0] < minX) minX = p[0]; if (p[0] > maxX) maxX = p[0];
      if (p[1] < minY) minY = p[1]; if (p[1] > maxY) maxY = p[1];
      if (p[2] < minZ) minZ = p[2]; if (p[2] > maxZ) maxZ = p[2];
    }
  }
  return { minX, minY, minZ, maxX, maxY, maxZ };
}
