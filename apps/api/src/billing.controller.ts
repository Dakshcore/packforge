// Credits ledger, funnel analytics and the audit log for the caller's org.
// Payments arrive through payments.controller.ts (Stripe, Razorpay webhooks);
// a platform admin can still grant credits by hand.
import { Body, Controller, Get, HttpCode, Param, Post } from "@nestjs/common";
import { z } from "zod";
import { COST_PER_ACTION, CREDIT_PACKS, PLANS, conversionRates } from "@packforge/collab";
import { Ctx, Db, Z, audit, balance, grant, must, requireAdmin, type RequestCtx } from "./common.ts";

const grantReq = z.object({ amount: z.number().int().positive().max(1_000_000), reason: z.enum(["subscription_grant", "purchase"]).default("purchase") });

@Controller()
export class BillingController {
  constructor(private readonly db: Db) {}

  // Who the API thinks the caller is. The web app reads the role from here.
  @Get("me")
  me(@Ctx() ctx: RequestCtx): RequestCtx { return ctx; }

  @Get("billing")
  async summary(@Ctx() ctx: RequestCtx): Promise<unknown> {
    const org = must(await this.db.org.findUnique({ where: { id: ctx.orgId } }), "org");
    return {
      orgId: org.id, planCode: org.planCode, plan: PLANS[org.planCode] ?? null, subscriptionProvider: org.subscriptionProvider,
      credits: await balance(this.db, ctx.orgId), creditCostPerAction: COST_PER_ACTION, creditPacks: Object.values(CREDIT_PACKS),
    };
  }

  @Get("billing/ledger")
  async ledger(@Ctx() ctx: RequestCtx): Promise<unknown> {
    const rows = await this.db.ledgerEntry.findMany({ where: { orgId: ctx.orgId }, orderBy: { seq: "asc" } });
    return rows.map(r => ({ id: r.id, reason: r.reason, debit: r.debit, credit: r.credit, balanceAfter: r.balanceAfter, refId: r.refId, createdAt: r.createdAt }));
  }

  @Post("admin/orgs/:orgId/credits") @HttpCode(200)
  async grant(@Ctx() ctx: RequestCtx, @Param("orgId") orgId: string, @Body(new Z(grantReq)) b: z.infer<typeof grantReq>): Promise<unknown> {
    requireAdmin(ctx);
    must(await this.db.org.findUnique({ where: { id: orgId } }), "org");
    return this.db.$transaction(async tx => {
      const entry = await grant(tx, orgId, b.reason, b.amount);
      await audit(tx, ctx, "credits.grant", "Org", orgId, { amount: b.amount, reason: b.reason });
      return { orgId, credits: entry.balanceAfter };
    });
  }

  @Get("analytics/funnel")
  async funnel(@Ctx() ctx: RequestCtx): Promise<unknown> {
    const where = { orgId: ctx.orgId };
    const [projects, designs, exports, rfqs, quotes, orders] = await Promise.all([
      this.db.project.count({ where }), this.db.design.count({ where }), this.db.export.count({ where }),
      this.db.rfq.count({ where }), this.db.quote.count({ where: { rfq: where } }), this.db.productionOrder.count({ where }),
    ]);
    const counts = { projects, designs, exports, rfqs, quotes, orders };
    return { counts, conversion: conversionRates(counts) };
  }

  @Get("audit")
  async audit(@Ctx() ctx: RequestCtx): Promise<unknown> {
    return this.db.auditEvent.findMany({ where: { orgId: ctx.orgId }, orderBy: { seq: "desc" }, take: 200 });
  }
}
