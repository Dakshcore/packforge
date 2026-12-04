// CF2 (CFF2-style die interchange) writer for die-makers. Emits the common
// comma-record dialect: RE/DD/UN/SC/IR/OI/SI headers + LI line records.
// Layer codes: CV=cut, CR=crease, PF=perf, VL=val (config override below).
// NOTE: DXF remains the primary die exchange; some CAMs expect PM for perf.
import type { PanelGraph } from "./core.ts";

export const CF2_LAYER_CODES: Record<string, string> = { CUT: "CV", CREASE: "CR", PERF: "PF", VAL: "VL" };
const f2 = (v: number): string => (Math.round(v * 100) / 100).toString();
export function toCf2(g: PanelGraph, orderName?: string): string {
  const o: string[] = [];
  o.push("RE,1");
  o.push("DD,w,0");
  o.push("UN,3,4,1,MM");
  o.push("SC,0,0,1000,1000");
  o.push("IR,0,0");
  o.push("OI," + (orderName ?? "PackForge-" + g.templateCode) + ",1,0");
  const w = (g.sheet.maxX - g.sheet.minX).toFixed(2);
  const h = (g.sheet.maxY - g.sheet.minY).toFixed(2);
  o.push("SI,0,0," + w + "," + h);
  const seg = (x1: number, y1: number, x2: number, y2: number, code: string): void => {
    o.push("LI," + f2(x1) + "," + f2(y1) + "," + f2(x2) + "," + f2(y2) + "," + code);
  };
  for (const loop of g.cutLoops) {
    for (let i = 0; i < loop.length; i++) {
      const a = loop[i]!;
      const b = loop[(i + 1) % loop.length]!;
      seg(a.x, a.y, b.x, b.y, CF2_LAYER_CODES.CUT as string);
    }
  }
  for (const c of g.creases) {
    seg(c.a.x, c.a.y, c.b.x, c.b.y, CF2_LAYER_CODES.CREASE as string);
  }
  return o.join("\n") + "\n";
}
