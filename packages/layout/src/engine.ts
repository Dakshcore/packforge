// Deterministic layout engine (spec 5.5). Places MANDATORY copy as real
// vector text inside panel safe zones with collision-free shelf packing.
// AI never places these; the engine does. Users can drag things afterwards.

import type { PanelGraph, Panel } from "@packforge/dielines";
import type { TextElement, TextRole } from "@packforge/shared";
import { DEFAULT_SAFE_ZONE_MM } from "@packforge/shared";
export interface Rect { x: number; y: number; w: number; h: number }
export function panelBounds(panel: Panel): Rect {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const p of panel.polygon) {
    if (p.x < minX) minX = p.x; if (p.y < minY) minY = p.y;
    if (p.x > maxX) maxX = p.x; if (p.y > maxY) maxY = p.y;
  }
  return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
}
export function safeZone(panel: Panel, inset = DEFAULT_SAFE_ZONE_MM): Rect {
  const b = panelBounds(panel);
  return { x: b.x + inset, y: b.y + inset, w: Math.max(0, b.w - 2 * inset), h: Math.max(0, b.h - 2 * inset) };
}
// Minimum letter height (mm) by panel area - simplified Legal Metrology
// ladder; packages/rules (Phase 3) supersedes with the full table.
export function minLetterHeightMm(panelAreaMm2: number): number {
  if (panelAreaMm2 < 10000) return 1.0;
  if (panelAreaMm2 < 25000) return 1.5;
  if (panelAreaMm2 < 50000) return 2.5;
  if (panelAreaMm2 < 100000) return 3.0;
  return 4.0;
}
export const FRONT_ROLES: TextRole[] = ["brand", "product-name", "variant"];
export const BACK_ROLES: TextRole[] = ["net-quantity", "mrp", "ingredients", "allergens", "fssai-license", "veg-mark", "manufacturer", "consumer-care"];
export const SIDE_ROLES: TextRole[] = ["barcode-human", "recycling"];
const DEFAULT_TEXT: Partial<Record<TextRole, string>> = {
  "net-quantity": "Net Qty: 100 g",
  mrp: "MRP Rs. incl. of all taxes",
  ingredients: "Ingredients: see pack",
  allergens: "Contains: -",
  "fssai-license": "FSSAI Lic. No. 000000000000",
  "veg-mark": "[Veg]",
  manufacturer: "Mfd. by",
  "consumer-care": "Consumer care: care@example.com",
  "barcode-human": "8 901234 567890",
  recycling: "Category I - Rigid"
};
export interface PlacementOpts {
  fontFamily: string;
  overrides?: Partial<Record<TextRole, string>>;
}
function estTextWidthMm(text: string, fontSizeMm: number): number {
  return Math.round(text.length * fontSizeMm * 0.58 * 100) / 100;
}

// Shelf-pack roles top-down inside a safe zone; wraps to a new row on overflow.
function packRoles(roles: TextRole[], zone: Rect, minFont: number, opts: PlacementOpts, panelId: string): TextElement[] {
  const out: TextElement[] = [];
  let cursorY = zone.y;
  let rowX = zone.x; let rowH = 0;
  for (const role of roles) {
    const text = opts.overrides?.[role] ?? DEFAULT_TEXT[role] ?? role;
    const fs = role === "brand" || role === "product-name" ? Math.max(minFont * 2, 6) : minFont;
    const w = Math.min(estTextWidthMm(text, fs), zone.w);
    const lineH = fs * 1.25;
    if (rowX + w > zone.x + zone.w && rowX > zone.x) {
      cursorY += rowH + minFont * 0.6; rowX = zone.x; rowH = 0;
    }
    out.push({ id: "txt-" + panelId + "-" + role, role, text, x: rowX, y: cursorY, fontSizeMm: fs, fontFamily: opts.fontFamily, anchor: "start", color: "#1a1a16" });
    rowX += w + minFont * 0.8;
    rowH = Math.max(rowH, lineH);
  }
  return out;
}
export function pickPanels(graph: PanelGraph): { front: Panel; back: Panel; side: Panel } {
  const bodies = graph.panels.filter(p => p.role === "body" || p.role === "base");
  const sorted = [...bodies].sort((a, b) => panelBounds(b).w * panelBounds(b).h - panelBounds(a).w * panelBounds(a).h);
  const front = sorted[0] ?? graph.panels[0] as Panel;
  const back = sorted[1] ?? front; const side = sorted[2] ?? back;
  return { front, back, side };
}
export function placeMandatoryElements(graph: PanelGraph, opts: PlacementOpts): TextElement[] {
  const { front, back, side } = pickPanels(graph);
  const mk = (panel: Panel, roles: TextRole[]): TextElement[] => {
    const zone = safeZone(panel);
    const minFont = minLetterHeightMm(zone.w * zone.h);
    return packRoles(roles, zone, minFont, opts, panel.id);
  };
  return [...mk(front, FRONT_ROLES), ...mk(back, BACK_ROLES), ...mk(side, SIDE_ROLES)];
}
export function rectsOverlap(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.w && b.x < a.x + a.w && a.y < b.y + b.h && b.y < a.y + a.h;
}
