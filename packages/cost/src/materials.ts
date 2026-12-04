// Substrate database (deterministic costing inputs). Prices are indicative
// INR/kg defaults; factory profiles override in Phase 4.

export interface Substrate {
  name: string;
  family: "paper" | "board" | "film" | "foil-laminate";
  pricePerKgInr: number;
  recyclability: number;      // 0..1
  recycledContentPct: number; // typical
  plasticFree: boolean;
  monoMaterial: boolean;
}
export const SUBSTRATES: Record<string, Substrate> = {
  SBS: { name: "SBS board", family: "board", pricePerKgInr: 145, recyclability: 0.9, recycledContentPct: 10, plasticFree: true, monoMaterial: true },
  KRAFT: { name: "Kraft board", family: "board", pricePerKgInr: 120, recyclability: 0.95, recycledContentPct: 60, plasticFree: true, monoMaterial: true },
  RECYCLED_BOARD: { name: "Recycled greyboard", family: "board", pricePerKgInr: 110, recyclability: 0.9, recycledContentPct: 90, plasticFree: true, monoMaterial: true },
  CORRUGATED: { name: "Corrugated kraft", family: "paper", pricePerKgInr: 95, recyclability: 0.95, recycledContentPct: 70, plasticFree: true, monoMaterial: true },
  MONO_PE: { name: "Mono-PE film", family: "film", pricePerKgInr: 165, recyclability: 0.6, recycledContentPct: 0, plasticFree: false, monoMaterial: true },
  MET_PET: { name: "Metallized PET laminate", family: "foil-laminate", pricePerKgInr: 210, recyclability: 0.25, recycledContentPct: 0, plasticFree: false, monoMaterial: false },
};