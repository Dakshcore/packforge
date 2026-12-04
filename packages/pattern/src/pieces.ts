import type { SeamAllowanceMm } from "./grammar.ts";
import type { BlockPiece, BlockPoint } from "./blocks.ts";
export interface CutPiece {
  id: string; name: string; sizeLabel: string; qtyPerGarment: number;
  outline: BlockPoint[];          // includes seam allowance
  seamLine: BlockPoint[];         // stitching line
  widthMm: number; heightMm: number; areaMm2: number;
  grain: "along-length";
}
function shoelace(pts: BlockPoint[]): number {
  let a = 0;
  for (let i = 0; i < pts.length; i++) {
    const p = pts[i]!, q = pts[(i + 1) % pts.length]!;
    a += p.x * q.y - q.x * p.y;
  }
  return Math.abs(a) / 2;
}
// Uniform outward offset of a convex-ish polygon via centroid scaling (v1 approximation,
// documented: true mitered offsets land with services/geometry shapely port).
function offsetOutward(pts: BlockPoint[], d: number): BlockPoint[] {
  let cx = 0, cy = 0;
  for (const p of pts) { cx += p.x; cy += p.y; }
  cx /= pts.length; cy /= pts.length;
  return pts.map(p => {
    const dx = p.x - cx, dy = p.y - cy;
    const len = Math.sqrt(dx * dx + dy * dy) || 1;
    return { x: p.x + (dx / len) * d, y: p.y + (dy / len) * d };
  });
}
// Per-edge seam allowance: use the largest relevant allowance for simplicity of v1,
// except hem edge handled by notches. Production mitered corners: Wave-2 completion.
export function toCutPiece(bp: BlockPiece, sizeLabel: string, sa: SeamAllowanceMm): CutPiece {
  const maxSa = Math.max(sa.sideSeam, sa.shoulderSeam, sa.armhole, sa.hem, sa.neckline, sa.sleeveCap, sa.sleeveUnderarm);
  const seamLine = bp.outline.map(p => ({ ...p }));
  const outline = offsetOutward(bp.outline, maxSa);
  const xs = outline.map(p => p.x), ys = outline.map(p => p.y);
  const w = Math.max(...xs) - Math.min(...xs);
  const h = Math.max(...ys) - Math.min(...ys);
  return {
    id: bp.id + "-" + sizeLabel, name: bp.name, sizeLabel, qtyPerGarment: bp.qtyPerGarment,
    outline, seamLine, widthMm: Math.round(w * 100) / 100, heightMm: Math.round(h * 100) / 100,
    areaMm2: Math.round(shoelace(outline) * 100) / 100, grain: "along-length",
  };
}
