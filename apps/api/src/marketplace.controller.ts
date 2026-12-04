// Factory onboarding and verification, matching, and the RFQ -> quote ->
// sample -> production order flow. State rules live in packages/marketplace;
// illegal transitions surface as 409 (D37).
import { Body, Controller, ForbiddenException, Get, HttpCode, HttpException, Param, Post } from "@nestjs/common";
import { z } from "zod";
import {
  MILESTONE_ORDER, adminVerify, advanceMilestone, awardQuote, deliverSample, explainMatch, fundEscrow, inviteFactories,
  matchFactories, releaseEscrow, requestSample, shipSample, submitQuote, validateRegistration,
  type Factory, type ProductionOrder, type Quote, type Rfq, type SampleOrder,
} from "@packforge/marketplace";
import { commissionInr } from "@packforge/collab";
import type { Factory as FactoryRow, ProductionOrder as OrderRow, Quote as QuoteRow, Rfq as RfqRow, SampleOrder as SampleRow } from "@prisma/client";
import { Ctx, Db, Z, audit, invalid, json, must, requireAdmin, requireEditor, transition, type RequestCtx, type Tx } from "./common.ts";
import { loadDesign, loadDoc } from "./designs.controller.ts";
import { registryLookup } from "./registry.ts";

const PROCESSES = ["offset", "digital", "flexo", "gravure", "screen", "corrugation"] as const;
const onboard = z.object({
  legalName: z.string().min(1), gstin: z.string(), udyamReg: z.string(),
  location: z.object({ lat: z.number().min(-90).max(90), lng: z.number().min(-180).max(180), city: z.string().min(1), state: z.string().min(1) }),
  processes: z.array(z.enum(PROCESSES)).min(1), substrates: z.array(z.string()).min(1),
  maxSheetSizeMm: z.object({ w: z.number().positive(), h: z.number().positive() }),
  minQty: z.number().int().positive(), certifications: z.array(z.string()).default([]), finishes: z.array(z.string()).default([]),
  leadTimeDays: z.number().int().positive(), capacityPerMonth: z.number().int().positive(),
  dielineFamilies: z.array(z.string()).min(1), description: z.string().optional(),
});
const verify = z.object({ docsChecked: z.boolean() });
const match = z.object({
  process: z.enum(PROCESSES), substrate: z.string().min(1), sheetW: z.number().positive(), sheetH: z.number().positive(),
  qty: z.number().int().positive(), finishes: z.array(z.string()).default([]), certificationsRequired: z.array(z.string()).default([]),
  dielineFamily: z.string().min(1),
  near: z.object({ lat: z.number(), lng: z.number(), radiusKm: z.number().positive() }).optional(),
});
const newRfq = z.object({
  designId: z.string().min(1), designVersionHash: z.string().optional(), qty: z.number().int().positive(),
  targetUnitPriceInr: z.number().positive().optional(), deadlineIso: z.string().min(1), questions: z.array(z.string()).default([]),
});
const invite = z.object({ factoryIds: z.array(z.string().min(1)) });
const newQuote = z.object({
  factoryId: z.string().min(1), unitPriceInr: z.number(), toolingCostInr: z.number().min(0), leadTimeDays: z.number().int().positive(),
  sampleCostInr: z.number().min(0), terms: z.string().default(""),
});
const sampleReq = z.object({ address: z.string() });
const ship = z.object({ trackingCode: z.string().min(1) });
const milestone = z.object({ milestone: z.enum(MILESTONE_ORDER) });

const toFactory = (r: FactoryRow): Factory => ({
  id: r.id, legalName: r.legalName, gstin: r.gstin, udyamReg: r.udyamReg,
  location: { lat: r.lat, lng: r.lng, city: r.city, state: r.state },
  processes: r.processes as Factory["processes"], substrates: r.substrates, maxSheetSizeMm: { w: r.maxSheetW, h: r.maxSheetH },
  minQty: r.minQty, certifications: r.certifications, finishes: r.finishes, leadTimeDays: r.leadTimeDays, rating: r.rating,
  capacityPerMonth: r.capacityPerMonth, dielineFamilies: r.dielineFamilies, onboardingSource: r.onboardingSource as Factory["onboardingSource"],
  status: r.status as Factory["status"], ...(r.description ? { description: r.description } : {}),
});
const toRfq = (r: RfqRow): Rfq => ({
  id: r.id, designVersionHash: r.designVersionHash, qty: r.qty, deadlineIso: r.deadlineIso, questions: r.questions,
  invitedFactoryIds: r.invitedFactoryIds, status: r.status as Rfq["status"],
  ...(r.targetUnitPriceInr === null ? {} : { targetUnitPriceInr: r.targetUnitPriceInr }),
});
const toQuote = (r: QuoteRow): Quote => ({
  id: r.id, rfqId: r.rfqId, factoryId: r.factoryId, unitPriceInr: r.unitPriceInr, toolingCostInr: r.toolingCostInr,
  leadTimeDays: r.leadTimeDays, sampleCostInr: r.sampleCostInr, terms: r.terms, status: r.status as Quote["status"],
});
const toOrder = (r: OrderRow): ProductionOrder => ({
  id: r.id, quoteId: r.quoteId, designVersionHash: r.designVersionHash, qty: r.qty,
  escrowStatus: r.escrowStatus as ProductionOrder["escrowStatus"], milestonesCompleted: r.milestonesCompleted as ProductionOrder["milestonesCompleted"],
});
const toSample = (r: SampleRow): SampleOrder => ({
  id: r.id, quoteId: r.quoteId, address: r.address, status: r.status as SampleOrder["status"],
  ...(r.trackingCode ? { trackingCode: r.trackingCode } : {}),
});
const lock = (tx: Tx, key: string): Promise<number> => tx.$executeRaw`SELECT pg_advisory_xact_lock(hashtext(${key}))`;

@Controller()
export class MarketplaceController {
  constructor(private readonly db: Db) {}

  private async ownsFactory(db: Tx, ctx: RequestCtx, factoryId: string): Promise<FactoryRow> {
    const f = must(await db.factory.findUnique({ where: { id: factoryId } }), "factory");
    if (f.orgId !== ctx.orgId) throw new ForbiddenException("this factory belongs to another org");
    return f;
  }

  // Self-onboarding. Format checks only; the factory stays "pending" until an admin verifies it.
  @Post("factories")
  async onboard(@Ctx() ctx: RequestCtx, @Body(new Z(onboard)) b: z.infer<typeof onboard>): Promise<unknown> {
    requireEditor(ctx);
    const errs = validateRegistration(b);
    if (errs.length > 0) throw new HttpException({ message: "registration format invalid", issues: errs }, 422);
    if (await this.db.factory.findUnique({ where: { gstin: b.gstin } })) throw new HttpException("a factory with this GSTIN is already registered", 409);
    const row = await this.db.factory.create({
      data: {
        orgId: ctx.orgId, legalName: b.legalName, gstin: b.gstin, udyamReg: b.udyamReg,
        lat: b.location.lat, lng: b.location.lng, city: b.location.city, state: b.location.state,
        processes: b.processes, substrates: b.substrates, maxSheetW: b.maxSheetSizeMm.w, maxSheetH: b.maxSheetSizeMm.h,
        minQty: b.minQty, certifications: b.certifications, finishes: b.finishes, leadTimeDays: b.leadTimeDays,
        capacityPerMonth: b.capacityPerMonth, dielineFamilies: b.dielineFamilies, onboardingSource: "self",
        description: b.description ?? null,
      },
    });
    return toFactory(row);
  }

  // Buyers see verified factories; an org also sees its own; admins see all.
  @Get("factories")
  async list(@Ctx() ctx: RequestCtx): Promise<unknown> {
    const rows = await this.db.factory.findMany({
      where: ctx.isAdmin ? {} : { OR: [{ status: "verified" }, { orgId: ctx.orgId }] }, orderBy: { createdAt: "asc" },
    });
    return rows.map(toFactory);
  }

  // Admin console action. BOTH gates must hold (B8): a confirmed live registry
  // lookup and the admin's document check. Without a lookup provider this refuses.
  @Post("admin/factories/:id/verify") @HttpCode(200)
  async verify(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(verify)) b: z.infer<typeof verify>): Promise<unknown> {
    requireAdmin(ctx);
    const row = must(await this.db.factory.findUnique({ where: { id } }), "factory");
    const result = await registryLookup().lookup(row);
    if (result.state === "NOT_RUN") throw new HttpException({ message: "cannot verify: " + result.detail, registryLookup: result }, 503);
    if (result.state === "MISMATCH") throw new HttpException({ message: "cannot verify: registry mismatch", registryLookup: result }, 409);
    const verified = transition(() => adminVerify(toFactory(row), ctx.userId, b.docsChecked));
    return this.db.$transaction(async tx => {
      const saved = await tx.factory.update({ where: { id }, data: { status: verified.status, registryLookup: json(result), verifiedByAdminId: ctx.userId, verifiedAt: new Date() } });
      await audit(tx, ctx, "factory.verify", "Factory", id, { registryLookup: result });
      return { factory: toFactory(saved), registryLookup: result };
    });
  }

  // Linear haversine scan over verified factories (D34); PostGIS can replace it later.
  @Post("match") @HttpCode(200)
  async match(@Body(new Z(match)) b: z.infer<typeof match>): Promise<unknown> {
    const rows = await this.db.factory.findMany({ where: { status: "verified" } });
    const { near, ...rest } = b;
    return matchFactories({ ...rest, ...(near ? { near } : {}) }, rows.map(toFactory)).map(m => ({ ...m, explanation: explainMatch(m) }));
  }

  // The RFQ pins an existing design version hash (Law #7).
  @Post("rfqs")
  async createRfq(@Ctx() ctx: RequestCtx, @Body(new Z(newRfq)) b: z.infer<typeof newRfq>): Promise<unknown> {
    requireEditor(ctx);
    const d = await loadDesign(this.db, ctx, b.designId);
    const hash = b.designVersionHash ?? d.headVersionHash;
    await loadDoc(this.db, d.id, hash);
    const row = await this.db.rfq.create({
      data: { orgId: ctx.orgId, designId: d.id, designVersionHash: hash, qty: b.qty, targetUnitPriceInr: b.targetUnitPriceInr ?? null, deadlineIso: b.deadlineIso, questions: b.questions },
    });
    return toRfq(row);
  }

  @Get("rfqs")
  async rfqs(@Ctx() ctx: RequestCtx): Promise<unknown> {
    return (await this.db.rfq.findMany({ where: { orgId: ctx.orgId }, orderBy: { createdAt: "desc" } })).map(toRfq);
  }

  // Visible to the buyer org and to orgs that own an invited factory.
  @Get("rfqs/:id")
  async rfq(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    const row = must(await this.db.rfq.findUnique({ where: { id }, include: { quotes: true } }), "rfq");
    const mine = await this.db.factory.findMany({ where: { orgId: ctx.orgId, id: { in: row.invitedFactoryIds } }, select: { id: true } });
    if (row.orgId !== ctx.orgId && mine.length === 0) throw new HttpException("rfq not found", 404);
    const ids = new Set(mine.map(f => f.id));
    const quotes = row.quotes.filter(q => row.orgId === ctx.orgId || ids.has(q.factoryId)).map(toQuote);
    return { ...toRfq(row), quotes };
  }

  @Post("rfqs/:id/invite") @HttpCode(200)
  async invite(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(invite)) b: z.infer<typeof invite>): Promise<unknown> {
    requireEditor(ctx);
    return this.db.$transaction(async tx => {
      await lock(tx, "rfq:" + id);
      const row = must(await tx.rfq.findFirst({ where: { id, orgId: ctx.orgId } }), "rfq");
      const found = await tx.factory.findMany({ where: { id: { in: b.factoryIds }, status: "verified" }, select: { id: true } });
      const missing = b.factoryIds.filter(f => !found.some(x => x.id === f));
      if (missing.length > 0) throw new HttpException("not verified factories: " + missing.join(", "), 422);
      const next = transition(() => inviteFactories(toRfq(row), b.factoryIds));
      return toRfq(await tx.rfq.update({ where: { id }, data: { invitedFactoryIds: next.invitedFactoryIds, status: next.status } }));
    });
  }

  // Submitted by the org that owns the invited factory.
  @Post("rfqs/:id/quotes")
  async quote(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(newQuote)) b: z.infer<typeof newQuote>): Promise<unknown> {
    requireEditor(ctx);
    return this.db.$transaction(async tx => {
      await lock(tx, "rfq:" + id);
      const row = must(await tx.rfq.findUnique({ where: { id } }), "rfq");
      await this.ownsFactory(tx, ctx, b.factoryId);
      if (await tx.quote.findUnique({ where: { rfqId_factoryId: { rfqId: id, factoryId: b.factoryId } } })) throw new HttpException("this factory already quoted on the rfq", 409);
      const q = transition(() => submitQuote(toRfq(row), { id: "new", rfqId: id, ...b }));
      const saved = await tx.quote.create({
        data: { rfqId: id, factoryId: q.factoryId, unitPriceInr: q.unitPriceInr, toolingCostInr: q.toolingCostInr, leadTimeDays: q.leadTimeDays, sampleCostInr: q.sampleCostInr, terms: q.terms, status: q.status },
      });
      await tx.rfq.update({ where: { id }, data: { status: "quoting" } });
      return toQuote(saved);
    });
  }

  // Award creates the production order with the RFQ's pinned version hash and
  // records the marketplace commission owed by the factory (D42).
  @Post("quotes/:id/award")
  async award(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    requireEditor(ctx);
    return this.db.$transaction(async tx => {
      const q0 = must(await tx.quote.findUnique({ where: { id } }), "quote");
      await lock(tx, "rfq:" + q0.rfqId);
      const rfqRow = must(await tx.rfq.findFirst({ where: { id: q0.rfqId, orgId: ctx.orgId } }), "quote");
      const quoteRow = must(await tx.quote.findUnique({ where: { id } }), "quote");
      const { rfq, order } = transition(() => {
        if (rfqRow.status === "awarded" || rfqRow.status === "closed") throw new Error("rfq already " + rfqRow.status);
        return awardQuote(toRfq(rfqRow), toQuote(quoteRow));
      });
      await tx.rfq.update({ where: { id: rfqRow.id }, data: { status: rfq.status } });
      await tx.quote.updateMany({ where: { rfqId: rfqRow.id, status: "submitted", id: { not: id } }, data: { status: "rejected" } });
      await tx.quote.update({ where: { id }, data: { status: "accepted" } });
      const commission = commissionInr(quoteRow.unitPriceInr, order.qty);
      const saved = await tx.productionOrder.create({
        data: { quoteId: id, orgId: ctx.orgId, factoryId: quoteRow.factoryId, designVersionHash: order.designVersionHash, qty: order.qty, escrowStatus: order.escrowStatus, milestonesCompleted: [], commissionInr: commission },
      });
      await audit(tx, ctx, "quote.award", "ProductionOrder", saved.id, { quoteId: id, designVersionHash: order.designVersionHash, commissionInr: commission });
      return { rfq: { ...rfq, id: rfqRow.id }, order: { ...toOrder(saved), commissionInr: commission } };
    });
  }

  @Post("quotes/:id/sample")
  async sample(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(sampleReq)) b: z.infer<typeof sampleReq>): Promise<unknown> {
    requireEditor(ctx);
    const q = must(await this.db.quote.findUnique({ where: { id }, include: { rfq: true } }), "quote");
    if (q.rfq.orgId !== ctx.orgId) throw new HttpException("quote not found", 404);
    if (await this.db.sampleOrder.findUnique({ where: { quoteId: id } })) throw new HttpException("sample already requested for this quote", 409);
    const s = transition(() => requestSample(toQuote(q), b.address));
    return toSample(await this.db.sampleOrder.create({ data: { quoteId: id, address: s.address, status: s.status } }));
  }

  @Post("samples/:id/ship") @HttpCode(200)
  async ship(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(ship)) b: z.infer<typeof ship>): Promise<unknown> {
    requireEditor(ctx);
    return this.db.$transaction(async tx => {
      await lock(tx, "sample:" + id);
      const row = must(await tx.sampleOrder.findUnique({ where: { id } }), "sample");
      const q = must(await tx.quote.findUnique({ where: { id: row.quoteId } }), "quote");
      await this.ownsFactory(tx, ctx, q.factoryId);
      const next = transition(() => shipSample(toSample(row), b.trackingCode));
      return toSample(await tx.sampleOrder.update({ where: { id }, data: { status: next.status, trackingCode: b.trackingCode } }));
    });
  }

  @Post("samples/:id/deliver") @HttpCode(200)
  async deliver(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    requireEditor(ctx);
    return this.db.$transaction(async tx => {
      await lock(tx, "sample:" + id);
      const row = must(await tx.sampleOrder.findUnique({ where: { id } }), "sample");
      const q = must(await tx.quote.findUnique({ where: { id: row.quoteId }, include: { rfq: true } }), "quote");
      if (q.rfq.orgId !== ctx.orgId) throw new HttpException("sample not found", 404);
      const next = transition(() => deliverSample(toSample(row)));
      return toSample(await tx.sampleOrder.update({ where: { id }, data: { status: next.status } }));
    });
  }

  @Get("orders/:id")
  async order(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    const row = must(await this.db.productionOrder.findUnique({ where: { id } }), "order");
    const factory = await this.db.factory.findUnique({ where: { id: row.factoryId } });
    if (row.orgId !== ctx.orgId && factory?.orgId !== ctx.orgId) throw new HttpException("order not found", 404);
    return { ...toOrder(row), factoryId: row.factoryId, commissionInr: row.commissionInr };
  }

  // Changes an order under a lock so concurrent requests cannot skip a state.
  private change(ctx: RequestCtx, id: string, side: "buyer" | "factory", action: string, fn: (o: ProductionOrder) => ProductionOrder): Promise<unknown> {
    requireEditor(ctx);
    return this.db.$transaction(async tx => {
      await lock(tx, "order:" + id);
      const row = must(await tx.productionOrder.findUnique({ where: { id } }), "order");
      if (side === "buyer") { if (row.orgId !== ctx.orgId) throw new HttpException("order not found", 404); }
      else await this.ownsFactory(tx, ctx, row.factoryId);
      const next = transition(() => fn(toOrder(row)));
      const saved = await tx.productionOrder.update({ where: { id }, data: { escrowStatus: next.escrowStatus, milestonesCompleted: next.milestonesCompleted } });
      await audit(tx, ctx, action, "ProductionOrder", id, { escrowStatus: next.escrowStatus, milestones: next.milestonesCompleted });
      return toOrder(saved);
    });
  }

  // Escrow is a state flag only: no payment gateway is connected.
  @Post("orders/:id/escrow/fund") @HttpCode(200)
  fund(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    return this.change(ctx, id, "buyer", "order.escrow.fund", fundEscrow);
  }

  @Post("orders/:id/milestones") @HttpCode(200)
  milestone(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(milestone)) b: z.infer<typeof milestone>): Promise<unknown> {
    return this.change(ctx, id, "factory", "order.milestone", o => advanceMilestone(o, b.milestone));
  }

  @Post("orders/:id/escrow/release") @HttpCode(200)
  release(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    return this.change(ctx, id, "buyer", "order.escrow.release", releaseEscrow);
  }
}
