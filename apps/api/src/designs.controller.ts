// Projects, designs and their append-only version history, plus the review
// trail (comments, approvals) that hangs off a design version.
import { Body, ConflictException, Controller, Get, HttpException, Param, Post, Query } from "@nestjs/common";
import { z } from "zod";
import { instantiate } from "@packforge/dielines";
import { bumpVersion, createDesignDocument, stampHash, validateAgainstSchema, BRIEF_SCHEMA, type DesignDocument } from "@packforge/shared";
import { SUBSTRATES } from "@packforge/cost";
import {
  PLANS, diffDocuments, latestDecision, postComment, recordApproval, reorderFromSnapshot, resolveComment,
  type ApprovalEvent, type Comment,
} from "@packforge/collab";
import { Ctx, Db, Z, audit, invalid, json, must, requireEditor, transition, type RequestCtx, type Tx } from "./common.ts";

const TEXT_ROLES = ["brand", "product-name", "variant", "net-quantity", "mrp", "ingredients", "allergens", "fssai-license",
  "veg-mark", "nonveg-mark", "manufacturer", "consumer-care", "country-of-origin", "barcode-human", "recycling", "marketing", "other"] as const;
const panel = z.object({
  panelId: z.string().min(1),
  graphics: z.array(z.object({
    id: z.string().min(1), kind: z.enum(["svg", "barcode"]), svg: z.string(),
    source: z.enum(["ai", "stock", "manual", "engine"]), digits: z.string().optional(),
  })).default([]),
  texts: z.array(z.object({
    id: z.string().min(1), role: z.enum(TEXT_ROLES), text: z.string(), x: z.number().finite(), y: z.number().finite(),
    fontSizeMm: z.number().positive(), fontFamily: z.string().min(1), anchor: z.enum(["start", "middle", "end"]), color: z.string().min(1),
  })).default([]),
  finishes: z.array(z.object({ id: z.string().min(1), kind: z.enum(["foil", "emboss", "spot-uv"]), path: z.string() })).default([]),
});
const newProject = z.object({ name: z.string().min(1).max(120), brief: z.unknown().optional() });
const newDesign = z.object({
  templateCode: z.string().min(1), params: z.record(z.number().finite()),
  substrate: z.string().min(1), gsm: z.number().positive(),
});
const newVersion = z.object({
  parentVersionHash: z.string().min(1), panels: z.array(panel),
  params: z.record(z.number().finite()).optional(),
  materials: z.object({ substrate: z.string().min(1), gsm: z.number().positive() }).optional(),
});
const reorder = z.object({ pinnedVersionHash: z.string().min(1), qty: z.number().int().positive(), note: z.string().optional() });
const comment = z.object({
  designVersionHash: z.string().min(1), body: z.string(),
  anchor: z.object({
    kind: z.enum(["panel2d", "point3d"]), panelId: z.string().optional(), x: z.number().optional(), y: z.number().optional(),
    point3d: z.tuple([z.number(), z.number(), z.number()]).optional(),
  }),
});
const approval = z.object({
  designVersionHash: z.string().min(1), decision: z.enum(["approved", "changes-requested"]), note: z.string().optional(),
});

export async function loadDesign(db: Tx, ctx: RequestCtx, id: string) {
  return must(await db.design.findFirst({ where: { id, orgId: ctx.orgId } }), "design");
}
export async function loadDoc(db: Tx, designId: string, versionHash: string): Promise<DesignDocument> {
  const v = must(await db.designVersion.findUnique({ where: { designId_versionHash: { designId, versionHash } } }), "design version");
  return v.doc as unknown as DesignDocument;
}
function checkMaterials(substrate: string): void {
  if (!SUBSTRATES[substrate]) throw new Error("unknown substrate: " + substrate);
}
// Inserts a version and moves the head only if nobody else moved it first.
async function appendVersion(tx: Tx, ctx: RequestCtx, designId: string, expectedHead: string, doc: DesignDocument): Promise<void> {
  const moved = await tx.design.updateMany({
    where: { id: designId, orgId: ctx.orgId, headVersionHash: expectedHead },
    data: { headVersion: doc.version, headVersionHash: doc.versionHash },
  });
  if (moved.count !== 1) throw new ConflictException("design head moved; reload and retry");
  await tx.designVersion.create({
    data: {
      designId, version: doc.version, versionHash: doc.versionHash,
      parentVersionHash: doc.parentVersionHash ?? null, doc: json(doc), createdById: ctx.userId,
    },
  });
}

@Controller()
export class DesignsController {
  constructor(private readonly db: Db) {}

  @Post("projects")
  async createProject(@Ctx() ctx: RequestCtx, @Body(new Z(newProject)) b: z.infer<typeof newProject>): Promise<unknown> {
    requireEditor(ctx);
    if (b.brief !== undefined) {
      const issues = validateAgainstSchema(b.brief, BRIEF_SCHEMA);
      if (issues.length > 0) throw new HttpException({ message: "brief failed schema validation", issues }, 422);
    }
    return this.db.$transaction(async tx => {
      const org = must(await tx.org.findUnique({ where: { id: ctx.orgId } }), "org");
      const plan = must(PLANS[org.planCode], "plan");
      await tx.$executeRaw`SELECT pg_advisory_xact_lock(hashtext(${"projects:" + ctx.orgId}))`;
      const count = await tx.project.count({ where: { orgId: ctx.orgId } });
      if (count >= plan.maxProjects) throw new HttpException(plan.name + " plan allows " + plan.maxProjects + " projects", 402);
      const p = await tx.project.create({ data: { orgId: ctx.orgId, name: b.name, ...(b.brief === undefined ? {} : { brief: json(b.brief) }) } });
      await audit(tx, ctx, "project.create", "Project", p.id);
      return p;
    });
  }

  @Get("projects")
  listProjects(@Ctx() ctx: RequestCtx): Promise<unknown> {
    return this.db.project.findMany({ where: { orgId: ctx.orgId }, orderBy: { createdAt: "desc" }, include: { designs: { select: { id: true, templateCode: true, headVersion: true, headVersionHash: true } } } });
  }

  @Get("projects/:id")
  async getProject(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    return must(await this.db.project.findFirst({ where: { id, orgId: ctx.orgId }, include: { designs: true } }), "project");
  }

  @Post("projects/:id/designs")
  async createDesign(@Ctx() ctx: RequestCtx, @Param("id") projectId: string, @Body(new Z(newDesign)) b: z.infer<typeof newDesign>): Promise<unknown> {
    requireEditor(ctx);
    must(await this.db.project.findFirst({ where: { id: projectId, orgId: ctx.orgId } }), "project");
    const inst = invalid(() => { checkMaterials(b.substrate); return instantiate(b.templateCode, b.params); });
    const errors = inst.issues.filter(i => i.severity === "error");
    if (errors.length > 0) throw new HttpException({ message: "dieline failed validation", issues: errors }, 422);
    return this.db.$transaction(async tx => {
      const design = await tx.design.create({ data: { projectId, orgId: ctx.orgId, templateCode: b.templateCode, headVersion: 0, headVersionHash: "" } });
      const doc = createDesignDocument(design.id, projectId, b.templateCode, b.params, b.substrate, b.gsm);
      await appendVersion(tx, ctx, design.id, "", doc);
      await audit(tx, ctx, "design.create", "Design", design.id, { versionHash: doc.versionHash });
      return { id: design.id, document: doc, issues: inst.issues };
    });
  }

  @Get("designs/:id")
  async getDesign(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    const d = await loadDesign(this.db, ctx, id);
    return { id: d.id, projectId: d.projectId, document: await loadDoc(this.db, d.id, d.headVersionHash) };
  }

  @Get("designs/:id/versions")
  async versions(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    return this.db.designVersion.findMany({
      where: { designId: id }, orderBy: { version: "asc" },
      select: { version: true, versionHash: true, parentVersionHash: true, createdById: true, createdAt: true },
    });
  }

  @Get("designs/:id/versions/:hash")
  async version(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Param("hash") hash: string): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    return loadDoc(this.db, id, hash);
  }

  // Saves a new immutable version. 409 when parentVersionHash is not the head.
  @Post("designs/:id/versions")
  async saveVersion(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(newVersion)) b: z.infer<typeof newVersion>): Promise<unknown> {
    requireEditor(ctx);
    const d = await loadDesign(this.db, ctx, id);
    if (d.headVersionHash !== b.parentVersionHash) throw new ConflictException("parentVersionHash is not the current head " + d.headVersionHash);
    const head = await loadDoc(this.db, id, d.headVersionHash);
    const next = invalid(() => {
      const doc = bumpVersion(head, x => {
        x.panels = b.panels;
        if (b.params) x.params = b.params;
        if (b.materials) x.materials = b.materials;
      });
      checkMaterials(doc.materials.substrate);
      const inst = instantiate(doc.templateCode, doc.params);
      const errors = inst.issues.filter(i => i.severity === "error");
      if (errors.length > 0) throw new Error("dieline invalid: " + errors.map(e => e.message).join("; "));
      const known = new Set(inst.graph.panels.map(p => p.id));
      const unknown = doc.panels.map(p => p.panelId).filter(p => !known.has(p));
      if (unknown.length > 0) throw new Error("unknown panelId: " + unknown.join(", "));
      return doc;
    });
    await this.db.$transaction(async tx => {
      await appendVersion(tx, ctx, id, d.headVersionHash, next);
      await audit(tx, ctx, "design.version", "Design", id, { versionHash: next.versionHash, parent: next.parentVersionHash });
    });
    return { id, document: next };
  }

  @Get("designs/:id/diff")
  async diff(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Query("from") from: string, @Query("to") to: string): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    return diffDocuments(await loadDoc(this.db, id, from ?? ""), await loadDoc(this.db, id, to ?? ""));
  }

  // Restores a pinned snapshot as a NEW head version; history is untouched (D40).
  @Post("designs/:id/reorder")
  async reorder(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(reorder)) b: z.infer<typeof reorder>): Promise<unknown> {
    requireEditor(ctx);
    const d = await loadDesign(this.db, ctx, id);
    const snapshot = await loadDoc(this.db, id, b.pinnedVersionHash);
    const restored = transition(() => reorderFromSnapshot(snapshot, b));
    restored.version = d.headVersion + 1; // keep version numbers monotonic on the design
    restored.versionHash = stampHash(restored);
    await this.db.$transaction(async tx => {
      await appendVersion(tx, ctx, id, d.headVersionHash, restored);
      await audit(tx, ctx, "design.reorder", "Design", id, { pinned: b.pinnedVersionHash, versionHash: restored.versionHash, qty: b.qty });
    });
    return { id, document: restored, qty: b.qty };
  }

  @Post("designs/:id/comments")
  async addComment(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(comment)) b: z.infer<typeof comment>): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    await loadDoc(this.db, id, b.designVersionHash);
    const c = invalid(() => postComment({
      id: "new", designVersionHash: b.designVersionHash, authorId: ctx.userId, body: b.body,
      anchor: b.anchor as Comment["anchor"], createdAtIso: new Date().toISOString(),
    }));
    return this.db.comment.create({
      data: { designId: id, orgId: ctx.orgId, designVersionHash: c.designVersionHash, authorId: c.authorId, body: c.body, mentions: c.mentions, anchor: json(c.anchor), status: c.status },
    });
  }

  @Get("designs/:id/comments")
  async comments(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    return this.db.comment.findMany({ where: { designId: id }, orderBy: { createdAt: "asc" } });
  }

  @Post("comments/:id/resolve")
  async resolve(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    requireEditor(ctx);
    const row = must(await this.db.comment.findFirst({ where: { id, orgId: ctx.orgId } }), "comment");
    const next = transition(() => resolveComment({ ...row, status: row.status as Comment["status"], anchor: row.anchor as unknown as Comment["anchor"], createdAtIso: row.createdAt.toISOString() }, ctx.userId));
    const done = await this.db.comment.updateMany({ where: { id, status: "open" }, data: { status: next.status } });
    if (done.count !== 1) throw new ConflictException("already resolved");
    return { ...row, status: next.status };
  }

  @Post("designs/:id/approvals")
  async approve(@Ctx() ctx: RequestCtx, @Param("id") id: string, @Body(new Z(approval)) b: z.infer<typeof approval>): Promise<unknown> {
    await loadDesign(this.db, ctx, id);
    await loadDoc(this.db, id, b.designVersionHash);
    const ev: ApprovalEvent = { decision: b.decision, designVersionHash: b.designVersionHash, actorId: ctx.userId, actorRole: ctx.role, atIso: new Date().toISOString(), ...(b.note ? { note: b.note } : {}) };
    try { recordApproval([], ev); } catch (e) { throw new HttpException((e as Error).message, 403); }
    return this.db.$transaction(async tx => {
      const row = await tx.approvalEvent.create({ data: { designId: id, orgId: ctx.orgId, decision: ev.decision, designVersionHash: ev.designVersionHash, actorId: ev.actorId, actorRole: ev.actorRole, note: ev.note ?? null } });
      await audit(tx, ctx, "design.approval." + ev.decision, "Design", id, { versionHash: ev.designVersionHash });
      return row;
    });
  }

  @Get("designs/:id/approvals")
  async approvals(@Ctx() ctx: RequestCtx, @Param("id") id: string): Promise<unknown> {
    const d = await loadDesign(this.db, ctx, id);
    const rows = await this.db.approvalEvent.findMany({ where: { designId: id }, orderBy: { seq: "asc" } });
    const trail: ApprovalEvent[] = rows.map(r => ({ decision: r.decision as ApprovalEvent["decision"], designVersionHash: r.designVersionHash, actorId: r.actorId, actorRole: r.actorRole as ApprovalEvent["actorRole"], atIso: r.at.toISOString(), ...(r.note ? { note: r.note } : {}) }));
    return { trail, headVersionHash: d.headVersionHash, headDecision: latestDecision(trail, d.headVersionHash) };
  }
}
