// Panel artwork placement on the flat dieline sheet. One function decides
// where a panel's artwork lands (placeViewBox, the SVG preserveAspectRatio
// rule), and both the 2D Konva editor and the sheet composer use it, so the
// editor, the 3D texture and any export agree to the same 0.01 mm.
//
// composeSheetSvg draws the whole sheet in the frame the 3D viewer's UVs use:
// x right from sheet minX, y DOWN from sheet maxY (the dieline is y-up), with
// the viewBox exactly equal to sheetBounds, no margin. Each panel is filled
// with board colour, then its artwork layers and texts, clipped to the panel
// polygon so tapered flaps never pick up a neighbour's artwork.

import type { PanelGraph, Panel } from "../../../dielines/src/core.ts";
import { sheetBounds } from "../../../dielines/src/core.ts";
import type { PanelArtwork } from "../../../shared/src/design.ts";
import { svgNum } from "./konva-bridge.ts";
import { escapeAttr, escapeText, getAttr, parseXml, writeXml, type XmlElement } from "./xml.ts";

export interface Box { x: number; y: number; width: number; height: number }
export interface Placement { x: number; y: number; scaleX: number; scaleY: number }

/** Panel bounding box in sheet mm (y-up), as used by the layout engine for text x/y. */
export function panelBox(p: Pick<Panel, "polygon">): { minX: number; minY: number; maxX: number; maxY: number; w: number; h: number } {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const q of p.polygon) {
    if (q.x < minX) minX = q.x;
    if (q.y < minY) minY = q.y;
    if (q.x > maxX) maxX = q.x;
    if (q.y > maxY) maxY = q.y;
  }
  return { minX, minY, maxX, maxY, w: maxX - minX, h: maxY - minY };
}

/**
 * Maps a viewBox into a box following SVG's preserveAspectRatio
 * (default "xMidYMid meet"): local point p lands at (x + scaleX*p.x, y + scaleY*p.y).
 */
export function placeViewBox(vb: readonly [number, number, number, number], box: Box, par = "xMidYMid meet"): Placement {
  const [vx, vy, vw, vh] = vb;
  let sx = box.width / vw, sy = box.height / vh;
  const parts = par.trim().split(/\s+/);
  const align = parts[0] ?? "xMidYMid";
  if (align !== "none") {
    const s = parts[1] === "slice" ? Math.max(sx, sy) : Math.min(sx, sy);
    sx = s; sy = s;
  }
  let x = box.x - vx * sx, y = box.y - vy * sy;
  if (align !== "none") {
    const fx = align.includes("xMid") ? 0.5 : align.includes("xMax") ? 1 : 0;
    const fy = align.includes("YMid") ? 0.5 : align.includes("YMax") ? 1 : 0;
    x += (box.width - vw * sx) * fx;
    y += (box.height - vh * sy) * fy;
  }
  return { x, y, scaleX: sx, scaleY: sy };
}

export interface ComposeOptions {
  /** Output pixel density; width/height attributes = sheet mm * pxPerMm. Default 4. */
  pxPerMm?: number;
  /** Board colour under the artwork. Default "#f4efe4". */
  boardColor?: string;
  /** Draw the document's TextElements too. Default true. */
  includeTexts?: boolean;
}

/** Root <svg> of a panel artwork reduced to what nesting needs. */
function artRoot(svg: string): { viewBox: string; par: string; inner: string } | null {
  const nodes = parseXml(svg);
  const el = nodes.find((n): n is XmlElement => n.type === "element");
  if (!el || el.name !== "svg") return null;
  let viewBox = getAttr(el, "viewBox");
  if (!viewBox) {
    const w = parseFloat(getAttr(el, "width") ?? ""), h = parseFloat(getAttr(el, "height") ?? "");
    if (!(w > 0 && h > 0)) return null;
    viewBox = "0 0 " + w + " " + h;
  }
  return { viewBox, par: getAttr(el, "preserveAspectRatio") ?? "xMidYMid meet", inner: writeXml(el.children) };
}

/** Flat-sheet SVG of every panel's artwork, in the 3D viewer's UV frame. */
export function composeSheetSvg(graph: PanelGraph, panels: PanelArtwork[], opts: ComposeOptions = {}): string {
  const b = sheetBounds(graph);
  const W = b.maxX - b.minX, H = b.maxY - b.minY;
  const k = opts.pxPerMm ?? 4;
  const board = opts.boardColor ?? "#f4efe4";
  const X = (v: number): string => svgNum(v - b.minX);
  const Y = (v: number): string => svgNum(b.maxY - v);
  const byPanel = new Map(panels.map(p => [p.panelId, p]));
  const defs: string[] = [];
  const body: string[] = [];
  graph.panels.forEach((panel, i) => {
    const d = "M " + panel.polygon.map(q => X(q.x) + " " + Y(q.y)).join(" L ") + " Z";
    const clipId = "pf-clip-" + i;
    defs.push("<clipPath id=\"" + clipId + "\"><path d=\"" + d + "\"/></clipPath>");
    const parts: string[] = ["<path d=\"" + d + "\" fill=\"" + escapeAttr(board) + "\"/>"];
    const art = byPanel.get(panel.id);
    const pb = panelBox(panel);
    const bx = X(pb.minX), by = Y(pb.maxY);
    for (const layer of art?.graphics ?? []) {
      if (layer.kind !== "svg" || !layer.svg) continue;
      const root = artRoot(layer.svg);
      if (!root) continue;
      parts.push("<svg x=\"" + bx + "\" y=\"" + by + "\" width=\"" + svgNum(pb.w) + "\" height=\"" + svgNum(pb.h) +
        "\" viewBox=\"" + escapeAttr(root.viewBox) + "\" preserveAspectRatio=\"" + escapeAttr(root.par) + "\" overflow=\"hidden\">" + root.inner + "</svg>");
    }
    if (opts.includeTexts !== false) {
      for (const t of art?.texts ?? []) {
        const anchor = t.anchor === "start" ? "" : " text-anchor=\"" + t.anchor + "\"";
        parts.push("<text x=\"" + X(pb.minX + t.x) + "\" y=\"" + Y(pb.minY + t.y) + "\" font-size=\"" + svgNum(t.fontSizeMm) +
          "\" font-family=\"" + escapeAttr(t.fontFamily) + "\" fill=\"" + escapeAttr(t.color) + "\"" + anchor + ">" + escapeText(t.text) + "</text>");
      }
    }
    body.push("<g data-panel=\"" + escapeAttr(panel.id) + "\" clip-path=\"url(#" + clipId + ")\">" + parts.join("") + "</g>");
  });
  return "<svg xmlns=\"http://www.w3.org/2000/svg\" xmlns:xlink=\"http://www.w3.org/1999/xlink\" width=\"" + svgNum(W * k) + "\" height=\"" + svgNum(H * k) +
    "\" viewBox=\"0 0 " + svgNum(W) + " " + svgNum(H) + "\"><defs>" + defs.join("") + "</defs>" + body.join("") + "</svg>";
}
