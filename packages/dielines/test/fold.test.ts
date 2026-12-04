// Fold-solver property tests: at f=1 the folded bounding box must equal the
// physical box dimensions. This is the mathematical proof that what folds in
// 3D is exactly what cuts in the factory (Law #4).
import { test } from "node:test";
import assert from "node:assert/strict";
import { instantiate, foldedBounds, foldedPanels, solveFold } from "../src/index.ts";

const near = (a: number, b: number, tol = 0.5): void => {
  assert.ok(Math.abs(a - b) <= tol, "expected " + b + " +/- " + tol + ", got " + a);
};

test("STE folds to exactly W x H x L", () => {
  const g = instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxX - b.minX, 40);
  near(b.maxY - b.minY, 150);
  near(b.maxZ - b.minZ, 90);
});

test("RTE folds to exactly W x H x L", () => {
  const g = instantiate("RTE", { L: 90, W: 40, H: 150 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxX - b.minX, 40);
  near(b.maxY - b.minY, 150);
  near(b.maxZ - b.minZ, 90);
});

test("AUTO_BOTTOM folds to exactly W x H x L", () => {
  const g = instantiate("AUTO_BOTTOM", { L: 90, W: 40, H: 150 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxX - b.minX, 40);
  near(b.maxY - b.minY, 150);
  near(b.maxZ - b.minZ, 90);
});

test("MAILER folds to L x (W+clearance) x H", () => {
  const g = instantiate("MAILER", { L: 220, W: 160, H: 60 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxX - b.minX, 220);
  near(b.maxY - b.minY, 162);
  near(b.maxZ - b.minZ, 60);
});

test("TRAY folds to exactly L x W x H", () => {
  const g = instantiate("TRAY", { L: 300, W: 200, H: 150 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxX - b.minX, 300);
  near(b.maxY - b.minY, 200);
  near(b.maxZ - b.minZ, 150);
});

test("SLEEVE wraps to W x bandHeight x L ring", () => {
  const g = instantiate("SLEEVE", { L: 200, W: 120, bandHeight: 80 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxX - b.minX, 120);
  near(b.maxY - b.minY, 80);
  near(b.maxZ - b.minZ, 200);
});

test("POUCH folds flat onto itself", () => {
  const g = instantiate("POUCH", { width: 100, height: 150 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxZ - b.minZ, 0, 0.01);
  near(b.maxX - b.minX, 100);
  // Back web hinges at y = H + sealBand, so it lands on [sealBand, H + sealBand]:
  // folded height is H + sealBand (150 + 10), not H. See DECISIONS D2b.
  near(b.maxY - b.minY, 160);
});

test("TWO_PIECE folds both components upright", () => {
  const g = instantiate("TWO_PIECE", { L: 100, W: 80, H: 120 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxZ - b.minZ, 120);
});

test("LABEL lap folds behind by overlap", () => {
  const g = instantiate("LABEL", { diameter: 64, height: 90 }).graph;
  const b = foldedBounds(g, 1);
  near(b.maxZ - b.minZ, 15);
  near(b.maxY - b.minY, 90);
});
