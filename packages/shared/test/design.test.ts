import { test } from "node:test";
import assert from "node:assert/strict";
import { createDesignDocument, bumpVersion, stampHash } from "../src/design.ts";
import { ean13Checksum, isValidEan13, validateBarcodeSpec, ean13WidthMm } from "../src/barcode.ts";

test("version bump chains hashes immutably", () => {
  const d1 = createDesignDocument("d1", "p1", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
  assert.equal(d1.version, 1);
  assert.equal(d1.versionHash, stampHash(d1));
  const d2 = bumpVersion(d1, (d) => { d.materials.gsm = 400; });
  assert.equal(d2.version, 2);
  assert.equal(d2.parentVersionHash, d1.versionHash);
  assert.notEqual(d2.versionHash, d1.versionHash);
  assert.equal(d1.materials.gsm, 350, "original untouched");
});
test("EAN-13 checksum maths", () => {
  assert.equal(ean13Checksum("890123456789"), 0);
  assert.ok(isValidEan13("8901234567890"));
  assert.ok(!isValidEan13("8901234567891"));
  const errs = validateBarcodeSpec({ symbology: "EAN13", value: "8901234567890", heightMm: 12, magnification: 1 });
  assert.equal(errs.length, 0);
  const bad = validateBarcodeSpec({ symbology: "EAN13", value: "8901234567891", heightMm: 8, magnification: 0.5 });
  assert.ok(bad.length >= 3);
  assert.ok(ean13WidthMm(1) > 37 && ean13WidthMm(1) < 38);
});