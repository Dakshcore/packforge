// Compliance review, preflight and gated exports for a design version.
import { Body, ConflictException, Controller, Get, HttpCode, HttpException, Param, Post, Res } from "@nestjs/common";
import type { Response } from "express";
import { z } from "zod";
import { instantiate, polygonArea } from "@packforge/dielines";
import { approveCompliance, evaluateCompliance, type ComplianceReport } from "@packforge/rules";
import { runPreflight } from "@packforge/preflight";
import { Ctx, Db, Z, audit, invalid, json, must, requireEditor, transition, type RequestCtx } from "./common.ts";
import { loadDesign, loadDoc } from "./designs.controller.ts";
import { prepressUrl } from "./prepress.ts";
import { Jobs } from "./jobs.ts";
import { canPay, respond } from "./jobs.controller.ts";
import { EXPORT_KINDS } from "./work.ts";

const evaluate = z.object({
  designVersionHash: z.string().optional(),
  jurisdiction: z.string().default("IN"), category: z.string().min(1), channel: z.string().min(1),
  netQuantityG: z.number().positive().optional(), fillVolumeMl: z.number().positive().optional(),
  hasNutritionPanel: z.boolean().optional(),
  barcode: z.object({ symbology: z.string(), value: z.string(), heightMm: z.number().positive(), magnification: z.number().positive() }).optional(),
});
const versionRef = z.object({ designVersionHash: z.string().optional() });
const exportReq = versionRef.extend({ kind: z.enum(EXPORT_KINDS), async: z.boolean().default(false) });

@Controller()
export class ProductionController {
  constructor(private readonly db: Db, private readonly jobs: Jobs) {}

  // Runs the rule packs and stores the report. Declarations are drafts; a human approves (Law #6).
  @Post("designs/:id/compliance")
  async evaluate(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(evaluate)) b: z.infer<typeof evaluate>): Promise<unknown> {
    requireEditor(ctx);
    const d = await loadDesign(this.db, ctx, id);
    const hash = b.designVersionHash ?? d.headVersionHash;
    const doc = await loadDoc(this.db, id, hash);
    const report = invalid(() => {
      const graph = instantiate(doc.templateCode, doc.params).graph;
      const area = new Map(graph.panels.map(p => [p.id, Math.abs(polygonArea(p.polygon))]));
      const texts = doc.panels.flatMap(pa => pa.texts.map(t => ({ id: t.id, role: t.role, text: t.text, fontSizeMm: t.fontSizeMm, panelAreaMm2: area.get(pa.panelId) ?? 0 })));
      return evaluateCompliance({
        jurisdiction: b.jurisdiction, category: b.category, channel: b.channel, texts, substrate: doc.materials.substrate,
        ...(b.netQuantityG === undefined ? {} : { netQuantityG: b.netQuantityG }),
        ...(b.fillVolumeMl === undefined ? {} : { fillVolumeMl: b.fillVolumeMl }),
        ...(b.hasNutritionPanel === undefined ? {} : { hasNutritionPanel: b.hasNutritionPanel }),
        ...(b.barcode ? { barcode: b.barcode } : {}),
      });
    });
    const row = await this.db.complianceReport.create({
      data: { designId: id, orgId: ctx.orgId, designVersionHash: hash, rulesetVersion: report.rulesetVersion, report: json(report) },
    });
    return { id: row.id, designVersionHash: hash, report };
  }

  @Get("designs/:id/compliance")
  async reports(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    return this.db.complianceReport.findMany({ where: { designId: id }, orderBy: { createdAt: "desc" } });
  }

  // Human sign-off. Refused while any BLOCKER stands; immutable once set (D30).
  @Post("compliance/:reportId/approve") @HttpCode(200)
  async approve(@Ctx() ctx: RequestCtx, @Param("reportId") reportId: string): Promise<unknown> {
    requireEditor(ctx);
    const row = must(await this.db.complianceReport.findFirst({ where: { id: reportId, orgId: ctx.orgId } }), "compliance report");
    const stored = row.report as unknown as ComplianceReport;
    const current: ComplianceReport = { ...stored, ...(row.approvedAt ? { approvedAt: row.approvedAt.toISOString(), approvedByUserId: row.approvedByUserId ?? "" } : {}) };
    const now = new Date();
    const approved = transition(() => approveCompliance(current, ctx.userId, now.toISOString()));
    return this.db.$transaction(async tx => {
      const done = await tx.complianceReport.updateMany({ where: { id: reportId, approvedAt: null }, data: { approvedAt: now, approvedByUserId: ctx.userId, report: json(approved) } });
      if (done.count !== 1) throw new ConflictException("compliance report already approved (immutable)");
      await audit(tx, ctx, "compliance.approve", "ComplianceReport", reportId, { versionHash: row.designVersionHash });
      return { id: reportId, designVersionHash: row.designVersionHash, report: approved };
    });
  }

  // Raster/PDF checks come back NOT_RUN until services/prepress exists (D32).
  @Post("designs/:id/preflight")
  async preflight(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(versionRef)) b: z.infer<typeof versionRef>): Promise<unknown> {
    requireEditor(ctx);
    const d = await loadDesign(this.db, ctx, id);
    const hash = b.designVersionHash ?? d.headVersionHash;
    const doc = await loadDoc(this.db, id, hash);
    const report = invalid(() => runPreflight(doc));
    const row = await this.db.preflightReport.create({ data: { designId: id, orgId: ctx.orgId, designVersionHash: hash, overallPass: report.overallPass, report: json(report) } });
    return { id: row.id, designVersionHash: hash, report };
  }

  @Get("designs/:id/preflight")
  async preflights(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    return this.db.preflightReport.findMany({ where: { designId: id }, orderBy: { createdAt: "desc" } });
  }

  // Export gate: approved compliance + passing preflight for this exact version.
  // PDF_X4 goes through services/prepress and is refused (501) when PREPRESS_URL
  // is not set: no metadata-only PDF/X is ever produced (B7, Law #5). The file is
  // built by runExport, inline or on the job queue (async: true answers 202 + job id).
  @Post("designs/:id/exports")
  async export(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(exportReq)) b: z.infer<typeof exportReq>, @Res({ passthrough: true }) res: Response): Promise<unknown> {
    requireEditor(ctx);
    if (b.kind === "PDF_X4" && !prepressUrl()) {
      throw new HttpException("PDF/X-4 export is unavailable: the prepress service is not configured (PREPRESS_URL). No metadata-only PDF/X is ever produced.", 501);
    }
    const d = await loadDesign(this.db, ctx, id);
    const hash = b.designVersionHash ?? d.headVersionHash;
    await loadDoc(this.db, id, hash);
    const approved = await this.db.complianceReport.findFirst({ where: { designId: id, designVersionHash: hash, approvedAt: { not: null } } });
    if (!approved) throw new ConflictException("export locked: no approved compliance report for version " + hash);
    const pre = await this.db.preflightReport.findFirst({ where: { designId: id, designVersionHash: hash }, orderBy: { createdAt: "desc" } });
    if (!pre) throw new ConflictException("export locked: preflight has not been run for version " + hash);
    if (!pre.overallPass) throw new ConflictException("export locked: latest preflight has failed BLOCKER checks");

    await canPay(this.db, ctx.orgId, "export");
    return respond(res, await this.jobs.run("export", { ctx, designId: id, designVersionHash: hash, kind: b.kind }, !b.async));
  }
}
