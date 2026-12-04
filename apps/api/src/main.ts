import { initSentry } from "./sentry.ts";
import { providerFromEnv } from "@packforge/ai";
import { createApp } from "./app.ts";

initSentry("api");
// Fail at boot, not on the first request, when AI_PROVIDER is misconfigured.
const ai = providerFromEnv(process.env);
const port = Number(process.env.PORT ?? 4000);
const app = await createApp();
await app.listen(port);
console.log("PackForge API listening on http://localhost:" + port + " (auth: " + (process.env.AUTH_MODE ?? "none") + ", ai: " + ai.name
  + ", queue: " + (process.env.REDIS_URL ? "redis" : "inline") + ", storage: " + (process.env.S3_BUCKET ? "s3" : "inline") + ")");
