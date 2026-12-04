// Deterministic costing model (spec 5.8). No ML: pure arithmetic with an
// auditable breakdown. Currency INR.
import { instantiate, polygonArea, type PanelGraph } from "@packforge/dielines";
import { SUBSTRATES } from "./materials.ts";

export interface CostBreakdown {
  substrateInr: number; printingInr: number; finishingInr: number;
  dieToolingInr: number; setupAmortizedInr: number; wastageInr: number; freightInr: number; marginInr: number;
}
export interface CostTier { qty: number; unitPriceInr: number; breakdown: CostBreakdown; overTarget: boolean }
export interface CostInput {
  templateCode: string;
  params: Record<string, number>;
  substrate: string;
  gsm: number;
  colors: number;
  finishes: string[];
  qtyTiers: number[];
  targetUnitCostInr?: number;
  wastePct?: number; freightPerKgInr?: number; marginPct?: number;
}
// Printed area = sum of BODY panel areas (flaps/tabs are same sheet but
// priced via sheet utilisation factor below).
export function printedAreaMm2(g: PanelGraph): number {
  let a = 0;
  for (const p of g.panels) { if (p.role === "body" || p.role === "base" || p.role === "lid") a += Math.abs(polygonArea(p.polygon)); }
  return a;
}

const PLATE_COST_INR = 1200;
const DIE_COST_INR = 4500;
const FINISH_SETUP_INR: Record<string, number> = { foil: 2500, emboss: 3500, "spot-uv": 1800 };
const FINISH_UNIT_INR: Record<string, number> = { foil: 1.2, emboss: 1.5, "spot-uv": 0.8 };
export function estimateCost(input: CostInput): CostTier[] {
  const sub = SUBSTRATES[input.substrate];
  if (!sub) throw new Error("unknown substrate: " + input.substrate);
  const g = instantiate(input.templateCode, input.params).graph;
  const areaM2 = (printedAreaMm2(g) * 1.35) / 1e6; // 1.35 sheet-utilisation factor
  const weightKg = (areaM2 * input.gsm) / 1000;
  const waste = (input.wastePct ?? 8) / 100;
  const freight = (input.freightPerKgInr ?? 45) * weightKg;
  const finishSetup = input.finishes.reduce((n, f) => n + (FINISH_SETUP_INR[f] ?? 0), 0);
  const finishUnit = input.finishes.reduce((n, f) => n + (FINISH_UNIT_INR[f] ?? 0), 0);
  const out: CostTier[] = [];
  for (const qty of input.qtyTiers) {
    const substrateInr = weightKg * sub.pricePerKgInr * (1 + waste);
    const printingInr = input.colors * 0.35 + (input.colors * PLATE_COST_INR) / qty;
    const finishingInr = finishUnit + finishSetup / qty;
    const dieToolingInr = DIE_COST_INR / qty;
    const setupAmortizedInr = (finishSetup > 0 ? 0 : 0) + 500 / qty; // press setup baseline
    const wastageInr = substrateInr * waste;
    const subtotal = substrateInr + printingInr + finishingInr + dieToolingInr + setupAmortizedInr + freight;
    const marginInr = subtotal * ((input.marginPct ?? 0) / 100);
    const unit = Math.round((subtotal + marginInr) * 100) / 100;
    out.push({ qty, unitPriceInr: unit, overTarget: input.targetUnitCostInr !== undefined && unit > input.targetUnitCostInr,
      breakdown: { substrateInr: r2(substrateInr), printingInr: r2(printingInr), finishingInr: r2(finishingInr), dieToolingInr: r2(dieToolingInr), setupAmortizedInr: r2(setupAmortizedInr), wastageInr: r2(wastageInr), freightInr: r2(freight), marginInr: r2(marginInr) } });
  }
  return out;
}
function r2(v: number): number { return Math.round(v * 100) / 100; }