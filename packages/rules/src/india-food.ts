// FSSAI (Labelling & Display) Regulations 2020 + EPR (PWM Rules) + GS1 checks.
import type { ComplianceInput, Declaration, Finding } from "./core.ts";
import { validateBarcodeSpec } from "@packforge/shared";

const FOOD_CATS = ["food", "beverage", "supplement"];

export function evaluateFssai(input: ComplianceInput): { findings: Finding[]; drafted: Declaration[] } {
  const findings: Finding[] = [];
  const drafted: Declaration[] = [];
  if (!FOOD_CATS.includes(input.category)) return { findings, drafted };
  const lic = input.texts.find(t => t.role === "fssai-license");
  if (!lic) {
    findings.push({ rule: "FSSAI_LICENSE_MISSING", severity: "BLOCKER", message: "FSSAI license number required on food packs" });
  } else if (!/\d{14}/.test(lic.text)) {
    findings.push({ rule: "FSSAI_LICENSE_FORMAT", severity: "BLOCKER", elementId: lic.id, message: "License number must be 14 digits" });
  }
  const mark = input.texts.find(t => t.role === "veg-mark" || t.role === "nonveg-mark");
  if (!mark) findings.push({ rule: "FSSAI_VEG_MARK", severity: "BLOCKER", message: "Veg/non-veg symbol required" });
  if (!input.texts.some(t => t.role === "ingredients")) {
    findings.push({ rule: "FSSAI_INGREDIENTS", severity: "BLOCKER", message: "Ingredient list required (descending order by weight)" });
  }
  if (!input.texts.some(t => t.role === "allergens")) {
    findings.push({ rule: "FSSAI_ALLERGENS", severity: "WARN", message: "Allergen declaration recommended (contain/gluten-free statement)" });
  }
  if (!input.hasNutritionPanel) {
    findings.push({ rule: "FSSAI_NUTRITION", severity: "WARN", message: "Nutrition information panel required per 100g/serving" });
  }
  if (input.channel === "ecomm_courier" || input.channel === "quick_commerce") {
    drafted.push({ role: "ecomm-display", text: "Display veg mark + FSSAI + MRP on e-commerce listing images" });
  }
  return { findings, drafted };
}
export function evaluateEpr(input: ComplianceInput): { findings: Finding[]; drafted: Declaration[] } {
  const findings: Finding[] = [];
  const drafted: Declaration[] = [];
  const s = input.substrate.toLowerCase();
  let cat = "paper (EPR not applicable as plastic)";
  if (/metalli[sz]ed|(^|[^a-z])met[_-]|laminate|multilayer/.test(s)) cat = "Category III - Multilayer plastic";
  else if (/pe|pp|pet|plastic|film|pouch/.test(s)) cat = "Category II - Flexible plastic";
  else if (/rigid|bottle|jar/.test(s)) cat = "Category I - Rigid plastic";
  drafted.push({ role: "recycling", text: "EPR: " + cat });
  if (cat.startsWith("Category III")) {
    findings.push({ rule: "EPR_MLAYER", severity: "WARN", message: "Multilayer plastic carries highest EPR fees; consider mono-material alternative" });
    drafted.push({ role: "recycling-alt", text: "Alternative: mono-PE or paper barrier laminate" });
  }
  return { findings, drafted };
}
export function evaluateBarcodeRules(input: ComplianceInput): { findings: Finding[]; drafted: Declaration[] } {
  const findings: Finding[] = [];
  if (!input.barcode) {
    findings.push({ rule: "GS1_MISSING", severity: "WARN", message: "No barcode on pack; retail channels require GTIN" });
    return { findings, drafted: [] };
  }
  for (const e of validateBarcodeSpec(input.barcode as never)) {
    findings.push({ rule: "GS1_SPEC", severity: "BLOCKER", message: "Barcode: " + e });
  }
  return { findings, drafted: [] };
}