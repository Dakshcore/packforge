// Phase 1 acceptance demo: instantiate ALL TEN templates -> validate ->
// export SVG/DXF/JSON/proof PDF. Budget: instantiate < 300ms each.
import { mkdirSync, writeFileSync } from "node:fs";
import { performance } from "node:perf_hooks";
import { instantiate, toSvg, toDxf, toProofPdf, graphHash, REGISTRY } from "@packforge/dielines";

const outDir = "out";
mkdirSync(outDir, { recursive: true });

const JOBS: Array<[string, Record<string, number>]> = [
  ["STE", { L: 90, W: 40, H: 150 }],
  ["RTE", { L: 90, W: 40, H: 150 }],
  ["AUTO_BOTTOM", { L: 90, W: 40, H: 150 }],
  ["MAILER", { L: 220, W: 160, H: 60 }],
  ["RSC", { L: 300, W: 200, H: 150 }],
  ["TRAY", { L: 300, W: 200, H: 150 }],
  ["TWO_PIECE", { L: 100, W: 80, H: 120 }],
  ["SLEEVE", { L: 200, W: 120, bandHeight: 80 }],
  ["POUCH", { width: 100, height: 150 }],
  ["LABEL", { diameter: 64, height: 90 }],
];
console.log("PackForge Phase 1 acceptance demo - " + Object.keys(REGISTRY).length + " templates registered");
for (const [code, params] of JOBS) {
  const t0 = performance.now();
  const inst = instantiate(code, params);
  const dt = performance.now() - t0;
  if (dt > 300) throw new Error("instantiate budget blown: " + dt.toFixed(1) + "ms");
  const base = outDir + "/" + code.toLowerCase().split("_").join("-") + "-demo";
  writeFileSync(base + ".svg", toSvg(inst.graph));
  writeFileSync(base + ".dxf", toDxf(inst.graph));
  writeFileSync(base + ".json", JSON.stringify(inst, null, 2));
  writeFileSync(base + "-proof.pdf", toProofPdf(inst.graph, code));
  console.log(code, inst.graph.panels.length, inst.issues.length, graphHash(inst.graph), dt.toFixed(1));
}
console.log("PASS: all instantiations within 300ms budget; artifacts in ./out");
