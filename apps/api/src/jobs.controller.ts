// Artwork renders, job status and export downloads. Renders and exports go
// through Jobs, which uses the BullMQ queue when REDIS_URL is set.
import { Body, Controller, Get, HttpException, NotFoundException, Param, Post, Res } from "@nestjs/common";
import type { Response } from "express";
import { z } from "zod";
import { COST_PER_ACTION } from "@packforge/collab";
import { Ctx, Db, Z, balance, must, requireEditor, type RequestCtx } from "./common.ts";
import { Jobs, type RunResult } from "./jobs.ts";
import { Storage } from "./storage.ts";

const artwork = z.object({
  direction: z.object({
    id: z.string().min(1), name: z.string().min(1), rationale: z.string(), minimalism: z.number().min(0).max(100),
    seed: z.number().int(), palette: z.array(z.string()).min(1), motif: z.enum(["typographic", "geometric", "organic", "stripe", "frame"]),
  }),
  panelId: z.string().min(1), role: z.string().min(1), widthMm: z.number().positive(), heightMm: z.number().positive(),
  productName: z.string().min(1).max(120),
  async: z.boolean().default(false),
});

// 202 + job id when the work is still queued, otherwise the result itself.
export function respond(res: Response, r: RunResult): unknown {
  if (!r.queued) return r.value;
  res.status(202);
  return { jobId: r.jobId, state: r.state, statusUrl: "/jobs/" + r.jobId };
}

// Refuse before queueing paid work the org cannot pay for; the job re-checks when it spends.
export async function canPay(db: Db, orgId: string, action: keyof typeof COST_PER_ACTION): Promise<void> {
  const have = await balance(db, orgId), need = COST_PER_ACTION[action];
  if (have < need) throw new HttpException("insufficient credits: have " + have + ", need " + need + " for " + action, 402);
}

@Controller()
export class JobsController {
  constructor(private readonly db: Db, private readonly jobs: Jobs, private readonly storage: Storage) {}

  // Panel artwork from the configured AI provider. Costs "render" credits.
  @Post("ai/artwork")
  async artwork(@Ctx() ctx: RequestCtx, @Body(new Z(artwork)) b: z.infer<typeof artwork>, @Res({ passthrough: true }) res: Response): Promise<unknown> {
    requireEditor(ctx);
    await canPay(this.db, ctx.orgId, "render");
    const { async, ...request } = b;
    return respond(res, await this.jobs.run("render", { ctx, request }, !async));
  }

  @Get("jobs/:id")
  status(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    return this.jobs.status(id, ctx.orgId);
  }

  // A fresh short-lived link to a stored export.
  @Get("exports/:id/download")
  async download(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    const row = must(await this.db.export.findFirst({ where: { id, orgId: ctx.orgId } }), "export");
    if (!row.storageKey) throw new NotFoundException("export " + id + " was not stored (S3 was not configured when it ran)");
    if (!this.storage.enabled) throw new HttpException("S3 storage is not configured (S3_BUCKET)", 503);
    return { id, ...(await this.storage.url(row.storageKey, row.storageKey.split("/").at(-1) ?? id)) };
  }
}
