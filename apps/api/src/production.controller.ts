// Compliance review, preflight and gated exports for a design version.
import { Body, ConflictException, Controller, Get, HttpCode, HttpException, Param, Post } from "@nestjs/common";
import { z } from "zod";
import { instantiate, polygonArea, toCf2, toDxf, toProofPdf, toSvg } from "@packforge/dielines";
import { approveCompliance, evaluateCompliance, type ComplianceReport } from "@packforge/rules";
import { runPreflight } from "@packforge/preflight";
import { PLANS } from "@packforge/collab";
import { canonicalHash } from "@packforge/shared";
import { Ctx, Db, Z, audit, invalid, json, must, requireEditor, spend, transition, type RequestCtx } from "./common.ts";
import { loadDesign, loadDoc } from "./designs.controller.ts";
import { convertToPdfX4, prepressUrl } from "./prepress.ts";

const evaluate = z.object({
  designVersionHash: z.string().optional(),
  jurisdiction: z.string().default("IN"), category: z.string().min(1), channel: z.string().min(1),
  netQuantityG: z.number().positive().optional(), fillVolumeMl: z.number().positive().optional(),
  hasNutritionPanel: z.boolean().optional(),
  barcode: z.object({ symbology: z.string(), value: z.string(), heightMm: z.number().positive(), magnification: z.number().positive() }).optional(),
});
const versionRef = z.object({ designVersionHash: z.string().optional() });
const EXPORT_KINDS = ["SVG", "DXF", "CF2", "PROOF_PDF", "PDF_X4"] as const;
const exportReq = versionRef.extend({ kind: z.enum(EXPORT_KINDS) });

@Controller()
export class ProductionController {
  constructor(private readonly db: Db) {}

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
  // is not set: no metadata-only PDF/X is ever produced (B7, Law #5).
  @Post("designs/:id/exports")
  async export(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(exportReq)) b: z.infer<typeof exportReq>): Promise<unknown> {
    requireEditor(ctx);
    if (b.kind === "PDF_X4" && !prepressUrl()) {
      throw new HttpException("PDF/X-4 export is unavailable: the prepress service is not configured (PREPRESS_URL). No metadata-only PDF/X is ever produced.", 501);
    }
    const d = await loadDesign(this.db, ctx, id);
    const hash = b.designVersionHash ?? d.headVersionHash;
    const doc = await loadDoc(this.db, id, hash);
    const approved = await this.db.complianceReport.findFirst({ where: { designId: id, designVersionHash: hash, approvedAt: { not: null } } });
    if (!approved) throw new ConflictException("export locked: no approved compliance report for version " + hash);
    const pre = await this.db.preflightReport.findFirst({ where: { designId: id, designVersionHash: hash }, orderBy: { createdAt: "desc" } });
    if (!pre) throw new ConflictException("export locked: preflight has not been run for version " + hash);
    if (!pre.overallPass) throw new ConflictException("export locked: latest preflight has failed BLOCKER checks");

    const org = must(await this.db.org.findUnique({ where: { id: ctx.orgId } }), "org");
    const watermarkRequired = must(PLANS[org.planCode], "plan").watermarkExports;
    const graph = instantiate(doc.templateCode, doc.params).graph;
    const base = "packforge-" + id + "-" + hash;
    let out: { filename: string; mimeType: string; encoding: "utf8" | "base64"; content: string };
    let watermarked = false;
    let pdfx: { outputIntent: string; pressStandard: boolean } | undefined;
    if (b.kind === "SVG") {
      let svg = toSvg(graph);
      if (watermarkRequired && svg.includes("</svg>")) {
        svg = svg.replace("</svg>", "<text x=\"4\" y=\"8\" font-size=\"6\" fill=\"#999999\">PackForge Free plan</text></svg>");
        watermarked = true;
      }
      out = { filename: base + ".svg", mimeType: "image/svg+xml", encoding: "utf8", content: svg };
    } else if (b.kind === "DXF") {
      out = { filename: base + ".dxf", mimeType: "application/dxf", encoding: "utf8", content: toDxf(graph) };
    } else if (b.kind === "CF2") {
      out = { filename: base + ".cf2", mimeType: "application/octet-stream", encoding: "utf8", content: toCf2(graph, base) };
    } else if (b.kind === "PDF_X4") {
      const r = await convertToPdfX4(toProofPdf(graph, base), base);
      pdfx = { outputIntent: r.outputIntent, pressStandard: r.pressStandard };
      out = { filename: base + "-pdfx4.pdf", mimeType: "application/pdf", encoding: "base64", content: Buffer.from(r.bytes).toString("base64") };
    } else {
      out = { filename: base + "-proof.pdf", mimeType: "application/pdf", encoding: "base64", content: Buffer.from(toProofPdf(graph, base)).toString("base64") };
    }
    return this.db.$transaction(async tx => {
      const row = await tx.export.create({
        data: { designId: id, orgId: ctx.orgId, designVersionHash: hash, kind: b.kind, watermarked, contentHash: canonicalHash(out.content), createdById: ctx.userId },
      });
      const entry = await spend(tx, ctx.orgId, "export", row.id);
      await audit(tx, ctx, "design.export", "Design", id, { kind: b.kind, versionHash: hash, exportId: row.id });
      return { id: row.id, kind: b.kind, designVersionHash: hash, ...out, ...(pdfx ? { pdfx } : {}), watermarkRequired, watermarked, creditsRemaining: entry.balanceAfter };
    });
  }
}
