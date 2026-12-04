import { test } from "node:test";
import assert from "node:assert/strict";
import {
  MockProvider, OpenAICopywriter, RemoteProvider, ReplicateArtwork, artworkPrompt, providerFromEnv,
  type ArtworkRequest, type DesignDirection, type FetchLike,
} from "../src/index.ts";

const dir: DesignDirection = { id: "d1", name: "Calm", rationale: "r", minimalism: 0, seed: 42, palette: ["#112233", "#ffffff"], motif: "geometric" };
const art: ArtworkRequest = { direction: dir, panelId: "front", role: "body", widthMm: 50, heightMm: 100, productName: "Gummies" };
const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status, headers: { "content-type": "application/json" } });

function recorder(handler: (url: string, init?: RequestInit) => Response): { fetch: FetchLike; calls: Array<{ url: string; init?: RequestInit }> } {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  return { calls, fetch: async (url, init) => { calls.push({ url, ...(init ? { init } : {}) }); return handler(url, init); } };
}

test("artwork prompt follows the minimalism scale and never leaves the palette empty", () => {
  assert.match(artworkPrompt(art), /whitespace 100%/);
  assert.match(artworkPrompt({ ...art, direction: { ...dir, minimalism: 100 } }), /whitespace 0%/);
  assert.match(artworkPrompt(art), /Palette strictly: #112233, #ffffff\./);
  assert.match(artworkPrompt({ ...art, direction: { ...dir, palette: [] } }), /Palette strictly: brand neutrals\./);
});

test("Replicate artwork polls, downloads and inlines the image as a data URI", async () => {
  const png = new Uint8Array([0x89, 0x50, 0x4e, 0x47, 1, 2, 3]);
  const r = recorder(url => {
    if (url.endsWith("/predictions")) return json({ id: "p1", status: "processing", urls: { get: "https://api.replicate.com/v1/predictions/p1" } });
    if (url.endsWith("/predictions/p1")) return json({ id: "p1", status: "succeeded", output: ["https://cdn.example/out.png"] });
    if (url === "https://cdn.example/out.png") return new Response(png, { headers: { "content-type": "image/png" } });
    return new Response("unexpected", { status: 500 });
  });
  const svg = await new ReplicateArtwork({ token: "t", fetch: r.fetch, pollMs: 1 }).generate(art);
  assert.equal(r.calls.length, 3);
  const body = JSON.parse(String(r.calls[0]!.init?.body)) as { input: { prompt: string; seed: number } };
  assert.equal(body.input.seed, 42);
  assert.match(body.input.prompt, /geometric abstract shapes/);
  assert.equal((r.calls[0]!.init?.headers as Record<string, string>).Authorization, "Bearer t");
  assert.ok(svg.includes("data:image/png;base64," + Buffer.from(png).toString("base64")));
  assert.ok(!svg.includes("cdn.example"), "the expiring output URL must not be referenced");
  assert.match(svg, /width="50mm" height="100mm"/);
});

test("Replicate failures are thrown, not replaced", async () => {
  const failed = recorder(() => json({ id: "p", status: "failed", error: "NSFW" }));
  await assert.rejects(new ReplicateArtwork({ token: "t", fetch: failed.fetch }).generate(art), /failed: NSFW/);
  const rejected = recorder(() => json({}, 401));
  await assert.rejects(new ReplicateArtwork({ token: "t", fetch: rejected.fetch }).generate(art), /HTTP 401/);
  const notImage = recorder(url => url.includes("cdn") ? new Response("<html>", { headers: { "content-type": "text/html" } }) : json({ id: "p", status: "succeeded", output: "https://cdn.example/x" }));
  await assert.rejects(new ReplicateArtwork({ token: "t", fetch: notImage.fetch }).generate(art), /not an image/);
  const stuck = recorder(() => json({ id: "p", status: "processing" }));
  await assert.rejects(new ReplicateArtwork({ token: "t", fetch: stuck.fetch, pollMs: 1, timeoutMs: 5 }).generate(art), /timed out/);
});

test("OpenAI copy is schema-checked and errors propagate", async () => {
  const reply = (content: string) => recorder(() => json({ choices: [{ message: { content } }] }));
  const ok = reply(JSON.stringify({ items: [" Calm daily ", "Rest easy", "Extra"] }));
  const w = new OpenAICopywriter({ apiKey: "k", baseUrl: "https://llm.example/v1/", fetch: ok.fetch });
  assert.deepEqual(await w.generate({ productName: "Gummies", toneWords: ["calm"], kind: "tagline", count: 2 }), ["Calm daily", "Rest easy"]);
  assert.equal(ok.calls[0]!.url, "https://llm.example/v1/chat/completions");
  const req = { productName: "G", toneWords: [], kind: "tagline" as const, count: 2 };
  await assert.rejects(new OpenAICopywriter({ apiKey: "k", fetch: reply("not json").fetch }).generate(req), /invalid JSON/);
  await assert.rejects(new OpenAICopywriter({ apiKey: "k", fetch: reply(JSON.stringify({ items: ["one"] })).fetch }).generate(req), /returned 1 items/);
  await assert.rejects(new OpenAICopywriter({ apiKey: "k", fetch: reply(JSON.stringify({ items: ["a", "x".repeat(61)] })).fetch }).generate(req), /longer than 60/);
  await assert.rejects(new OpenAICopywriter({ apiKey: "k", fetch: recorder(() => json({}, 429)).fetch }).generate(req), /HTTP 429/);
  const refusal = recorder(() => json({ choices: [{ message: { refusal: "no" } }] }));
  await assert.rejects(new OpenAICopywriter({ apiKey: "k", fetch: refusal.fetch }).generate(req), /refused: no/);
});

test("providerFromEnv: mock by default, remote needs a key, unknown names fail", async () => {
  assert.ok(providerFromEnv({}) instanceof MockProvider);
  assert.ok(providerFromEnv({ AI_PROVIDER: "mock", OPENAI_API_KEY: "k" }) instanceof MockProvider);
  assert.throws(() => providerFromEnv({ AI_PROVIDER: "remote" }), /needs REPLICATE_API_TOKEN or OPENAI_API_KEY/);
  assert.throws(() => providerFromEnv({ AI_PROVIDER: "flux" }), /must be mock or remote/);
  const copyOnly = providerFromEnv({ AI_PROVIDER: "remote", OPENAI_API_KEY: "k" });
  assert.ok(copyOnly instanceof RemoteProvider);
  assert.equal(copyOnly.name, "openai:gpt-4o-mini");
  // Directions and (without a Replicate token) artwork stay on the deterministic grammar.
  const mock = new MockProvider();
  const dreq = { productName: "G", category: "food", brandPalette: [], toneWords: [], minimalism: 50, count: 6, baseSeed: 1 };
  assert.deepEqual(await copyOnly.generateDirections(dreq), await mock.generateDirections(dreq));
  assert.equal(await copyOnly.generatePanelArtwork(art), await mock.generatePanelArtwork(art));
  assert.equal(providerFromEnv({ AI_PROVIDER: "remote", REPLICATE_API_TOKEN: "t", REPLICATE_MODEL: "a/b" }).name, "replicate:a/b");
});
