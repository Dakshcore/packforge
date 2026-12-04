// Job progress over WebSocket (D68). Clients connect to /ws, authenticate with
// the same identity the HTTP API accepts, and subscribe to job:{id} channels.
//
// Protocol (JSON text frames):
//   client -> {"type":"auth","headers":{"authorization":"Bearer ..."}}   (or x-user-id / x-org-id / x-role
//             in dev-headers mode; not needed when the upgrade request already carries them)
//   server -> {"type":"ready","orgId":"..."}
//   client -> {"type":"subscribe","channel":"job:<id>"} | {"type":"unsubscribe","channel":"job:<id>"}
//   server -> {"type":"snapshot","channel","data":<GET /jobs/:id body>}   current state, sent first
//             {"type":"progress","channel","data":{"stage","percent"}}
//             {"type":"completed"|"failed","channel","data":<GET /jobs/:id body>}   then unsubscribed
//             {"type":"error","channel"?,"message"}
// A job belongs to the org that queued it; other orgs get "job not found".
import { HttpException, Injectable, type OnApplicationBootstrap, type OnModuleDestroy } from "@nestjs/common";
import { HttpAdapterHost } from "@nestjs/core";
import type { IncomingMessage, Server } from "node:http";
import type { Duplex } from "node:stream";
import { WebSocketServer, type WebSocket } from "ws";
import * as Sentry from "@sentry/node";
import { Db, authenticate, type AuthHeaders, type RequestCtx } from "./common.ts";
import { Jobs, type JobEvent } from "./jobs.ts";

export const SOCKET_PATH = "/ws";
const AUTH_TIMEOUT_MS = 10_000;
const PING_MS = 30_000;
const MAX_SUBSCRIPTIONS = 50;
const AUTH_HEADERS = ["authorization", "x-user-id", "x-org-id", "x-role"] as const;
const CHANNEL_RE = /^job:([A-Za-z0-9_-]{1,64})$/;

// verified: the job's org was checked. Until then nothing is forwarded; a terminal
// event that arrives meanwhile is remembered and resolved after the check.
interface Sub { verified: boolean; terminal: boolean; missedTerminal: boolean }
interface Client { ws: WebSocket; ctx: RequestCtx | null; subs: Map<string, Sub>; alive: boolean }

const pickAuth = (h: Record<string, unknown>): AuthHeaders => {
  const out: AuthHeaders = {};
  for (const k of AUTH_HEADERS) if (typeof h[k] === "string") out[k] = h[k];
  return out;
};
const hasAuth = (h: AuthHeaders): boolean => Boolean(h.authorization || h["x-user-id"]);
// Only HTTP errors are meant for clients; anything else (database, Redis) is
// reported to Sentry and answered with a generic message, as the HTTP filter does.
function errorMessage(e: unknown): string {
  if (e instanceof HttpException && e.getStatus() < 500) return e.message;
  Sentry.captureException(e);
  return "internal error";
}

@Injectable()
export class JobSocket implements OnApplicationBootstrap, OnModuleDestroy {
  private wss: WebSocketServer | null = null;
  private server: Server | null = null;
  private ping: NodeJS.Timeout | null = null;
  private offEvents: (() => void) | null = null;
  private readonly clients = new Set<Client>();
  private readonly onUpgrade = (req: IncomingMessage, socket: Duplex, head: Buffer): void => {
    if (new URL(req.url ?? "/", "http://x").pathname !== SOCKET_PATH || !this.wss) {
      // Nothing else upgrades on this server: refuse instead of leaving the socket open
      // until the server's request timeout (300 s).
      if (this.server?.listenerCount("upgrade") === 1) socket.end("HTTP/1.1 404 Not Found\r\nConnection: close\r\nContent-Length: 0\r\n\r\n");
      return;
    }
    this.wss.handleUpgrade(req, socket, head, ws => this.accept(ws, req));
  };

  constructor(private readonly adapter: HttpAdapterHost, private readonly db: Db, private readonly jobs: Jobs) {}

  onApplicationBootstrap(): void {
    const server = this.adapter.httpAdapter?.getHttpServer() as Server | undefined;
    if (!server) return; // application context (worker): no HTTP server, no socket
    this.server = server;
    this.wss = new WebSocketServer({ noServer: true, maxPayload: 16 * 1024 });
    server.on("upgrade", this.onUpgrade);
    this.offEvents = this.jobs.onEvent(e => void this.dispatch(e));
    this.ping = setInterval(() => {
      for (const c of this.clients) {
        if (!c.alive) { c.ws.terminate(); continue; }
        c.alive = false;
        c.ws.ping();
      }
    }, PING_MS);
    this.ping.unref();
  }

  onModuleDestroy(): void {
    this.offEvents?.();
    if (this.ping) clearInterval(this.ping);
    this.server?.off("upgrade", this.onUpgrade);
    for (const c of this.clients) c.ws.terminate();
    this.clients.clear();
    this.wss?.close();
  }

  private accept(ws: WebSocket, req: IncomingMessage): void {
    const c: Client = { ws, ctx: null, subs: new Map(), alive: true };
    this.clients.add(c);
    ws.on("pong", () => { c.alive = true; });
    ws.on("close", () => { this.clients.delete(c); });
    ws.on("error", () => { this.clients.delete(c); });
    const timer = setTimeout(() => { if (!c.ctx) ws.close(4401, "authentication timeout"); }, AUTH_TIMEOUT_MS);
    timer.unref();
    // Messages are handled in order, so a subscribe sent right after auth waits for it.
    let chain = Promise.resolve();
    ws.on("message", (raw, isBinary) => {
      chain = chain.then(() => this.handle(c, isBinary ? null : raw.toString())).catch(() => ws.close(1011, "internal error"));
    });
    const headers = pickAuth(req.headers as Record<string, unknown>);
    if (hasAuth(headers)) chain = chain.then(() => this.auth(c, headers));
  }

  private send(c: Client, msg: Record<string, unknown>): void {
    if (c.ws.readyState === c.ws.OPEN) c.ws.send(JSON.stringify(msg));
  }

  private async auth(c: Client, headers: AuthHeaders): Promise<void> {
    try {
      c.ctx = await authenticate(this.db, headers);
      this.send(c, { type: "ready", orgId: c.ctx.orgId });
    } catch (e) {
      const unauthorized = e instanceof HttpException && e.getStatus() < 500;
      this.send(c, { type: "error", message: errorMessage(e) });
      c.ws.close(unauthorized ? 4401 : 1011, unauthorized ? "unauthorized" : "internal error");
    }
  }

  private async handle(c: Client, text: string | null): Promise<void> {
    let msg: { type?: unknown; channel?: unknown; headers?: unknown };
    try { msg = JSON.parse(text ?? "") as typeof msg; } catch { return this.send(c, { type: "error", message: "messages must be JSON text" }); }
    if (msg.type === "auth") {
      if (c.ctx) return this.send(c, { type: "error", message: "already authenticated" });
      return this.auth(c, pickAuth(typeof msg.headers === "object" && msg.headers !== null ? msg.headers as Record<string, unknown> : {}));
    }
    if (!c.ctx) return this.send(c, { type: "error", message: "authenticate first: {\"type\":\"auth\",\"headers\":{...}}" });
    const channel = typeof msg.channel === "string" ? msg.channel : "";
    if (msg.type === "unsubscribe") { c.subs.delete(channel); return; }
    if (msg.type !== "subscribe") return this.send(c, { type: "error", message: "unknown message type" });
    const id = CHANNEL_RE.exec(channel)?.[1];
    if (!id) return this.send(c, { type: "error", channel, message: "channel must be job:<id>" });
    if (c.subs.has(channel)) return;
    if (c.subs.size >= MAX_SUBSCRIPTIONS) return this.send(c, { type: "error", channel, message: "too many subscriptions" });
    // Register before reading the state so a terminal event that lands meanwhile is not lost.
    const sub: Sub = { verified: false, terminal: false, missedTerminal: false };
    c.subs.set(channel, sub);
    let snapshot: Record<string, unknown>;
    try {
      snapshot = await this.jobs.status(id, c.ctx.orgId);
    } catch (e) {
      c.subs.delete(channel);
      return this.send(c, { type: "error", channel, message: errorMessage(e) });
    }
    sub.verified = true;
    this.send(c, { type: "snapshot", channel, data: snapshot });
    if (isTerminal(snapshot)) return this.finish(c, channel, sub, snapshot);
    if (sub.missedTerminal) await this.finish(c, channel, sub, null);
  }

  // Sends the terminal message once, from the given status or a fresh read.
  private async finish(c: Client, channel: string, sub: Sub, status: Record<string, unknown> | null): Promise<void> {
    if (sub.terminal || !c.ctx) return;
    sub.terminal = true;
    c.subs.delete(channel);
    try {
      const data = status ?? await this.jobs.status(channel.slice(4), c.ctx.orgId);
      this.send(c, { type: data.state === "completed" ? "completed" : "failed", channel, data });
    } catch (err) {
      this.send(c, { type: "error", channel, message: errorMessage(err) });
    }
  }

  private async dispatch(e: JobEvent): Promise<void> {
    const channel = "job:" + e.jobId;
    for (const c of this.clients) {
      const sub = c.subs.get(channel);
      if (!sub || sub.terminal || !c.ctx) continue;
      if (!sub.verified) { if (e.kind !== "progress") sub.missedTerminal = true; continue; }
      if (e.kind === "progress") this.send(c, { type: "progress", channel, data: e.progress });
      else await this.finish(c, channel, sub, null);
    }
  }
}

const isTerminal = (s: Record<string, unknown>): boolean => s.state === "completed" || s.state === "failed";
