// Cross-cutting pieces: database client, request context, auth guard,
// validation pipe, error mapping, credit ledger and audit trail.
import {
  BadRequestException, CanActivate, ConflictException, ExecutionContext, ForbiddenException,
  HttpException, Injectable, NotFoundException, OnModuleDestroy, OnModuleInit, PipeTransform,
  SetMetadata, UnauthorizedException, UnprocessableEntityException, createParamDecorator,
} from "@nestjs/common";
import { Reflector } from "@nestjs/core";
import { verifyToken } from "@clerk/backend";
import { Prisma, PrismaClient } from "@prisma/client";
import type { ZodTypeAny, z } from "zod";
import { PLANS, grantCredits, spendCredits, type LedgerEntry, type LedgerReason, type Role } from "@packforge/collab";

@Injectable()
export class Db extends PrismaClient implements OnModuleInit, OnModuleDestroy {
  async onModuleInit(): Promise<void> { await this.$connect(); }
  async onModuleDestroy(): Promise<void> { await this.$disconnect(); }
}
export type Tx = Prisma.TransactionClient;
export const json = (v: unknown): Prisma.InputJsonValue => JSON.parse(JSON.stringify(v)) as Prisma.InputJsonValue;

// ---------- request context ----------
export interface RequestCtx { userId: string; orgId: string; role: Role; isAdmin: boolean }
export const Ctx = createParamDecorator((_: unknown, ec: ExecutionContext): RequestCtx => ec.switchToHttp().getRequest().ctx);
export const Public = (): MethodDecorator & ClassDecorator => SetMetadata("public", true);

export function requireEditor(ctx: RequestCtx): void {
  if (ctx.role === "Viewer") throw new ForbiddenException("Viewers have read-only access");
}
export function requireAdmin(ctx: RequestCtx): void {
  if (!ctx.isAdmin) throw new ForbiddenException("platform admin only");
}

// ---------- error mapping ----------
// Domain packages signal problems by throwing Error. The caller decides what
// the failure means: bad input (422), illegal state change (409, D37).
const msg = (e: unknown): string => (e instanceof Error ? e.message : String(e));
export function invalid<T>(fn: () => T): T {
  try { return fn(); } catch (e) { if (e instanceof HttpException) throw e; throw new UnprocessableEntityException(msg(e)); }
}
export function transition<T>(fn: () => T): T {
  try { return fn(); } catch (e) { if (e instanceof HttpException) throw e; throw new ConflictException(msg(e)); }
}
export function must<T>(v: T | null | undefined, what: string): T {
  if (v === null || v === undefined) throw new NotFoundException(what + " not found");
  return v;
}

export class Z<S extends ZodTypeAny> implements PipeTransform<unknown, z.infer<S>> {
  constructor(private readonly schema: S) {}
  transform(value: unknown): z.infer<S> {
    const r = this.schema.safeParse(value ?? {});
    if (!r.success) {
      throw new BadRequestException({ message: "validation failed", issues: r.error.issues.map(i => ({ path: i.path.join("."), message: i.message })) });
    }
    return r.data;
  }
}

// ---------- ledger (D42) ----------
const toEntry = (r: { id: string; orgId: string; reason: string; debit: number; credit: number; balanceAfter: number; refId: string | null }): LedgerEntry => ({
  id: r.id, orgId: r.orgId, reason: r.reason as LedgerReason, debit: r.debit, credit: r.credit, balanceAfter: r.balanceAfter,
  ...(r.refId ? { refId: r.refId } : {}),
});
// Serialises ledger writes per org, then lets the collab package compute the row.
async function appendLedger(tx: Tx, orgId: string, compute: (history: LedgerEntry[]) => LedgerEntry[]): Promise<LedgerEntry> {
  await tx.$executeRaw`SELECT pg_advisory_xact_lock(hashtext(${orgId}))`;
  const last = await tx.ledgerEntry.findFirst({ where: { orgId }, orderBy: { seq: "desc" } });
  const next = compute(last ? [toEntry(last)] : []).at(-1)!;
  const row = await tx.ledgerEntry.create({
    data: { orgId, reason: next.reason, debit: next.debit, credit: next.credit, balanceAfter: next.balanceAfter, refId: next.refId ?? null },
  });
  return toEntry(row);
}
export function spend(tx: Tx, orgId: string, reason: "generation" | "render" | "export", refId: string): Promise<LedgerEntry> {
  return appendLedger(tx, orgId, h => {
    try { return spendCredits(h, orgId, reason, refId, "new"); } catch (e) { throw new HttpException(msg(e), 402); }
  });
}
export function grant(tx: Tx, orgId: string, reason: "subscription_grant" | "purchase", amount: number, refId?: string): Promise<LedgerEntry> {
  return appendLedger(tx, orgId, h => invalid(() => grantCredits(h, orgId, reason, amount, "new", refId)));
}
export async function balance(db: Tx, orgId: string): Promise<number> {
  const last = await db.ledgerEntry.findFirst({ where: { orgId }, orderBy: { seq: "desc" } });
  return last?.balanceAfter ?? 0;
}

export function audit(tx: Tx, ctx: RequestCtx, action: string, entityType: string, entityId: string, data?: unknown): Promise<unknown> {
  return tx.auditEvent.create({
    data: { orgId: ctx.orgId, actorId: ctx.userId, action, entityType, entityId, ...(data === undefined ? {} : { data: json(data) }) },
  });
}

// ---------- auth ----------
// AUTH_MODE=clerk verifies a Clerk session token sent as "Authorization: Bearer <token>".
// AUTH_MODE=dev-headers trusts x-user-id / x-org-id / x-role and is refused when NODE_ENV=production.
const ID_RE = /^[A-Za-z0-9_-]{1,64}$/;
const ROLES: Role[] = ["Owner", "Editor", "Viewer"];
interface Identity { userId: string; orgId: string; role: Role; orgName: string }
type Req = { headers: Record<string, string | string[] | undefined>; ctx?: RequestCtx };
const envList = (name: string): string[] => (process.env[name] ?? "").split(",").map(s => s.trim()).filter(Boolean);

// Clerk organization roles map onto PackForge roles. A role we do not know gets read-only access.
export function roleFromClerk(raw: unknown): Role {
  const r = String(raw ?? "").replace(/^org:/, "");
  if (r === "admin" || r === "owner") return "Owner";
  if (r === "member" || r === "editor") return "Editor";
  return "Viewer";
}

async function clerkIdentity(req: Req): Promise<Identity> {
  const secretKey = process.env.CLERK_SECRET_KEY || undefined;
  const jwtKey = process.env.CLERK_JWT_KEY || undefined;
  if (!secretKey && !jwtKey) throw new UnauthorizedException("authentication is not configured (AUTH_MODE=clerk needs CLERK_SECRET_KEY or CLERK_JWT_KEY)");
  const header = String(req.headers["authorization"] ?? "");
  const token = header.startsWith("Bearer ") ? header.slice(7).trim() : "";
  if (!token) throw new UnauthorizedException("sign in required");
  const parties = envList("CLERK_AUTHORIZED_PARTIES");
  let claims: Record<string, unknown>;
  try {
    claims = await verifyToken(token, {
      ...(secretKey ? { secretKey } : {}), ...(jwtKey ? { jwtKey } : {}), ...(parties.length ? { authorizedParties: parties } : {}),
    }) as unknown as Record<string, unknown>;
  } catch {
    throw new UnauthorizedException("invalid or expired session token");
  }
  if (claims.sts === "pending") throw new UnauthorizedException("session is not active yet");
  const userId = String(claims.sub ?? "");
  // Version 2 tokens carry the active organization in `o`; version 1 used org_id / org_role.
  const o = (claims.o ?? {}) as { id?: unknown; rol?: unknown; slg?: unknown };
  const clerkOrg = typeof o.id === "string" ? o.id : typeof claims.org_id === "string" ? claims.org_id : "";
  // No active organization: the user works in a personal workspace keyed by their user id.
  const orgId = clerkOrg || userId;
  if (!ID_RE.test(userId) || !ID_RE.test(orgId)) throw new UnauthorizedException("session token has no usable user or organization id");
  const role = clerkOrg ? roleFromClerk(o.rol ?? claims.org_role) : "Owner";
  const slug = typeof o.slg === "string" ? o.slg : typeof claims.org_slug === "string" ? claims.org_slug : "";
  return { userId, orgId, role, orgName: slug || orgId };
}

function devIdentity(req: Req): Identity {
  const userId = String(req.headers["x-user-id"] ?? "");
  const orgId = String(req.headers["x-org-id"] ?? "");
  if (!ID_RE.test(userId) || !ID_RE.test(orgId)) throw new UnauthorizedException("x-user-id and x-org-id headers are required");
  const role = String(req.headers["x-role"] ?? "Owner") as Role;
  if (!ROLES.includes(role)) throw new UnauthorizedException("x-role must be Owner, Editor or Viewer");
  return { userId, orgId, role, orgName: orgId };
}

// Resolves the caller from request headers. Used by the HTTP guard and by the
// job progress socket (jobs.socket.ts), so both accept exactly the same identities.
export type AuthHeaders = Record<string, string | string[] | undefined>;
export async function authenticate(db: Db, headers: AuthHeaders): Promise<RequestCtx> {
  const req: Req = { headers };
  const mode = process.env.AUTH_MODE;
  let id: Identity;
  if (mode === "clerk") id = await clerkIdentity(req);
  else if (mode === "dev-headers" && process.env.NODE_ENV !== "production") id = devIdentity(req);
  else throw new UnauthorizedException("authentication is not configured (set AUTH_MODE=clerk; AUTH_MODE=dev-headers works outside production only)");
  // Clerk is the source of truth for membership and role, so its value is synced on every
  // request. Dev headers keep the first role they were seen with and cannot move orgs.
  const user = await ensureUser(db, id, mode === "clerk");
  if (user.orgId !== id.orgId) throw new ForbiddenException("user does not belong to this org");
  return { userId: id.userId, orgId: id.orgId, role: user.role as Role, isAdmin: envList("ADMIN_USER_IDS").includes(id.userId) };
}

// First sight of an org creates it on the FREE plan and grants its credits.
async function ensureUser(db: Db, id: Identity, sync: boolean): Promise<{ orgId: string; role: string }> {
  const { userId, orgId, role } = id;
  const existing = await db.user.findUnique({ where: { id: userId } });
  if (existing && (!sync || (existing.orgId === orgId && existing.role === role))) return existing;
  return db.$transaction(async tx => {
    await tx.$executeRaw`SELECT pg_advisory_xact_lock(hashtext(${"org:" + orgId}))`;
    const again = await tx.user.findUnique({ where: { id: userId } });
    if (again && !sync) return again;
    const org = await tx.org.findUnique({ where: { id: orgId } });
    if (!org) {
      await tx.org.create({ data: { id: orgId, name: id.orgName } });
      await grant(tx, orgId, "subscription_grant", PLANS.FREE!.monthlyCredits);
    }
    if (again) return tx.user.update({ where: { id: userId }, data: { orgId, role } });
    return tx.user.create({ data: { id: userId, orgId, role } });
  });
}

@Injectable()
export class AuthGuard implements CanActivate {
  constructor(private readonly db: Db, private readonly reflector: Reflector) {}

  async canActivate(ec: ExecutionContext): Promise<boolean> {
    if (this.reflector.getAllAndOverride<boolean>("public", [ec.getHandler(), ec.getClass()])) return true;
    const req = ec.switchToHttp().getRequest<Req>();
    req.ctx = await authenticate(this.db, req.headers);
    return true;
  }
}
