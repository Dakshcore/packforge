// Universal demo: sentence -> design -> physics -> pattern -> factories. One trace.
import { mkdirSync, writeFileSync } from "node:fs";
import { runDesignPipeline } from "../../../packages/knowledge/src/index.ts";
import { INDIA_FACTORIES, INTERNATIONAL_FACTORIES } from "../../../packages/factorydata/src/index.ts";
import { performance } from "node:perf_hooks"; mkdirSync("out", { recursive: true });
const t0 = performance.now(); const r = runDesignPipeline({ prompt: "flowy summer maxi dress for a wedding, premium feel", baseSize: { chestCircumferenceMm: 920, bodyLengthMm: 1100, sleeveLengthMm: 180, shoulderWidthMm: 380, neckCircumferenceMm: 380, hemCircumferenceMm: 1300 }, allFactories: [...INDIA_FACTORIES, ...INTERNATIONAL_FACTORIES] });
console.log("PackForge Universal - end-to-end design pipeline"); console.log("fabric:", r.chosenFabric.name, "(score", r.chosenFabric.score + ", est drape", r.chosenFabric.drapeEstimated + ")");
console.log("alternates:", r.alternates.map(a => a.name).join(" | ")); console.log("pattern:", r.pattern.pieceCount, "pieces,", r.pattern.sizes.join("/"), "@", r.pattern.nest.utilizationPct + "% util");
console.log("fabric/garment:", r.pattern.techPack.fabricConsumptionMPerGarment + "m", r.pattern.techPack.fabricKgPerGarment + "kg"); for (const f of r.factories) console.log("  ", f.name, "-", f.city, "Q" + f.quality, "MOQ", f.moq, f.leadTimeDays + "d");
writeFileSync("out/universal-pipeline.json", JSON.stringify(r, null, 2)); console.log("trace:", r.trace.join(" -> ")); console.log("t=" + (performance.now() - t0).toFixed(0) + "ms -> out/universal-pipeline.json");
