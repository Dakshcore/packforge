// K4 Flat-Vector kernel: books, signage, labels. Deterministic print math.
export type Binding = "saddle-stitch" | "perfect" | "hardcover" | "spiral";
export interface BookSpec { pageCount: number; trimWidthMm: number; trimHeightMm: number; binding: Binding; paperGsmInner: number; paperGsmCover: number; caliperUmPerGsm: number }
export interface ImpositionSheet { index: number; frontPages: number[]; backPages: number[]; sheetWidthMm: number; sheetHeightMm: number }
export interface BookPlan { binding: Binding; valid: boolean; issues: string[]; innerSheets: number; spreadWidthMm: number; spineWidthMm: number; imposition: ImpositionSheet[] }
// Spine width: inner sheets x 2 pages/sheet x gsm x caliper + cover allowance.
export function spineWidthMm(s: BookSpec): number {
  const innerSheets = Math.max(0, (s.pageCount - 4) / 2);
  const innerUm = innerSheets * 2 * s.paperGsmInner * s.caliperUmPerGsm;
  const coverUm = 2 * s.paperGsmCover * s.caliperUmPerGsm;
  return Math.round(((innerUm + coverUm) / 1000) * 100) / 100;
}
// Saddle-stitch imposition: printer spread pairs (last,first),(2,N-1)... per sheet, 4 pages/sheet.
export function planBook(s: BookSpec): BookPlan {
  const issues: string[] = [];
  const binding = s.binding;
  const innerPages = s.pageCount - 4; // minus 4 cover pages
  if (binding === "saddle-stitch" && innerPages % 4 !== 0) issues.push("Saddle-stitch requires inner pages divisible by 4; got " + innerPages);
  if (binding === "perfect" && s.pageCount < 48) issues.push("Perfect binding below 48 pages risks spine cracking; suggest saddle-stitch");
  if (s.pageCount % 2 !== 0) issues.push("Page count must be even; got " + s.pageCount);
  const imposition: ImpositionSheet[] = [];
  const spreadW = s.trimWidthMm * 2;
  if (binding === "saddle-stitch" && innerPages % 4 === 0) {
    const sheets = innerPages / 4;
    for (let i = 0; i < sheets; i++) {
      const outer = innerPages - i * 2;
      const inner = i * 2 + 1;
      imposition.push({ index: i, frontPages: [outer, i * 2 + 2], backPages: [inner, outer - 1], sheetWidthMm: spreadW, sheetHeightMm: s.trimHeightMm });
    }
  }
  const innerSheets = binding === "saddle-stitch" ? Math.floor(innerPages / 4) * 1 : Math.ceil(innerPages / 2);
  return { binding, valid: issues.length === 0, issues, innerSheets, spreadWidthMm: spreadW, spineWidthMm: spineWidthMm(s), imposition };
}
