import { test } from "node:test";
import assert from "node:assert/strict";
import { createVessel, VESSEL_TEMPLATES, capacityMl, solveHeightForVolume, draftAngleDeg, matchNeck } from "../src/index.ts";
import type { VesselParams } from "../src/index.ts";

const cyl: VesselParams = {
  templateCode: "TEST-CYL", targetVolumeMl: 150, bodyHeightMm: 100, wallThicknessMm: 1,
  baseWallMultiplier: 2, material: "glass-soda-lime",
  neck: { style: "screw", outerDiameterMm: 19.9, heightMm: 14.3 },
  shoulder: { style: "straight", heightMm: 6 }, body: { style: "cylindrical", diameterMm: 40 },
  base: { style: "flat" },
};

test("analytic cylinder: numeric brimful capacity matches body + shoulder + neck within 2%", () => {
  // capacityMl is brimful: fluid fills body, shoulder and neck up to 1 wall below the rim.
  const w = 1, rBody = 20 - w, rNeck = 19.9 / 2 - w;
  const body = Math.PI * rBody * rBody * (100 - 2); // base wall 2
  const shoulder = (Math.PI * 6 / 3) * (rBody * rBody + rBody * rNeck + rNeck * rNeck); // straight shoulder = frustum
  const neck = Math.PI * rNeck * rNeck * (14.3 - w);
  const analytic = (body + shoulder + neck) / 1000;
  const got = capacityMl(cyl);
  assert.ok(Math.abs(got - analytic) / analytic < 0.02, "numeric " + got + " vs analytic " + analytic);
});

test("inverse solve hits target volume within 1%", () => {
  const solved = solveHeightForVolume({ ...cyl, targetVolumeMl: 150 });
  const got = capacityMl(solved);
  assert.ok(Math.abs(got - 150) / 150 < 0.01, "got " + got);
  assert.ok(solved.bodyHeightMm > 4 && solved.bodyHeightMm < 400);
});

test("all four presets instantiate with sane capacity", () => {
  for (const [code, make] of Object.entries(VESSEL_TEMPLATES)) {
    const v = createVessel(make());
    assert.ok(v.capacityMl > 1, code + " capacity " + v.capacityMl);
    assert.ok(v.profilePoints > 20, code + " profile points");
    assert.ok(typeof v.toStl() === "string" && v.toStl().includes("facet"));
  }
});

test("negative: PP cylinder fails draft angle; glass passes", () => {
  const ppJar = createVessel(VESSEL_TEMPLATES["CREAM-JAR-50"]!(), { solveVolume: false });
  assert.ok(ppJar.issues.some(i => i.rule === "DRAFT_ANGLE" && i.severity === "error"), "expected draft error");
  const glass = createVessel(VESSEL_TEMPLATES["PERFUME-ATOMIZER-50"]!());
  assert.ok(!glass.issues.some(i => i.rule === "DRAFT_ANGLE"), "glass should be exempt");
});

test("negative: thin glass wall errors; odd neck warns", () => {
  const thin = createVessel({ ...cyl, wallThicknessMm: 0.5 }, { solveVolume: false });
  assert.ok(thin.issues.some(i => i.rule === "MIN_WALL" && i.severity === "error"));
  const odd = createVessel({ ...cyl, neck: { style: "screw", outerDiameterMm: 21.3, heightMm: 15 } }, { solveVolume: false });
  assert.ok(odd.issues.some(i => i.rule === "NECK_NONSTANDARD"));
});

test("tip-over warning on extreme aspect; neck matcher finds GPI codes", () => {
  const slim = createVessel({
    ...cyl, bodyHeightMm: 240, body: { style: "cylindrical", diameterMm: 22 },
  }, { solveVolume: false });
  assert.ok(slim.issues.some(i => i.rule === "TIP_OVER"));
  assert.equal(matchNeck(19.9, 14.3)?.code, "20/410");
  assert.equal(matchNeck(99, 99), null);
});

test("draft angle math sanity: 45-degree cone", () => {
  const cone: VesselParams = { ...cyl, body: { style: "tapered", diameterMm: 40, taperRatio: 0 } };
  const deg = draftAngleDeg(cone);
  assert.ok(deg > 8 && deg < 15, "cone r=0->20 over h=100 is ~11.3deg, got " + deg);
});
