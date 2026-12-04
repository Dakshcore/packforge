// Payment webhooks and checkout (B10, D67). Webhooks are public routes: the
// gateway's HMAC signature over the raw body is the authentication. Every
// verified event is recorded once; replays answer 200 with duplicate: true.
import { BadRequestException, Body, Controller, ForbiddenException, HttpCode, HttpException, Post, Req } from "@nestjs/common";
import type { RawBodyRequest } from "@nestjs/common";
import type { Request } from "express";
import { Prisma } from "@prisma/client";
import * as Sentry from "@sentry/node";
import { z } from "zod";
import { applyPayment, checkoutItem } from "@packforge/collab";
import { Ctx, Db, Public, Z, audit, grant, invalid, json, type RequestCtx, type Tx } from "./common.ts";
import {
  parseRazorpay, parseStripe, razorpayCheckout, stripeCheckout, verifyRazorpay, verifyStripe, webhookSecret,
  type ParsedWebhook, type Provider,
} from "./payments.ts";

const checkoutReq = z.object({
  provider: z.enum(["stripe", "razorpay"]), packCode: z.string().min(1).optional(), planCode: z.string().min(1).optional(),
});

@Controller()
export class PaymentsController {
  constructor(private readonly db: Db) {}

  @Public() @Post("webhooks/stripe") @HttpCode(200)
  stripe(@Req() req: RawBodyRequest<Request>): Promise<unknown> { return this.receive("stripe", req); }

  @Public() @Post("webhooks/razorpay") @HttpCode(200)
  razorpay(@Req() req: RawBodyRequest<Request>): Promise<unknown> { return this.receive("razorpay", req); }

  // Starts a payment for a credit pack or a paid plan. Credits and plan change
  // only when the gateway's signed webhook arrives, never on this call.
  @Post("billing/checkout") @HttpCode(200)
  async checkout(@Ctx() ctx: RequestCtx, @Body(new Z(checkoutReq)) b: z.infer<typeof checkoutReq>): Promise<unknown> {
    if (ctx.role !== "Owner") throw new ForbiddenException("only an Owner can buy credits or change the plan");
    const item = invalid(() => checkoutItem(b.packCode, b.planCode));
    return b.provider === "stripe" ? stripeCheckout(ctx.orgId, item) : razorpayCheckout(ctx.orgId, item);
  }

  private async receive(provider: Provider, req: RawBodyRequest<Request>): Promise<unknown> {
    const secret = webhookSecret(provider);
    if (!secret) throw new HttpException(provider + " webhooks are not configured (" + (provider === "stripe" ? "STRIPE" : "RAZORPAY") + "_WEBHOOK_SECRET)", 503);
    const raw = req.rawBody;
    if (!raw || raw.length === 0) throw new BadRequestException("empty webhook body");
    const header = String(req.headers[provider === "stripe" ? "stripe-signature" : "x-razorpay-signature"] ?? "");
    const bad = provider === "stripe" ? verifyStripe(raw, header, secret) : verifyRazorpay(raw, header, secret);
    if (bad) throw new BadRequestException("webhook signature rejected: " + bad);
    let body: Record<string, unknown>;
    try { body = JSON.parse(raw.toString("utf8")) as Record<string, unknown>; } catch { throw new BadRequestException("webhook body is not JSON"); }
    const parsed = provider === "stripe" ? parseStripe(body) : parseRazorpay(body, String(req.headers["x-razorpay-event-id"] ?? ""));
    if (!parsed.eventId) throw new BadRequestException("webhook event has no id");
    try {
      return await this.db.$transaction(tx => this.apply(tx, provider, parsed));
    } catch (e) {
      // Unique (provider, eventId) or (provider, paymentRef): this event or this payment was already applied.
      if (e instanceof Prisma.PrismaClientKnownRequestError && e.code === "P2002") return { received: true, duplicate: true, eventId: parsed.eventId };
      throw e;
    }
  }

  private async apply(tx: Tx, provider: Provider, p: ParsedWebhook): Promise<unknown> {
    const record = (outcome: "applied" | "ignored" | "rejected", orgId: string | null, paymentRef: string | null, detail: unknown) =>
      tx.webhookEvent.create({ data: { provider, eventId: p.eventId, type: p.type, orgId, paymentRef, outcome, detail: json(detail) } });
    const ev = p.event;
    if (!ev) {
      await record("ignored", null, null, { reason: p.ignored });
      return { received: true, eventId: p.eventId, outcome: "ignored", reason: p.ignored };
    }
    // A signed event we cannot apply is kept (so retries do not repeat it) and reported.
    const reject = async (reason: string): Promise<unknown> => {
      Sentry.captureMessage(provider + " webhook " + p.eventId + " rejected: " + reason, "error");
      await record("rejected", ev.orgId || null, null, { reason, event: ev });
      return { received: true, eventId: p.eventId, outcome: "rejected", reason };
    };
    if (!ev.orgId) return reject("event carries no orgId");
    await tx.$executeRaw`SELECT pg_advisory_xact_lock(hashtext(${"billing:" + ev.orgId}))`;
    const org = await tx.org.findUnique({ where: { id: ev.orgId } });
    if (!org) return reject("unknown org " + ev.orgId);
    let effect: ReturnType<typeof applyPayment>;
    try { effect = applyPayment({ planCode: org.planCode, subscriptionRef: org.subscriptionRef }, ev); } catch (e) { return reject((e as Error).message); }
    if (effect.ignored) {
      await record("ignored", org.id, null, { reason: effect.ignored });
      return { received: true, eventId: p.eventId, outcome: "ignored", reason: effect.ignored };
    }
    if (effect.planCode !== org.planCode || effect.subscriptionRef !== org.subscriptionRef) {
      await tx.org.update({
        where: { id: org.id },
        data: { planCode: effect.planCode, subscriptionRef: effect.subscriptionRef, subscriptionProvider: effect.subscriptionRef ? provider : null },
      });
    }
    const entry = effect.grant ? await grant(tx, org.id, effect.grant.reason, effect.grant.amount, effect.grant.refId) : null;
    const system: RequestCtx = { userId: "webhook:" + provider, orgId: org.id, role: "Owner", isAdmin: false };
    await audit(tx, system, "billing." + ev.kind, "Org", org.id, { eventId: p.eventId, type: p.type, planCode: effect.planCode, grant: effect.grant ?? null });
    await record("applied", org.id, effect.grant?.refId ?? null, { effect });
    return {
      received: true, eventId: p.eventId, outcome: "applied", planCode: effect.planCode,
      ...(entry ? { credited: effect.grant!.amount, credits: entry.balanceAfter } : {}),
    };
  }
}
