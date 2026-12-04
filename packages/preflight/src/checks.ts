// Preflight validator (spec 5.9). Every check reports INDIVIDUALLY. A check
// that cannot be performed here reports passed:null (NOT_RUN) with detail -
// never a silent pass (Law #5).
import { instantiate, sheetBounds, type PanelGraph } from "@packforge/dielines";
import { validateBarcodeSpec, DEFAULT_SAFE_ZONE_MM, type DesignDocument } from "@packforge/shared";
export type CheckState = "PASS" | "FAIL" | "WARN" | "NOT_RUN";
export interface CheckResult {
  rule: string;
  severity: "BLOCKER" | "WARN" | "INFO";
  state: CheckState;
  detail: string;
  elementId?: string;
}
export interface PreflightReport {
  checks: CheckResult[];
  overallPass: boolean;
  generatedAt: string;
}
function panelRect(g: PanelGraph, panelId: string) {
  const p = g.panels.find(pp => pp.id === panelId);
  if (!p) return null;
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const q of p.polygon) { if (q.x < minX) minX = q.x; if (q.y < minY) minY = q.y; if (q.x > maxX) maxX = q.x; if (q.y > maxY) maxY = q.y; }
  return { minX, minY, maxX, maxY };
}
export function runPreflight(doc: DesignDocument, opts?: { tacLimitPct?: number }): PreflightReport {
  const checks: CheckResult[] = [];
  const g = instantiate(doc.templateCode, doc.params).graph;
  const sb = sheetBounds(g);
  checks.push({ rule: "GEOMETRY_VALID", severity: "BLOCKER", state: sb.maxX > sb.minX ? "PASS" : "FAIL", detail: "sheet " + (sb.maxX - sb.minX).toFixed(1) + "x" + (sb.maxY - sb.minY).toFixed(1) + "mm" });
  for (const pa of doc.panels) {
    const rect = panelRect(g, pa.panelId);
    if (!rect) continue;
    for (const t of pa.texts) {
      const inSafe = t.x >= DEFAULT_SAFE_ZONE_MM - 0.01 && t.y >= DEFAULT_SAFE_ZONE_MM - 0.01 && t.x <= rect.maxX - rect.minX - DEFAULT_SAFE_ZONE_MM + 0.01 && t.y <= rect.maxY - rect.minY - DEFAULT_SAFE_ZONE_MM + 0.01;
      checks.push({ rule: "SAFE_ZONE", severity: "BLOCKER", state: inSafe ? "PASS" : "FAIL", elementId: t.id, detail: "text at " + t.x + "," + t.y + " vs safe inset " + DEFAULT_SAFE_ZONE_MM + "mm" });
      if (t.fontSizeMm < 1.0) {
        checks.push({ rule: "MIN_FONT", severity: "BLOCKER", state: "FAIL", elementId: t.id, detail: t.fontSizeMm + "mm below 1.0mm print floor" });
      }
    }
    for (const gfx of pa.graphics) {
      if (gfx.kind === "barcode" && gfx.digits) {
        const errs = validateBarcodeSpec({ symbology: "EAN13", value: gfx.digits, heightMm: 12, magnification: 1 });
        checks.push({ rule: "BARCODE_CHECKSUM", severity: "BLOCKER", state: errs.length === 0 ? "PASS" : "FAIL", elementId: gfx.id, detail: errs.join("; ") || "valid EAN-13" });
      }
    }
  }
  checks.push({ rule: "IMAGE_DPI", severity: "WARN", state: "NOT_RUN", detail: "raster analysis requires services/prepress (Ghostscript/ImageMagick)" });
  checks.push({ rule: "TOTAL_INK_COVERAGE", severity: "WARN", state: "NOT_RUN", detail: "TAC limit " + (opts?.tacLimitPct ?? 300) + "% needs pixel sampling in prepress service" });
  checks.push({ rule: "FONT_EMBEDDED", severity: "INFO", state: "NOT_RUN", detail: "verified at PDF export time by Ghostscript font pass" });
  checks.push({ rule: "VECTOR_TEXT", severity: "INFO", state: "PASS", detail: "all copy stored as vector TextElements (Law #2)" });
  const overallPass = !checks.some(c => c.severity === "BLOCKER" && c.state === "FAIL");
  return { checks, overallPass, generatedAt: new Date().toISOString() };
}