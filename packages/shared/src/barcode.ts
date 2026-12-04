// Barcode math + spec (encoder-agnostic). bwip-js renders in the API layer;
// here we own validation and placement constraints so bad codes fail fast.

export type BarcodeSymbology = "EAN13" | "UPCA" | "GS128" | "QR";

export interface BarcodeSpec {
  symbology: BarcodeSymbology;
  value: string;
  heightMm: number;      // bar height (GS1: 13mm nominal, min 10mm at 100% mag)
  magnification: number; // 0.8 .. 2.0 for EAN/UPC
}

export const EAN13_MAG_MIN = 0.8;
export const EAN13_MAG_MAX = 2.0;
export const QUIET_ZONE_MULT = 11; // x-module widths total (left 3 + right 7 approx at 1x)

export function ean13Checksum(digits12: string): number {
  let sum = 0;
  for (let i = 0; i < 12; i++) {
    const d = Number(digits12[i]);
    if (!Number.isInteger(d)) throw new Error("EAN-13 needs 12 numeric digits before the check digit");
    sum += d * (i % 2 === 0 ? 1 : 3);
  }
  return (10 - (sum % 10)) % 10;
}
export function isValidEan13(code: string): boolean {
  if (!/^[0-9]{13}$/.test(code)) return false;
  return ean13Checksum(code.slice(0, 12)) === Number(code[12]);
}
export function upcaToEan13(upca: string): string {
  if (!/^[0-9]{12}$/.test(upca)) throw new Error("UPC-A must be 12 digits");
  return "0" + upca;
}
export function ean13WidthMm(magnification: number): number {
  return Math.round(37.29 * magnification * 100) / 100;
}
export function validateBarcodeSpec(spec: BarcodeSpec): string[] {
  const errs: string[] = [];
  if (spec.symbology === "EAN13" || spec.symbology === "UPCA") {
    if (spec.magnification < EAN13_MAG_MIN || spec.magnification > EAN13_MAG_MAX) {
      errs.push("magnification outside GS1 range 0.8-2.0");
    }
    if (spec.heightMm < 10) errs.push("bar height below 10mm GS1 minimum");
    const raw = spec.symbology === "UPCA" ? upcaToEan13(spec.value) : spec.value;
    if (!isValidEan13(raw)) errs.push("checksum invalid for " + spec.symbology);
  }
  if (spec.symbology === "QR" && spec.heightMm < 10) errs.push("QR below 10mm minimum scan size");
  return errs;
}
