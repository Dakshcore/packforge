import type { VesselParams } from "./grammar.ts";
import { crossSection, type Pt2 } from "./profile.ts";
const f3 = (v: number): string => v.toFixed(3);
const P = (pt: Pt2, ang: number): [number, number, number] => [pt.r * Math.cos(ang), pt.r * Math.sin(ang), pt.z];
function emit(out: string[], A: [number,number,number], B: [number,number,number], C: [number,number,number]): void {
  const ux = B[0]-A[0], uy = B[1]-A[1], uz = B[2]-A[2];
  const vx = C[0]-A[0], vy = C[1]-A[1], vz = C[2]-A[2];
  let nx = uy*vz - uz*vy, ny = uz*vx - ux*vz, nz = ux*vy - uy*vx;
  const len = Math.sqrt(nx*nx + ny*ny + nz*nz) || 1;
  nx /= len; ny /= len; nz /= len;
  out.push("facet normal " + f3(nx) + " " + f3(ny) + " " + f3(nz), "  outer loop");
  for (const v of [A, B, C]) out.push("    vertex " + f3(v[0]) + " " + f3(v[1]) + " " + f3(v[2]));
  out.push("  endloop", "endfacet");
}
// ASCII STL via surface of revolution of the closed cross-section. Binary STL is a prod optimization.
export function toStl(p: VesselParams, segments = 48): string {
  const prof: Pt2[] = crossSection(p, 20);
  const m = prof.length - 1;
  const out: string[] = ["solid packforge_vessel"];
  for (let j = 0; j < segments; j++) {
    const a0 = (j / segments) * 2 * Math.PI;
    const a1 = ((j + 1) / segments) * 2 * Math.PI;
    for (let i = 0; i < m; i++) {
      const q0 = prof[i]!, q1 = prof[i + 1]!;
      const A = P(q0, a0), B = P(q1, a0), C = P(q1, a1), D = P(q0, a1);
      emit(out, B, A, C);
      if (!(q0.r === 0 && q1.r === 0)) emit(out, A, D, C);
    }
  }
  out.push("endsolid packforge_vessel");
  return out.join("\n") + "\n";
}
