// PackForge engine bridge (temporary).
//
// The Python API (backend/) calls the TypeScript engine through this server
// until packages/dielines, packages/preflight and packages/ai are rewritten in
// Python. Each endpoint runs one engine function on JSON input and answers
// JSON. It has no state, no database and no authentication, so it listens on
// 127.0.0.1 only: just a process on the same machine (the API) can reach it.
//
//   node --experimental-strip-types services/engine-bridge/server.mts
//
// Node 22.18 or newer. No npm install: the @packforge/* packages are loaded
// straight from packages/<name>/src (see the resolve hook below). README.md
// lists the endpoints. The Python client is backend/app/engine/http.py.
//
// The file is .mts, not .ts: services/engine-bridge has no package.json (a new
// pnpm workspace project would make `pnpm install --frozen-lockfile` fail), and
// .mts tells Node "ES module" without one.

import { createServer, type IncomingMessage, type ServerResponse } from "node:http";
import { registerHooks } from "node:module";
import type { AddressInfo } from "node:net";

// ---------------------------------------------------------------- packages ---

// Every import of "@packforge/<name>" goes to packages/<name>/src/index.ts,
// the job node_modules would do after `pnpm install`. Same approach as
// backend/tools/packforge_modules.mjs.
const packagesDir = new URL("../../packages/", import.meta.url);
registerHooks({
  resolve(specifier: string, context: never, nextResolve: (s: string, c: never) => never) {
    const match = /^@packforge\/([a-z0-9-]+)$/.exec(specifier);
    if (match) return { url: new URL(match[1] + "/src/index.ts", packagesDir).href, shortCircuit: true } as never;
    return nextResolve(specifier, context);
  },
});

// Loaded only now, with dynamic imports: static imports are resolved before
// the hook above exists.
const dielines = await import("@packforge/dielines");
const preflight = await import("@packforge/preflight");
const cost = await import("@packforge/cost");
const ai = await import("@packforge/ai");

type AiProvider = ReturnType<typeof ai.providerFromEnv>;

// ------------------------------------------------------------------ errors ---

// Every failure is answered as {"error": {"kind", "message", ...}}. The Python
// client decides what to raise from `kind`, never from the status code:
//   domain       the engine function threw (TS: `throw new Error(...)`). The
//                API turns it into 422 or 409 with this exact message.
//   provider     the AI provider failed while generating (TS answers 502
//                "<x> provider <name> failed: <message>"). Carries `provider`.
//   config       the AI settings are unusable (providerFromEnv threw; TS: 500).
//   bad_request  the request to the bridge itself is wrong (a client bug).
//   not_found    no such endpoint.
//   internal     anything else, e.g. a bug in this file.
class BridgeError extends Error {
  status: number;
  kind: string;
  extra: Record<string, unknown>;
  constructor(status: number, kind: string, message: string, extra: Record<string, unknown> = {}) {
    super(message);
    this.status = status;
    this.kind = kind;
    this.extra = extra;
  }
}

// The message the API would show: same as msg() in apps/api/src/common.ts.
const messageOf = (e: unknown): string => (e instanceof Error ? e.message : String(e));

// Runs engine code like the API's invalid()/transition() helpers do: whatever
// it throws (an Error, a TypeError from bad input, anything) is the engine's
// own error and keeps its message.
function domain<T>(fn: () => T): T {
  try {
    return fn();
  } catch (e) {
    throw new BridgeError(422, "domain", messageOf(e));
  }
}

// providerFromEnv with the AI settings the Python API sends. This process never
// reads AI_PROVIDER, REPLICATE_* or OPENAI_* from its own environment.
function providerFrom(env: unknown): AiProvider {
  if (typeof env !== "object" || env === null || Array.isArray(env)) {
    throw new BridgeError(400, "bad_request", "env must be an object of AI settings");
  }
  try {
    return ai.providerFromEnv(env as Record<string, string | undefined>);
  } catch (e) {
    throw new BridgeError(500, "config", messageOf(e));
  }
}

// The provider call, as inside the try blocks of runRender/runDirections in
// apps/api/src/work.ts: any failure, synchronous or not, is the provider's.
async function generate<T>(provider: AiProvider, fn: () => Promise<T>): Promise<T> {
  try {
    return await fn();
  } catch (e) {
    throw new BridgeError(502, "provider", messageOf(e), { provider: provider.name });
  }
}

// ----------------------------------------------------------------- helpers ---

type Body = Record<string, unknown>;

// A field the endpoint needs. Values are passed on unchecked, exactly as the TS
// API passes its (already validated) values to the engine.
function need(b: Body, key: string): unknown {
  if (b[key] === undefined) throw new BridgeError(400, "bad_request", "missing field: " + key);
  return b[key];
}

// instantiate(templateCode, params), with its errors as domain errors. The
// fields are read first so a missing one stays a bad_request.
function instantiate(b: Body) {
  const code = need(b, "templateCode") as string;
  const params = need(b, "params") as Record<string, number>;
  return domain(() => dielines.instantiate(code, params));
}

// JSON has no Infinity or NaN (JSON.stringify writes null). Numbers the Python
// side computes with are sent as the strings "Infinity", "-Infinity" or "NaN"
// instead, so a broken value is never silently replaced by null.
const num = (v: number): number | string => (Number.isFinite(v) ? v : String(v));

// --------------------------------------------------------------- endpoints ---

// One entry per engine function the API uses. Where the TS API calls a function
// on `instantiate(code, params).graph`, the endpoint takes templateCode and
// params and instantiates itself, so graphs never travel back and forth.
const ROUTES: Record<string, (b: Body) => unknown> = {
  // GET /templates in catalog.controller.ts.
  "/dielines/templates": () =>
    Object.values(dielines.REGISTRY).map(t => ({ code: t.code, family: t.family, name: t.name, required: t.required })),

  // instantiate() plus graphHash() of the same graph, as POST /dielines/instantiate returns them.
  // graphHash runs outside domain(): in the TS route it is outside invalid().
  "/dielines/instantiate": b => {
    const inst = instantiate(b);
    return { graph: inst.graph, issues: inst.issues, graphHash: dielines.graphHash(inst.graph) };
  },

  // sheetBounds(graph): the bounding box of the cut lines.
  "/dielines/sheet-bounds": b => {
    const inst = instantiate(b);
    const sb = domain(() => dielines.sheetBounds(inst.graph));
    return { minX: num(sb.minX), minY: num(sb.minY), maxX: num(sb.maxX), maxY: num(sb.maxY) };
  },

  // [panelId, |polygonArea|] for every panel, in panel order: the Map built in
  // POST /designs/:id/compliance (production.controller.ts).
  "/dielines/panel-areas": b => {
    const inst = instantiate(b);
    return domain(() => inst.graph.panels.map(p => [p.id, num(Math.abs(dielines.polygonArea(p.polygon)))]));
  },

  // packages/cost's printedAreaMm2(instantiate(...).graph): body + base + lid panels.
  "/cost/printed-area-mm2": b => {
    const inst = instantiate(b);
    return domain(() => num(cost.printedAreaMm2(inst.graph)));
  },

  // The exporters. Only instantiate's errors are domain errors: in the TS API
  // (preview-svg, runExport) the exporter runs outside invalid().
  "/dielines/to-svg": b => dielines.toSvg(instantiate(b).graph),
  "/dielines/to-dxf": b => dielines.toDxf(instantiate(b).graph),
  // orderName is optional; without it the CF2 order is "PackForge-<templateCode>".
  "/dielines/to-cf2": b => dielines.toCf2(instantiate(b).graph, (b.orderName ?? undefined) as string | undefined),
  // PDF bytes do not fit in JSON text, so they travel as base64.
  "/dielines/to-proof-pdf": b => {
    const title = need(b, "title") as string;
    const pdf = dielines.toProofPdf(instantiate(b).graph, title);
    return { pdfBase64: Buffer.from(pdf).toString("base64") };
  },

  // runPreflight(doc) for a stored DesignDocument.
  "/preflight/run-preflight": b => {
    const doc = need(b, "doc") as Parameters<typeof preflight.runPreflight>[0];
    return domain(() => preflight.runPreflight(doc));
  },

  // providerFromEnv(env).name: the boot check in main.ts and the pre-check in POST /ai/directions.
  "/ai/provider-name": b => ({ name: providerFrom(need(b, "env")).name }),

  // runDirections in work.ts, minus credits and audit (the Python API does those).
  "/ai/generate-direction-set": async b => {
    const provider = providerFrom(need(b, "env"));
    const request = need(b, "request") as Parameters<typeof ai.generateDirectionSet>[1];
    const directions = await generate(provider, () => ai.generateDirectionSet(provider, request));
    return { provider: provider.name, directions };
  },

  // runRender in work.ts, minus credits and audit.
  "/ai/generate-panel-artwork": async b => {
    const provider = providerFrom(need(b, "env"));
    const request = need(b, "request") as Parameters<AiProvider["generatePanelArtwork"]>[0];
    const svg = await generate(provider, () => provider.generatePanelArtwork(request));
    return { provider: provider.name, svg };
  },
};

// ------------------------------------------------------------------ server ---

const MAX_BODY_BYTES = intFromEnv("ENGINE_BRIDGE_MAX_BODY_BYTES", 64 * 1024 * 1024, 1, Number.MAX_SAFE_INTEGER);
const PORT = intFromEnv("ENGINE_BRIDGE_PORT", 4100, 0, 65535); // 0 = any free port (the tests use it)

function intFromEnv(name: string, fallback: number, min: number, max: number): number {
  const raw = process.env[name];
  if (!raw) return fallback;
  const value = Number(raw);
  if (!Number.isInteger(value) || value < min || value > max) {
    console.error("engine-bridge: " + name + " must be an integer from " + min + " to " + max + ", got " + JSON.stringify(raw));
    process.exit(1);
  }
  return value;
}

// Reads the whole body. Past the limit the rest is read and dropped, so the
// client still receives the 413 instead of a reset connection.
async function readBody(req: IncomingMessage): Promise<Buffer> {
  const chunks: Buffer[] = [];
  let size = 0;
  for await (const chunk of req as AsyncIterable<Buffer>) {
    size += chunk.length;
    if (size <= MAX_BODY_BYTES) chunks.push(chunk);
  }
  if (size > MAX_BODY_BYTES) throw new BridgeError(413, "bad_request", "request body is larger than " + MAX_BODY_BYTES + " bytes");
  return Buffer.concat(chunks);
}

async function answer(req: IncomingMessage): Promise<{ status: number; payload: unknown }> {
  const raw = await readBody(req);
  const path = new URL(req.url ?? "/", "http://engine-bridge").pathname;
  if (path === "/health") {
    if (req.method !== "GET") throw new BridgeError(405, "bad_request", "use GET /health");
    return { status: 200, payload: { result: { status: "ok" } } };
  }
  if (!Object.hasOwn(ROUTES, path)) throw new BridgeError(404, "not_found", "no such endpoint: " + req.method + " " + path);
  if (req.method !== "POST") throw new BridgeError(405, "bad_request", "use POST " + path);
  let body: unknown;
  try {
    body = JSON.parse(raw.toString("utf8"));
  } catch (e) {
    throw new BridgeError(400, "bad_request", "body is not valid JSON: " + messageOf(e));
  }
  if (typeof body !== "object" || body === null || Array.isArray(body)) throw new BridgeError(400, "bad_request", "body must be a JSON object");
  const route = ROUTES[path] as (b: Body) => unknown;
  return { status: 200, payload: { result: await route(body as Body) } };
}

async function handle(req: IncomingMessage, res: ServerResponse): Promise<void> {
  let status: number;
  let text: string;
  try {
    const out = await answer(req);
    status = out.status;
    text = JSON.stringify(out.payload);
  } catch (e) {
    if (e instanceof BridgeError) {
      status = e.status;
    } else {
      // Not an engine error: a bug here. Logged without the request body,
      // which can hold AI keys.
      status = 500;
      console.error("engine-bridge: internal error on " + req.method + " " + req.url + ":", e);
    }
    const kind = e instanceof BridgeError ? e.kind : "internal";
    const extra = e instanceof BridgeError ? e.extra : {};
    text = JSON.stringify({ error: { kind, message: messageOf(e), ...extra } });
  }
  // The client may have given up meanwhile (a timeout): nobody to answer.
  if (res.destroyed || req.socket.destroyed) return;
  res.writeHead(status, { "content-type": "application/json; charset=utf-8", "content-length": Buffer.byteLength(text) });
  res.end(text);
}

const server = createServer((req, res) => {
  // A connection dropped by the client must not crash the process.
  res.on("error", () => {});
  void handle(req, res);
});
// Longer than the Python client's idle limit (httpx closes idle connections
// after 5 s), so the client never reuses a connection the server just closed.
server.keepAliveTimeout = 30_000;
server.on("error", e => {
  console.error("engine-bridge: cannot listen on 127.0.0.1:" + PORT + ": " + messageOf(e));
  process.exit(1);
});
// 127.0.0.1 only, on purpose: there is no authentication.
server.listen(PORT, "127.0.0.1", () => {
  const address = server.address() as AddressInfo;
  // The tests read this line to learn the port when ENGINE_BRIDGE_PORT=0.
  console.log("engine-bridge listening on http://" + address.address + ":" + address.port);
});

// Stop on SIGTERM/SIGINT (also when running as PID 1 in a container, where
// Node has no default handlers): finish open requests, wait at most 10 s.
for (const signal of ["SIGTERM", "SIGINT"] as const) {
  process.on(signal, () => {
    server.close(() => process.exit(0));
    setTimeout(() => process.exit(0), 10_000).unref();
  });
}
