// The slow parts of exports, artwork renders and AI direction sets. They run
// inline when no queue is configured, or in a BullMQ worker (jobs.ts) when
// REDIS_URL is set. Inputs are plain JSON so they can travel through Redis;
// gates run before enqueueing. Each step reports progress (D68), which the
// worker publishes on the job and the socket forwards on job:{id}.
import { randomUUID } from "node:crypto";
import { HttpException } from "@nestjs/common";
import { instantiate, toCf2, toDxf, toProofPdf, toSvg } from "@packforge/dielines";
import { PLANS } from "@packforge/collab";
import { canonicalHash } from "@packforge/shared";
import { generateDirectionSet, providerFromEnv, type ArtworkRequest, type DirectionRequest } from "@packforge/ai";
import { audit, must, spend, type Db, type RequestCtx } from "./common.ts";
import { loadDoc } from "./designs.controller.ts";
import { convertToPdfX4 } from "./prepress.ts";
import type { Storage } from "./storage.ts";

export const EXPORT_KINDS = ["SVG", "DXF", "CF2", "PROOF_PDF", "PDF_X4"] as const;
export interface ExportJob { ctx: RequestCtx; designId: string; designVersionHash: string; kind: (typeof EXPORT_KINDS)[number] }
export interface RenderJob { ctx: RequestCtx; request: ArtworkRequest }
export interface DirectionsJob { ctx: RequestCtx; request: DirectionRequest }

// Stages are milestones, not estimates: percent only moves when a step finishes.
export interface Progress { stage: string; percent: number }
export type ReportProgress = (p: Progress) => Promise<void>;
export const noProgress: ReportProgress = async () => {};

export async function runExport(db: Db, storage: Storage, j: ExportJob, progress: ReportProgress = noProgress): Promise<Record<string, unknown>> {
  const { ctx, designId: id, designVersionHash: hash, kind } = j;
  await progress({ stage: "loading", percent: 5 });
  const doc = await loadDoc(db, id, hash);
  const org = must(await db.org.findUnique({ where: { id: ctx.orgId } }), "org");
  const watermarkRequired = must(PLANS[org.planCode], "plan").watermarkExports;
  const graph = instantiate(doc.templateCode, doc.params).graph;
  const base = "packforge-" + id + "-" + hash;
  await progress({ stage: kind === "PDF_X4" ? "converting" : "rendering", percent: 20 });
  let out: { filename: string; mimeType: string; encoding: "utf8" | "base64"; content: string };
  let watermarked = false;
  let pdfx: { outputIntent: string; pressStandard: boolean } | undefined;
  if (kind === "SVG") {
    let svg = toSvg(graph);
    if (watermarkRequired && svg.includes("</svg>")) {
      svg = svg.replace("</svg>", "<text x=\"4\" y=\"8\" font-size=\"6\" fill=\"#999999\">PackForge Free plan</text></svg>");
      watermarked = true;
    }
    out = { filename: base + ".svg", mimeType: "image/svg+xml", encoding: "utf8", content: svg };
  } else if (kind === "DXF") {
    out = { filename: base + ".dxf", mimeType: "application/dxf", encoding: "utf8", content: toDxf(graph) };
  } else if (kind === "CF2") {
    out = { filename: base + ".cf2", mimeType: "application/octet-stream", encoding: "utf8", content: toCf2(graph, base) };
  } else if (kind === "PDF_X4") {
    const r = await convertToPdfX4(toProofPdf(graph, base), base);
    pdfx = { outputIntent: r.outputIntent, pressStandard: r.pressStandard };
    out = { filename: base + "-pdfx4.pdf", mimeType: "application/pdf", encoding: "base64", content: Buffer.from(r.bytes).toString("base64") };
  } else {
    out = { filename: base + "-proof.pdf", mimeType: "application/pdf", encoding: "base64", content: Buffer.from(toProofPdf(graph, base)).toString("base64") };
  }
  // Upload before the ledger transaction so a failed upload never leaves a paid
  // export without its file. A refused payment can leave an unreferenced object.
  let storageKey: string | null = null;
  if (storage.enabled) {
    await progress({ stage: "storing", percent: 70 });
    storageKey = "exports/" + ctx.orgId + "/" + randomUUID() + "/" + out.filename;
    try {
      await storage.put(storageKey, Buffer.from(out.content, out.encoding), out.mimeType);
    } catch (e) {
      throw new HttpException("export storage failed: " + (e as Error).message, 502);
    }
  }
  await progress({ stage: "saving", percent: 90 });
  const saved = await db.$transaction(async tx => {
    const row = await tx.export.create({
      data: { designId: id, orgId: ctx.orgId, designVersionHash: hash, kind, watermarked, contentHash: canonicalHash(out.content), storageKey, createdById: ctx.userId },
    });
    const entry = await spend(tx, ctx.orgId, "export", row.id);
    await audit(tx, ctx, "design.export", "Design", id, { kind, versionHash: hash, exportId: row.id });
    return { id: row.id, credits: entry.balanceAfter };
  });
  const download = storageKey ? await storage.url(storageKey, out.filename) : null;
  return {
    id: saved.id, kind, designVersionHash: hash, ...out, ...(pdfx ? { pdfx } : {}), watermarkRequired, watermarked, creditsRemaining: saved.credits,
    ...(download ? { storageKey, downloadUrl: download.url, downloadExpiresInSeconds: download.expiresInSeconds } : {}),
  };
}

export async function runRender(db: Db, j: RenderJob, progress: ReportProgress = noProgress): Promise<Record<string, unknown>> {
  const provider = providerFromEnv(process.env);
  await progress({ stage: "generating", percent: 10 });
  let svg: string;
  try {
    svg = await provider.generatePanelArtwork(j.request);
  } catch (e) {
    throw new HttpException("artwork provider " + provider.name + " failed: " + (e as Error).message, 502);
  }
  await progress({ stage: "saving", percent: 90 });
  const entry = await db.$transaction(async tx => {
    const e = await spend(tx, j.ctx.orgId, "render", "artwork:" + j.request.panelId + ":" + j.request.direction.seed);
    await audit(tx, j.ctx, "ai.artwork", "Org", j.ctx.orgId, { provider: provider.name, panelId: j.request.panelId, directionId: j.request.direction.id });
    return e;
  });
  return { provider: provider.name, panelId: j.request.panelId, svg, creditsRemaining: entry.balanceAfter };
}

export async function runDirections(db: Db, j: DirectionsJob, progress: ReportProgress = noProgress): Promise<Record<string, unknown>> {
  const provider = providerFromEnv(process.env);
  await progress({ stage: "generating", percent: 10 });
  let directions;
  try {
    directions = await generateDirectionSet(provider, j.request);
  } catch (e) {
    throw new HttpException("direction provider " + provider.name + " failed: " + (e as Error).message, 502);
  }
  await progress({ stage: "saving", percent: 90 });
  const entry = await db.$transaction(async tx => {
    const e = await spend(tx, j.ctx.orgId, "generation", "directions:" + j.request.baseSeed);
    await audit(tx, j.ctx, "ai.directions", "Org", j.ctx.orgId, { provider: provider.name, count: directions.length });
    return e;
  });
  return { provider: provider.name, directions, creditsRemaining: entry.balanceAfter };
}
