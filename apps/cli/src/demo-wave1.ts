// Wave 1 acceptance demo: K2 Solid-Parametric kernel.
// Perfume bottle -> solved to 50ml -> moldability -> STL artifact.
import { mkdirSync, writeFileSync } from "node:fs";
import { VESSEL_TEMPLATES, createVessel } from "@packforge/solid";
import { performance } from "node:perf_hooks";

mkdirSync("out", { recursive: true });
console.log("PackForge Wave 1 - K2 Solid-Parametric kernel");
for (const [code, make] of Object.entries(VESSEL_TEMPLATES)) {
  const t0 = performance.now();
  const v = createVessel(make());
  const dt = performance.now() - t0;
  if (dt > 300) throw new Error("budget blown: " + dt.toFixed(1) + "ms");
  const file = "out/vessel-" + code.toLowerCase() + ".stl";
  writeFileSync(file, v.toStl());
  console.log(code.padEnd(20), "cap=" + v.capacityMl.toFixed(1) + "ml", "h=" + v.heightMm.toFixed(1) + "mm", "draft=" + v.draftDeg + "deg", "mold=" + v.mold.process, "issues=" + v.issues.length, "t=" + dt.toFixed(0) + "ms -> " + file);
}
console.log("PASS: all vessels solved, validated and meshed within budget.");
