// Deterministic offline provider: seeded procedural SVG art. Stands in for
// Flux/SDXL until keys exist; the adapter contract is identical, so swapping
// providers cannot touch downstream code. Same seed => same pixels, always.

import type { AiProvider, ArtworkRequest, CopyRequest, DesignDirection, DirectionRequest, Motif } from "./provider.ts";
import { styleTraits } from "./prompts.ts";

function mulberry32(seed: number): () => number {
  let a = seed >>> 0;
  return () => {
    a |= 0; a = (a + 0x6d2b79f5) | 0;
    let t = Math.imul(a ^ (a >>> 15), 1 | a);
    t = (t + Math.imul(t ^ (t >>> 7), 61 | t)) ^ t;
    return ((t ^ (t >>> 14)) >>> 0) / 4294967296;
  };
}
const MOTIFS: Motif[] = ["typographic", "geometric", "organic", "stripe", "frame"];
const NAMES = ["Quiet Mark", "Bold Bloom", "Field Notes", "Sunbeam", "Mono Studio", "Heritage Press", "Neon Grove", "Paper Sky"];
function shade(hex: string, amt: number): string {
  const n = parseInt(hex.slice(1), 16);
  const r = Math.max(0, Math.min(255, ((n >> 16) & 255) + amt));
  const g = Math.max(0, Math.min(255, ((n >> 8) & 255) + amt));
  const b = Math.max(0, Math.min(255, (n & 255) + amt));
  return "#" + ((r << 16) | (g << 8) | b).toString(16).padStart(6, "0");
}
function artFor(req: ArtworkRequest): string {
  const rng = mulberry32(req.direction.seed * 7919 + req.panelId.length * 31);
  const t = styleTraits(req.direction.minimalism);
  const pal = req.direction.palette;
  const bg = pal[0] ?? "#eee7d8";
  const fg = pal[1] ?? "#2a2a26";
  const ac = pal[2] ?? shade(fg, 40);
  const W = req.widthMm, H = req.heightMm;
  const el: string[] = [];
  const shapes = Math.max(1, Math.round(t.ornamentDensity * 8));
  for (let i = 0; i < shapes; i++) {
    const cx = rng() * W, cy = rng() * H, r = (0.06 + rng() * 0.16) * Math.min(W, H);
    const col = [fg, ac, shade(ac, 30)][Math.floor(rng() * 3)] ?? ac;
    if (req.direction.motif === "stripe") {
      el.push("<rect x=\"" + (rng() * W).toFixed(1) + "\" y=\"0\" width=\"" + (r / 2).toFixed(1) + "\" height=\"" + H + "\" fill=\"" + col + "\"/>");
    } else if (req.direction.motif === "geometric") {
      el.push("<circle cx=\"" + cx.toFixed(1) + "\" cy=\"" + cy.toFixed(1) + "\" r=\"" + r.toFixed(1) + "\" fill=\"" + col + "\"/>");
    } else if (req.direction.motif === "organic") {
      const dx = (rng() - 0.5) * r * 2, dy = (rng() - 0.5) * r * 2;
      el.push("<ellipse cx=\"" + cx.toFixed(1) + "\" cy=\"" + cy.toFixed(1) + "\" rx=\"" + r.toFixed(1) + "\" ry=\"" + (r * 0.6).toFixed(1) + "\" transform=\"rotate(" + (rng() * 90).toFixed(0) + " " + cx.toFixed(1) + " " + cy.toFixed(1) + ")\" fill=\"" + col + "\" opacity=\"0.85\"/>");
    } else if (req.direction.motif === "frame") {
      const m = Math.min(W, H) * 0.08;
      el.push("<rect x=\"" + m.toFixed(1) + "\" y=\"" + m.toFixed(1) + "\" width=\"" + (W - 2 * m).toFixed(1) + "\" height=\"" + (H - 2 * m).toFixed(1) + "\" fill=\"none\" stroke=\"" + col + "\" stroke-width=\"" + (1 + rng()).toFixed(1) + "\"/>");
    } else {
      el.push("<circle cx=\"" + cx.toFixed(1) + "\" cy=\"" + cy.toFixed(1) + "\" r=\"" + (r * 0.5).toFixed(1) + "\" fill=\"" + col + "\"/>");
    }
  }
  return "<svg xmlns=\"http://www.w3.org/2000/svg\" viewBox=\"0 0 " + W + " " + H + "\">" +
    "<rect width=\"" + W + "\" height=\"" + H + "\" fill=\"" + bg + "\"/>" + el.join("") + "</svg>";
}
export class MockProvider implements AiProvider {
  readonly name = "mock-procedural-v1";
  async generateDirections(req: DirectionRequest): Promise<DesignDirection[]> {
    const n = Math.max(6, Math.min(10, req.count));
    const out: DesignDirection[] = [];
    for (let i = 0; i < n; i++) {
      const span = 100 / (n - 1);
      const minimalism = Math.round(i * span);
      const seed = req.baseSeed + i * 1013904223;
      const motif = MOTIFS[i % MOTIFS.length] as Motif;
      const alt = i % 2 === 1 ? shade(req.brandPalette[0] ?? "#eee7d8", -18) : req.brandPalette[0] ?? "#eee7d8";
      out.push({
        id: "dir-" + req.baseSeed + "-" + i,
        name: NAMES[i % NAMES.length] as string,
        rationale: motif + "-led, " + (minimalism < 34 ? "minimal whitespace-forward" : minimalism < 67 ? "balanced ornament" : "maximalist full-bleed"),
        minimalism, seed,
        palette: [alt, req.brandPalette[1] ?? "#2a2a26", req.brandPalette[2] ?? "#c96f4a"],
        motif });
    }
    return out;
  }
  async generatePanelArtwork(req: ArtworkRequest): Promise<string> {
    return artFor(req);
  }
  async generateCopy(req: CopyRequest): Promise<string[]> {
    const tone = req.toneWords[0] ?? "honest";
    if (req.kind === "tagline") {
      return [req.productName + " - " + tone + " by design", "Small batch. " + tone + " forever.", "Made to be " + tone + "."].slice(0, req.count);
    }
    return ["Our " + req.productName + " is made with " + tone + " care and nothing hidden."].slice(0, req.count);
  }
}export const mockProvider: AiProvider = new MockProvider();
