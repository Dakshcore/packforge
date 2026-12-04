// Wave 2 demo: K3 Pattern-Nesting kernel. Core tee -> graded 4 sizes -> nested marker -> tech pack.
import { mkdirSync, writeFileSync } from "node:fs";
import { createPattern } from "@packforge/pattern";
import { performance } from "node:perf_hooks";

mkdirSync("out", { recursive: true });
const inst = createPattern({
  styleName: "Core Tee 2201",
  baseSize: { chestCircumferenceMm: 1000, bodyLengthMm: 700, sleeveLengthMm: 200, shoulderWidthMm: 440, neckCircumferenceMm: 400, hemCircumferenceMm: 980 },
  fabric: { kind: "single-jersey", gsm: 180, usableWidthMm: 1600, shrinkagePct: 3 },
});
const t0 = performance.now();
const json = JSON.stringify({ pieces: inst.pieces, nest: inst.nest, techPack: inst.techPack }, null, 2);
writeFileSync("out/techpack-core-tee-2201.json", json);
console.log("K3 Pattern-Nesting - Core Tee 2201");
console.log("sizes:", inst.sizes.join("/"), "| pieces:", inst.pieceCount, "| marker:", inst.nest.markerLengthMm + "mm x " + inst.nest.fabricWidthMm + "mm");
console.log("utilization:", inst.nest.utilizationPct + "% | fabric:", inst.techPack.fabricConsumptionMPerGarment + "m/" + inst.techPack.fabricKgPerGarment + "kg per garment");
console.log("t=" + (performance.now() - t0).toFixed(0) + "ms -> out/techpack-core-tee-2201.json");
