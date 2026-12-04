// Dieline exporters: layered SVG, DXF R12, stable hash, 1:1 vector proof PDF.
// PDF/X-4 via Ghostscript + ICC is Phase 3 (Law #5: never fake print standards).

import type { PanelGraph, Vec2 } from "./core.ts";
import { sheetBounds } from "./core.ts";

const f2 = (v: number): string => (Math.round(v * 100) / 100).toString();

export function toSvg(g: PanelGraph): string {
  const b = sheetBounds(g), m = 5;
  const w = b.maxX - b.minX + 2 * m, h = b.maxY - b.minY + 2 * m;
  const ox = -b.minX + m, oy = -b.minY + m;
  const path = (pts: Vec2[]): string =>
    "M " + pts.map(p => f2(p.x + ox) + " " + f2(h - (p.y + oy))).join(" L ") + " Z";
  const line = (a: Vec2, b2: Vec2): string =>
    "M " + f2(a.x + ox) + " " + f2(h - (a.y + oy)) + " L " + f2(b2.x + ox) + " " + f2(h - (b2.y + oy));
  const creaseDs: string[] = [];
  for (const c of g.creases) creaseDs.push(line(c.a, c.b));
  return [
    '<?xml version="1.0" encoding="UTF-8"?>',
    '<svg xmlns="http://www.w3.org/2000/svg" width="' + f2(w) + 'mm" height="' + f2(h) + 'mm" viewBox="0 0 ' + f2(w) + " " + f2(h) + '">',
    "<title>PackForge dieline " + g.templateCode + " v" + g.templateVersion + "</title>",
    '<g id="CUT" data-spot-color="CUT" data-overprint="true" fill="none" stroke="#FF00AA" stroke-width="0.25">',
    '<path d="' + g.cutLoops.map(path).join(" ") + '"/>',
    "</g>",
    '<g id="CREASE" data-spot-color="CREASE" data-overprint="true" fill="none" stroke="#0066FF" stroke-width="0.25" stroke-dasharray="3 2">',
    creaseDs.map(d => '<path d="' + d + '"/>').join(""),
    "</g>",
    '<g id="ARTWORK" data-placeholder="true"/>',
    "</svg>",
  ].join("\n");
}

// DXF R12 (AC1009), mm. Layers: CUT(1 red), CREASE(5 blue), PERF(3 green), VAL(4 cyan).
export function toDxf(g: PanelGraph): string {
  const o: string[] = [];
  const push = (...s: string[]): void => { for (const x of s) o.push(x); };
  push("0", "SECTION", "2", "HEADER", "9", "$ACADVER", "1", "AC1009", "9", "$INSUNITS", "70", "4", "0", "ENDSEC");
  push("0", "SECTION", "2", "TABLES", "0", "TABLE", "2", "LAYER", "70", "4");
  const layer = (n: string, c: number): void => push("0", "LAYER", "2", n, "70", "0", "62", String(c), "6", "CONTINUOUS");
  layer("CUT", 1); layer("CREASE", 5); layer("PERF", 3); layer("VAL", 4);
  push("0", "ENDTAB", "0", "ENDSEC", "0", "SECTION", "2", "ENTITIES");
  const seg = (a: Vec2, b: Vec2, layerName: string): void =>
    push("0", "LINE", "8", layerName, "10", f2(a.x), "20", f2(a.y), "11", f2(b.x), "21", f2(b.y));
  for (const loop of g.cutLoops) {
    for (let i = 0; i < loop.length; i++) seg(loop[i]!, loop[(i + 1) % loop.length]!, "CUT");
  }
  for (const c of g.creases) seg(c.a, c.b, "CREASE");
  push("0", "ENDSEC", "0", "EOF");
  return o.join("\n") + "\n";
}

// Stable 32-bit FNV-1a hash -> 8 hex chars. Used for versionHash pins.
export function fnv1a(s: string): string {
  let h = 0x811c9dc5;
  for (let i = 0; i < s.length; i++) {
    h ^= s.charCodeAt(i);
    h = (h + ((h << 1) + (h << 4) + (h << 7) + (h << 8) + (h << 24))) >>> 0;
  }
  return h.toString(16).padStart(8, "0");
}

// Minimal but real PDF 1.4 vector proof (1:1 print scale).
export function toProofPdf(g: PanelGraph, title: string): Uint8Array {
  const k = 72 / 25.4, m = 30;
  const b = sheetBounds(g);
  const pw = Math.ceil((b.maxX - b.minX) * k + 2 * m);
  const ph = Math.ceil((b.maxY - b.minY) * k + 2 * m + 20);
  const X = (v: number): string => f2((v - b.minX) * k + m);
  const Y = (v: number): string => f2((v - b.minY) * k + m + 10);
  const c: string[] = [];
  c.push("0.5 w");
  c.push("1 0 0.66 RG");
  for (const loop of g.cutLoops) {
    let d = "";
    loop.forEach((p, i) => { d += (i === 0 ? "" : " ") + X(p.x) + " " + Y(p.y) + (i === 0 ? " m" : " l"); });
    c.push(d + " h S");
  }
  c.push("0 0 1 RG [3 3] 0 d");
  for (const cr of g.creases) c.push(X(cr.a.x) + " " + Y(cr.a.y) + " m " + X(cr.b.x) + " " + Y(cr.b.y) + " l S");
  c.push("[] 0 d 0 0 0 rg BT /F1 12 Tf " + m + " " + (ph - 18) + " Td (PackForge 1:1 dieline proof - " + title.replace(/[()\\]/g, "") + ") Tj ET");
  c.push("BT /F1 8 Tf " + m + " 12 Td (Print at 100% scale. Magenta = CUT, blue dashed = CREASE.) Tj ET");
  const content = c.join("\n");
  const objs = [
    "<< /Type /Catalog /Pages 2 0 R >>",
    "<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
    "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 " + pw + " " + ph + "] /Resources << /Font << /F1 5 0 R >> >> /Contents 4 0 R >>",
    "<< /Length " + content.length + " >>\nstream\n" + content + "\nendstream",
    "<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
  ];
  let pdf = "%PDF-1.4\n";
  const offsets: number[] = [];
  objs.forEach((body, i) => {
    offsets.push(pdf.length);
    pdf += (i + 1) + " 0 obj\n" + body + "\nendobj\n";
  });
  const xrefPos = pdf.length;
  pdf += "xref\n0 " + (objs.length + 1) + "\n0000000000 65535 f \n";
  for (const off of offsets) pdf += off.toString().padStart(10, "0") + " 00000 n \n";
  pdf += "trailer\n<< /Size " + (objs.length + 1) + " /Root 1 0 R >>\nstartxref\n" + xrefPos + "\n%%EOF\n";
  const bytes = new Uint8Array(pdf.length);
  for (let i = 0; i < pdf.length; i++) bytes[i] = pdf.charCodeAt(i) & 0xff;
  return bytes;
}
