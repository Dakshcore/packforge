// Large-format signage/POP: tile a banner across media strips with overlap.
export interface TilePlan { columns: number; tiles: Array<{ col: number; xMm: number; wMm: number; hMm: number }>; totalTileAreaM2: number; overlapMm: number }
export function tileBanner(wMm: number, hMm: number, mediaWidthMm: number, overlapMm = 10): TilePlan { if (mediaWidthMm <= overlapMm) throw new Error("Media width must exceed overlap"); const step = mediaWidthMm - overlapMm; const cols = Math.max(1, Math.ceil(wMm / step)); const tiles: TilePlan["tiles"] = []; let area = 0;
for (let c = 0; c < cols; c++) { const x = c * step; const w = Math.min(mediaWidthMm, wMm - x); tiles.push({ col: c, xMm: Math.round(x * 100) / 100, wMm: Math.round(w * 100) / 100, hMm }); area += (w * hMm) / 1e6; }
return { columns: cols, tiles, totalTileAreaM2: Math.round(area * 1000) / 1000, overlapMm }; }
