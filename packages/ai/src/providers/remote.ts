// Remote AI adapters: Replicate (Flux) for panel artwork and an OpenAI-compatible
// chat endpoint for copy, with schema-checked JSON. Direction sets stay on the
// deterministic grammar of the mock provider, so the style axis is identical
// whichever backend renders the artwork. Remote failures are thrown, never
// replaced with placeholder output.
import type { AiProvider, ArtworkRequest, CopyRequest, DesignDirection, DirectionRequest } from "../provider.ts";
import { MockProvider } from "../mock-provider.ts";
import { styleTraits } from "../prompts.ts";

export type FetchLike = (url: string, init?: RequestInit) => Promise<Response>;
type Env = Record<string, string | undefined>;

const MOTIF_STYLE: Record<DesignDirection["motif"], string> = {
  typographic: "typography-led graphic layout",
  geometric: "geometric abstract shapes",
  organic: "botanical organic illustration",
  stripe: "bold stripe pattern",
  frame: "decorative border frame",
};

export function artworkPrompt(req: ArtworkRequest): string {
  const traits = styleTraits(req.direction.minimalism);
  const palette = req.direction.palette.length > 0 ? req.direction.palette.join(", ") : "brand neutrals";
  return "Packaging panel artwork for " + req.productName + " (" + req.role + " panel). " +
    MOTIF_STYLE[req.direction.motif] + ". " + traits.promptFragment + ". Palette strictly: " + palette +
    ". Flat vector illustration, print-ready, no text, no logos, no watermarks.";
}

const MAX_IMAGE_BYTES = 15 * 1024 * 1024;
function base64(bytes: Uint8Array): string {
  let bin = "";
  for (let i = 0; i < bytes.length; i += 0x8000) bin += String.fromCharCode(...bytes.subarray(i, i + 0x8000));
  return btoa(bin);
}

export interface ReplicateOptions { token: string; model?: string; fetch?: FetchLike; pollMs?: number; timeoutMs?: number }
interface Prediction { id: string; status: string; output?: string | string[] | null; error?: string | null; urls?: { get?: string } }

export class ReplicateArtwork {
  readonly model: string;
  private readonly token: string;
  private readonly fetch: FetchLike;
  private readonly pollMs: number;
  private readonly timeoutMs: number;
  constructor(o: ReplicateOptions) {
    if (!o.token) throw new Error("Replicate token is empty");
    this.token = o.token;
    this.model = o.model ?? "black-forest-labs/flux-schnell";
    this.fetch = o.fetch ?? ((u, i) => fetch(u, i));
    this.pollMs = o.pollMs ?? 1500;
    this.timeoutMs = o.timeoutMs ?? 120000;
  }

  private async predict(input: Record<string, unknown>): Promise<string> {
    const auth = { Authorization: "Bearer " + this.token };
    const res = await this.fetch("https://api.replicate.com/v1/models/" + this.model + "/predictions", {
      method: "POST", headers: { ...auth, "Content-Type": "application/json", Prefer: "wait=60" }, body: JSON.stringify({ input }),
    });
    if (!res.ok) throw new Error("Replicate rejected the prediction: HTTP " + res.status);
    let pred = (await res.json()) as Prediction;
    const t0 = Date.now();
    while (pred.status === "starting" || pred.status === "processing") {
      if (Date.now() - t0 > this.timeoutMs) throw new Error("Replicate prediction timed out after " + this.timeoutMs + " ms");
      await new Promise(r => setTimeout(r, this.pollMs));
      const poll = await this.fetch(pred.urls?.get ?? "https://api.replicate.com/v1/predictions/" + pred.id, { headers: auth });
      if (!poll.ok) throw new Error("Replicate poll failed: HTTP " + poll.status);
      pred = (await poll.json()) as Prediction;
    }
    if (pred.status !== "succeeded") throw new Error("Replicate prediction " + pred.status + (pred.error ? ": " + pred.error : ""));
    const out = Array.isArray(pred.output) ? pred.output[0] : pred.output;
    if (!out) throw new Error("Replicate returned no output");
    return out;
  }

  // Returns an SVG with the image embedded as a data URI: Replicate's output
  // URLs expire, so the artwork must not depend on them.
  async generate(req: ArtworkRequest): Promise<string> {
    const url = await this.predict({ prompt: artworkPrompt(req), num_outputs: 1, output_format: "png", seed: req.direction.seed % 2147483647 });
    const img = await this.fetch(url);
    if (!img.ok) throw new Error("could not download Replicate output: HTTP " + img.status);
    const type = img.headers.get("content-type") ?? "";
    if (!type.startsWith("image/")) throw new Error("Replicate output is not an image (" + (type || "no content-type") + ")");
    const bytes = new Uint8Array(await img.arrayBuffer());
    if (bytes.length > MAX_IMAGE_BYTES) throw new Error("Replicate image is larger than " + MAX_IMAGE_BYTES + " bytes");
    const w = Math.round(req.widthMm * 4), h = Math.round(req.heightMm * 4);
    return "<svg xmlns=\"http://www.w3.org/2000/svg\" width=\"" + req.widthMm + "mm\" height=\"" + req.heightMm + "mm\" viewBox=\"0 0 " + w + " " + h + "\">" +
      "<image href=\"data:" + type.split(";")[0] + ";base64," + base64(bytes) + "\" width=\"" + w + "\" height=\"" + h + "\" preserveAspectRatio=\"xMidYMid slice\"/></svg>";
  }
}

export interface OpenAIOptions { apiKey: string; baseUrl?: string; model?: string; fetch?: FetchLike }
const COPY_MAX: Record<CopyRequest["kind"], number> = { tagline: 60, story: 400, "ingredients-format": 400 };

export class OpenAICopywriter {
  readonly model: string;
  private readonly apiKey: string;
  private readonly baseUrl: string;
  private readonly fetch: FetchLike;
  constructor(o: OpenAIOptions) {
    if (!o.apiKey) throw new Error("OpenAI API key is empty");
    this.apiKey = o.apiKey;
    this.baseUrl = (o.baseUrl ?? "https://api.openai.com/v1").replace(/\/$/, "");
    this.model = o.model ?? "gpt-4o-mini";
    this.fetch = o.fetch ?? ((u, i) => fetch(u, i));
  }

  async generate(req: CopyRequest): Promise<string[]> {
    const max = COPY_MAX[req.kind];
    const schema = {
      type: "object", additionalProperties: false, required: ["items"],
      properties: { items: { type: "array", items: { type: "string" } } },
    };
    const res = await this.fetch(this.baseUrl + "/chat/completions", {
      method: "POST",
      headers: { Authorization: "Bearer " + this.apiKey, "Content-Type": "application/json" },
      body: JSON.stringify({
        model: this.model,
        response_format: { type: "json_schema", json_schema: { name: "copy_batch", strict: true, schema } },
        messages: [
          { role: "system", content: "You write packaging copy. Kind: " + req.kind + ". Tone: " + (req.toneWords.join(", ") || "clean") +
            ". Return exactly " + req.count + " items, each at most " + max + " characters. No health or medical claims." },
          { role: "user", content: req.productName },
        ],
      }),
    });
    if (!res.ok) throw new Error("copy model rejected the request: HTTP " + res.status);
    const data = (await res.json()) as { choices?: Array<{ message?: { content?: string; refusal?: string | null } }> };
    const msg = data.choices?.[0]?.message;
    if (msg?.refusal) throw new Error("copy model refused: " + msg.refusal);
    let items: unknown;
    try { items = (JSON.parse(msg?.content ?? "") as { items?: unknown }).items; } catch { throw new Error("copy model returned invalid JSON"); }
    if (!Array.isArray(items) || !items.every(s => typeof s === "string" && s.trim().length > 0)) throw new Error("copy model returned malformed items");
    const out = (items as string[]).map(s => s.trim());
    if (out.length < req.count) throw new Error("copy model returned " + out.length + " items, expected " + req.count);
    const tooLong = out.slice(0, req.count).find(s => s.length > max);
    if (tooLong) throw new Error("copy model returned an item longer than " + max + " characters");
    return out.slice(0, req.count);
  }
}

// Directions from the deterministic grammar; artwork and copy from the remote
// backends that are configured, otherwise from the base provider.
export class RemoteProvider implements AiProvider {
  readonly name: string;
  private readonly base: AiProvider;
  private readonly artwork: ReplicateArtwork | undefined;
  private readonly copy: OpenAICopywriter | undefined;
  constructor(o: { artwork?: ReplicateArtwork; copy?: OpenAICopywriter; base?: AiProvider }) {
    if (!o.artwork && !o.copy) throw new Error("RemoteProvider needs at least one remote backend");
    this.base = o.base ?? new MockProvider();
    this.artwork = o.artwork;
    this.copy = o.copy;
    this.name = [o.artwork ? "replicate:" + o.artwork.model : "", o.copy ? "openai:" + o.copy.model : ""].filter(Boolean).join("+");
  }
  generateDirections(req: DirectionRequest): Promise<DesignDirection[]> { return this.base.generateDirections(req); }
  generatePanelArtwork(req: ArtworkRequest): Promise<string> { return this.artwork ? this.artwork.generate(req) : this.base.generatePanelArtwork(req); }
  generateCopy(req: CopyRequest): Promise<string[]> { return this.copy ? this.copy.generate(req) : this.base.generateCopy(req); }
}

// AI_PROVIDER=mock (default) or remote. "remote" needs REPLICATE_API_TOKEN
// and/or OPENAI_API_KEY; a missing key is a configuration error, not a reason
// to fall back to the mock silently.
export function providerFromEnv(env: Env, fetchImpl?: FetchLike): AiProvider {
  const name = env.AI_PROVIDER || "mock";
  if (name === "mock") return new MockProvider();
  if (name !== "remote") throw new Error("AI_PROVIDER must be mock or remote, got " + name);
  const f = fetchImpl ? { fetch: fetchImpl } : {};
  const artwork = env.REPLICATE_API_TOKEN ? new ReplicateArtwork({ token: env.REPLICATE_API_TOKEN, ...(env.REPLICATE_MODEL ? { model: env.REPLICATE_MODEL } : {}), ...f }) : undefined;
  const copy = env.OPENAI_API_KEY
    ? new OpenAICopywriter({ apiKey: env.OPENAI_API_KEY, ...(env.OPENAI_BASE_URL ? { baseUrl: env.OPENAI_BASE_URL } : {}), ...(env.OPENAI_MODEL ? { model: env.OPENAI_MODEL } : {}), ...f })
    : undefined;
  if (!artwork && !copy) throw new Error("AI_PROVIDER=remote needs REPLICATE_API_TOKEN or OPENAI_API_KEY");
  return new RemoteProvider({ ...(artwork ? { artwork } : {}), ...(copy ? { copy } : {}) });
}
