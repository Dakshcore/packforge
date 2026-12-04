// Stateless endpoints: template catalogue, dieline instantiation, costing,
// sustainability and AI direction sets.
import { Body, Controller, Get, HttpCode, Post } from "@nestjs/common";
import { z } from "zod";
import { REGISTRY, graphHash, instantiate, toSvg } from "@packforge/dielines";
import { SUBSTRATES, estimateCost, materialSwap, sustainabilityScore } from "@packforge/cost";
import { MockProvider, generateDirectionSet, type AiProvider } from "@packforge/ai";
import { PLANS, COST_PER_ACTION } from "@packforge/collab";
import { Ctx, Db, Public, Z, audit, invalid, requireEditor, spend, type RequestCtx } from "./common.ts";

const params = z.record(z.number().finite());
const dieline = z.object({ templateCode: z.string().min(1), params });
const cost = dieline.extend({
  substrate: z.string().min(1), gsm: z.number().positive(), colors: z.number().int().min(0).max(12),
  finishes: z.array(z.string()).default([]), qtyTiers: z.array(z.number().int().positive()).min(1),
  targetUnitCostInr: z.number().positive().optional(), wastePct: z.number().min(0).max(100).optional(),
  freightPerKgInr: z.number().min(0).optional(), marginPct: z.number().min(0).max(100).optional(),
});
const sustainability = z.object({ substrate: z.string().min(1), colors: z.number().int().min(0).max(12) });
const swap = sustainability.extend({ unitPriceInr: z.number().positive(), candidate: z.string().min(1) });
const directions = z.object({
  productName: z.string().min(1).max(120), category: z.string().min(1),
  brandPalette: z.array(z.string()).default([]), toneWords: z.array(z.string()).default([]),
  minimalism: z.number().min(0).max(100), count: z.number().int().min(6).max(10).default(6),
  baseSeed: z.number().int().default(1),
});

// Only the deterministic mock exists today (D24). Real adapters plug in here.
function aiProvider(): AiProvider {
  const name = process.env.AI_PROVIDER ?? "mock";
  if (name !== "mock") throw new Error("AI_PROVIDER " + name + " is not implemented");
  return new MockProvider();
}

@Controller()
export class CatalogController {
  constructor(private readonly db: Db) {}

  @Public() @Get("health")
  async health(): Promise<{ status: string; db: string }> {
    await this.db.$queryRaw`SELECT 1`;
    return { status: "ok", db: "ok" };
  }

  @Public() @Get("templates")
  templates(): unknown {
    return Object.values(REGISTRY).map(t => ({ code: t.code, family: t.family, name: t.name, required: t.required }));
  }

  @Public() @Get("substrates")
  substrates(): unknown { return SUBSTRATES; }

  @Public() @Get("plans")
  plans(): unknown { return { plans: PLANS, creditCostPerAction: COST_PER_ACTION }; }

  @Post("dielines/instantiate") @HttpCode(200)
  instantiate(@Body(new Z(dieline)) b: z.infer<typeof dieline>): unknown {
    const inst = invalid(() => instantiate(b.templateCode, b.params));
    return { graph: inst.graph, issues: inst.issues, graphHash: graphHash(inst.graph) };
  }

  // Structure-only preview. Factory files (DXF/CF2/PDF) go through the gated design export.
  @Post("dielines/preview-svg") @HttpCode(200)
  previewSvg(@Body(new Z(dieline)) b: z.infer<typeof dieline>): unknown {
    const inst = invalid(() => instantiate(b.templateCode, b.params));
    return { svg: toSvg(inst.graph), issues: inst.issues };
  }

  @Post("cost/estimate") @HttpCode(200)
  estimate(@Body(new Z(cost)) b: z.infer<typeof cost>): unknown {
    return { currency: "INR", tiers: invalid(() => estimateCost(b)) };
  }

  @Post("cost/sustainability") @HttpCode(200)
  sustainability(@Body(new Z(sustainability)) b: z.infer<typeof sustainability>): unknown {
    return invalid(() => sustainabilityScore(b.substrate, b.colors));
  }

  @Post("cost/material-swap") @HttpCode(200)
  swap(@Body(new Z(swap)) b: z.infer<typeof swap>): unknown {
    return invalid(() => {
      if (!SUBSTRATES[b.substrate] || !SUBSTRATES[b.candidate]) throw new Error("unknown substrate");
      return materialSwap({ substrate: b.substrate, unitPriceInr: b.unitPriceInr, colors: b.colors }, b.candidate);
    });
  }

  // Costs "generation" credits; refused with 402 when the org cannot pay.
  @Post("ai/directions") @HttpCode(200)
  async directions(@Ctx() ctx: RequestCtx, @Body(new Z(directions)) b: z.infer<typeof directions>): Promise<unknown> {
    requireEditor(ctx);
    const provider = aiProvider();
    const set = await generateDirectionSet(provider, b);
    const entry = await this.db.$transaction(async tx => {
      const e = await spend(tx, ctx.orgId, "generation", "directions:" + b.baseSeed);
      await audit(tx, ctx, "ai.directions", "Org", ctx.orgId, { provider: provider.name, count: set.length });
      return e;
    });
    return { provider: provider.name, directions: set, creditsRemaining: entry.balanceAfter };
  }
}
