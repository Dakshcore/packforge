// Intent engine: user words -> structured design intent -> fabric recommendations.
export interface DesignIntent { garmentType: string; drape: "structured" | "balanced" | "fluid"; season: "summer" | "winter" | "all-season"; formality: "casual" | "smart" | "formal" | "luxury"; keywords: string[]; preferredOpacity: string[]; preferStretch: boolean }
const GARMENTS: Array<[string, string[]]> = [["dress", ["dress", "gown", "maxi", "midi", "frock"]], ["shirt", ["shirt", "formal shirt", "button-down"]], ["tee", ["tee", "t-shirt", "tshirt", "top"]], ["hoodie", ["hoodie", "sweatshirt", "pullover"]], ["kurta", ["kurta", "kurti", "ethnic"]], ["jeans", ["jeans", "denim", "trousers"]], ["activewear", ["gym", "sport", "active", "yoga"]], ["kidswear", ["kids", "baby", "infant"]]];
const DRAPE_WORDS: Record<string, string[]> = { fluid: ["flowy", "flowing", "fluid", "airy", "floaty", "draped", "silky", "soft fall"], structured: ["structured", "stiff", "crisp", "boxy", "tailored", "hold shape", "architectural"], balanced: ["balanced", "everyday", "regular", "normal"] };
export function parseIntent(text: string): DesignIntent { const t = text.toLowerCase(); const kw = t.split(/[^a-z0-9]+/).filter(Boolean); let garmentType = "tee"; for (const [g, words] of GARMENTS) { if (words.some(w => t.includes(w))) { garmentType = g; break; } }
let drape: DesignIntent["drape"] = "balanced"; for (const [d, words] of Object.entries(DRAPE_WORDS)) { if (words.some(w => t.includes(w))) { drape = d as DesignIntent["drape"]; break; } }
let season: DesignIntent["season"] = "all-season"; if (/summer|hot|breathable|cool/.test(t)) season = "summer"; if (/winter|warm|cold|cozy/.test(t)) season = "winter";
let formality: DesignIntent["formality"] = "casual"; if (/formal|office|business/.test(t)) formality = "formal"; if (/party|evening|wedding/.test(t)) formality = "smart"; if (/luxury|premium|premium feel|high-end/.test(t)) formality = "luxury";
const preferStretch = /stretch|flexible|move|gym|active|fit/.test(t); return { garmentType, drape, season, formality, keywords: kw, preferredOpacity: [], preferStretch }; }
export interface FabricRecommendation { fabricId: string; name: string; score: number; reasons: string[]; physics: import("./fabrics.ts").FabricPhysics; drapeCoefficient: number; costTier: number; indiaMills: string[] }
const DRAPE_TARGET: Record<DesignIntent["drape"], number> = { structured: 0.75, balanced: 0.5, fluid: 0.25 };
export function recommendFabrics(intent: DesignIntent, topN = 5): FabricRecommendation[] { const target = DRAPE_TARGET[intent.drape]; const scored = FABRICS.map(f => { const reasons: string[] = []; let score = 0;
const drapeDelta = Math.abs(f.drapeCoefficient - target); score += Math.max(0, 40 - drapeDelta * 100); reasons.push("drape " + f.drapeCoefficient + " vs target " + target);
if (f.bestFor.some(b => intent.garmentType.includes(b) || b.includes(intent.garmentType))) { score += 25; reasons.push("ideal for " + intent.garmentType); }
if (intent.season === "summer" && (f.construction === "woven-plain" || f.gsmRange[0] < 200 || f.handFeel.includes("breathable"))) { score += 15; reasons.push("breathable for summer"); }
if (intent.season === "winter" && (f.gsmRange[1] > 300 || f.handFeel.includes("warm") || f.handFeel.includes("plush"))) { score += 15; reasons.push("warmth for winter"); }
if (intent.preferStretch && (f.stretchClass === "stretchy" || f.stretchClass === "4-way" || f.physics.stretchWarp < 20)) { score += 12; reasons.push("stretch mobility"); }
if (intent.formality === "luxury" && f.costTier >= 3) { score += 10; reasons.push("premium tier"); } if (intent.formality === "casual" && f.costTier <= 2) { score += 6; reasons.push("value tier"); }
return { fabricId: f.id, name: f.name, score: Math.round(score * 10) / 10, reasons, physics: f.physics, drapeCoefficient: f.drapeCoefficient, costTier: f.costTier, indiaMills: f.indiaMills }; });
scored.sort((a, b) => b.score - a.score); return scored.slice(0, topN); }
import { FABRICS } from "./fabrics.ts";
