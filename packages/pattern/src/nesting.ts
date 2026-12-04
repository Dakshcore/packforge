import type { CutPiece } from "./pieces.ts";
export interface PlacedPiece { pieceId: string; x: number; y: number; rotated: boolean; w: number; h: number }
export interface NestResult {
  placements: PlacedPiece[];
  fabricWidthMm: number;
  markerLengthMm: number;
  utilizationPct: number;
  totalPieces: number;
}
// Shelf nesting (first-fit decreasing height, rotation allowed). Deterministic.
// Guilotine/shelf is the v1 algorithm; skyline + genetic refinement = Wave-2 completion.
export function nest(pieces: CutPiece[], fabricWidthMm: number): NestResult {
  type Item = { p: CutPiece; w: number; h: number; rot: boolean };
  const items: Item[] = [];
  for (const p of pieces) {
    const fitsFlat = p.widthMm <= fabricWidthMm;
    const fitsRot = p.heightMm <= fabricWidthMm;
    if (!fitsFlat && !fitsRot) throw new Error("Piece " + p.id + " wider than fabric in both orientations");
    // Prefer orientation that wastes less width; tie-break by taller-first for shelf packing.
    const useRot = fitsRot && (!fitsFlat || p.heightMm > p.widthMm);
    items.push({ p, w: useRot ? p.heightMm : p.widthMm, h: useRot ? p.widthMm : p.heightMm, rot: useRot });
  }
  items.sort((a, b) => b.h - a.h || b.w - a.w);
  const placements: PlacedPiece[] = [];
  let cursorX = 0, cursorY = 0, shelfH = 0, markerLen = 0;
  for (const it of items) {
    if (cursorX + it.w > fabricWidthMm) { cursorY += shelfH; cursorX = 0; shelfH = 0; }
    placements.push({ pieceId: it.p.id, x: Math.round(cursorX * 100) / 100, y: Math.round(cursorY * 100) / 100, rotated: it.rot, w: it.w, h: it.h });
    cursorX += it.w;
    shelfH = Math.max(shelfH, it.h);
    markerLen = Math.max(markerLen, cursorY + shelfH);
  }
  const pieceArea = (pl: PlacedPiece): number => pl.w * pl.h;
  const used = placements.reduce((s, pl) => s + pieceArea(pl), 0);
  const util = (used / (markerLen * fabricWidthMm)) * 100;
  return {
    placements,
    fabricWidthMm,
    markerLengthMm: Math.round(markerLen * 100) / 100,
    utilizationPct: Math.round(util * 10) / 10,
    totalPieces: placements.length,
  };
}
