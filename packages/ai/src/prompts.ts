// Prompt composer: maps the brief style slider to CONCRETE generation traits.
// Never free-text into the pipeline: every field here feeds structured prompts
// and the deterministic mock alike.

export interface StyleTraits {
  whitespaceRatio: number;   // 0..1 target empty area on hero panel
  ornamentDensity: number;   // 0..1 decorative element count proxy
  leading: "photography" | "illustration" | "typographic";
  saturationBoost: number;   // -0.2 .. +0.2 palette adjustment
  promptFragment: string;
}
export function styleTraits(minimalism: number): StyleTraits {
  const m = Math.max(0, Math.min(100, minimalism)) / 100;
  const leading = m < 0.33 ? "typographic" : m < 0.66 ? "illustration" : "photography";
  return {
    whitespaceRatio: Math.round((1 - m) * 70 + 15) / 100,
    ornamentDensity: Math.round(m * 90 + 5) / 100,
    leading,
    saturationBoost: Math.round((m - 0.5) * 0.4 * 100) / 100,
    promptFragment: leading + "-led composition, whitespace " + Math.round((1 - m) * 100) + "%",
  };
}