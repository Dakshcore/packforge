// Brief schema (spec 5.1). LLM output MUST validate against this before
// entering the pipeline: structured JSON only, never free text.
import type { JsonSchemaNode } from "./validator.ts";
import { validateAgainstSchema, type ValidationIssue } from "./validator.ts";
import { PRODUCT_CATEGORIES, STORAGE_CONDITIONS, SALES_CHANNELS, type Brief } from "../types.ts";

export const BRIEF_SCHEMA: JsonSchemaNode = {
  type: "object",
  required: ["productName", "category", "fragile", "storage", "channel", "quantityTiers", "style", "clarifications"],
  additionalProperties: false,
  properties: {
    productName: { type: "string", minLength: 1, maxLength: 120 },
    category: { type: "string", enum: [...PRODUCT_CATEGORIES] },
    dimensions: {
      type: "object", required: ["lMm", "wMm", "hMm"], additionalProperties: false,
      properties: {
        lMm: { type: "number", minimum: 5, maximum: 3000 },
        wMm: { type: "number", minimum: 5, maximum: 3000 },
        hMm: { type: "number", minimum: 5, maximum: 3000 },
      },
    },
    fillVolumeMl: { type: "number", minimum: 1, maximum: 50000 },
    weightG: { type: "number", minimum: 0, maximum: 100000 },
    fragile: { type: "boolean" },
    storage: { type: "string", enum: [...STORAGE_CONDITIONS] },
    channel: { type: "string", enum: [...SALES_CHANNELS] },
    targetUnitCostInr: { type: "number", minimum: 1 },
    quantityTiers: { type: "array", minItems: 1, items: { type: "number", minimum: 1 } },
    launchDate: { type: "string" },
    style: {
      type: "object", required: ["minimalism", "moodChips", "styleTransferOnly"], additionalProperties: false,
      properties: {
        minimalism: { type: "number", minimum: 0, maximum: 100 },
        moodChips: { type: "array", items: { type: "string" } },
        referenceImageAssetId: { type: "string" },
        styleTransferOnly: { type: "boolean" },
      },
    },
    brandKitId: { type: "string" },
    freeText: { type: "string", maxLength: 4000 },
    clarifications: { type: "array", items: { type: "object" } },
  },
};

export function validateBrief(data: unknown): { ok: true; value: Brief } | { ok: false; errors: ValidationIssue[] } {
  const issues = validateAgainstSchema(data, BRIEF_SCHEMA);
  return issues.length === 0 ? { ok: true, value: data as Brief } : { ok: false, errors: issues };
}

// Deterministic conflict detector feeding the LLM clarifier (max 3 questions).
export function detectBriefConflicts(brief: Brief): string[] {
  const out: string[] = [];
  const d = brief.dimensions;
  if (d && brief.fillVolumeMl !== undefined) {
    const boxVolMl = (d.lMm * d.wMm * d.hMm) / 1000;
    if (brief.fillVolumeMl > boxVolMl * 0.9) {
      out.push("Fill volume " + brief.fillVolumeMl + " ml exceeds ~90% of box inner volume " + Math.round(boxVolMl) + " ml - confirm dimensions or fill volume.");
    }
  }
  if (brief.channel === "retail_shelf" && brief.targetUnitCostInr !== undefined && brief.targetUnitCostInr < 3) {
    out.push("Target unit cost below Rs.3 is unusual for retail-shelf packaging - confirm cost target or consider flexible formats.");
  }
  if (brief.style.minimalism > 70 && brief.category === "cosmetic" && brief.channel === "retail_shelf") {
    out.push("Minimalist cosmetic retail packs often need a foil/tactile accent to avoid shelf washout - keep maximalist accents?");
  }
  return out.slice(0, 3);
}
