// Sustainability score 0-100 + improvement suggestions (spec 5.8).
import { SUBSTRATES } from "./materials.ts";

export interface SustainabilityResult {
  score: number;
  parts: { recyclability: number; monoBonus: number; recycledBonus: number; plasticFreeBonus: number; inkPenalty: number };
  suggestions: string[];
}
export function sustainabilityScore(substrate: string, colors: number): SustainabilityResult {
  const s = SUBSTRATES[substrate];
  if (!s) throw new Error("unknown substrate: " + substrate);
  const recyclability = Math.round(s.recyclability * 50);
  const monoBonus = s.monoMaterial ? 15 : 0;
  const recycledBonus = Math.round((s.recycledContentPct / 100) * 15);
  const plasticFreeBonus = s.plasticFree ? 10 : 0;
  const inkPenalty = colors > 4 ? (colors - 4) * 3 : 0;
  const score = Math.max(0, Math.min(100, recyclability + monoBonus + recycledBonus + plasticFreeBonus - inkPenalty));
  const suggestions: string[] = [];
  if (!s.monoMaterial) suggestions.push("Switch to a mono-material substrate for kerbside recyclability");
  if (!s.plasticFree) suggestions.push("Paper/board alternative removes plastic EPR category");
  if (colors > 4) suggestions.push("Reduce to 4 colours (or use CMYK process) to cut ink penalty");
  if (s.recycledContentPct < 30) suggestions.push("Specify >=30% recycled content for EPR credit");
  return { score, parts: { recyclability, monoBonus, recycledBonus, plasticFreeBonus, inkPenalty }, suggestions };
}

// Material swap simulator: delta cost + delta score vs baseline (spec 5.8).
export function materialSwap(base: { substrate: string; unitPriceInr: number; colors: number }, candidate: string) {
  const a = sustainabilityScore(base.substrate, base.colors);
  const b = sustainabilityScore(candidate, base.colors);
  const ra = SUBSTRATES[base.substrate]!.pricePerKgInr;
  const rb = SUBSTRATES[candidate]!.pricePerKgInr;
  const estUnit = base.unitPriceInr * (rb / ra);
  return { substrate: candidate, estUnitPriceInr: Math.round(estUnit * 100) / 100, deltaInr: Math.round((estUnit - base.unitPriceInr) * 100) / 100, deltaScore: b.score - a.score };
}