// Standalone job worker: `node dist/worker.js` with the same environment as the
// API (REDIS_URL required). Run API instances with QUEUE_WORKER=off to keep
// renders and exports off the request-serving processes.
import { NestFactory } from "@nestjs/core";
import { initSentry } from "./sentry.ts";
import { AppModule } from "./app.ts";

if (!process.env.REDIS_URL) throw new Error("the worker needs REDIS_URL");
if (process.env.QUEUE_WORKER === "off") throw new Error("QUEUE_WORKER=off disables the worker; unset it for this process");
initSentry("worker");
const ctx = await NestFactory.createApplicationContext(AppModule, { logger: ["error", "warn"] });
ctx.enableShutdownHooks();
console.log("PackForge worker consuming packforge-jobs (concurrency " + (process.env.QUEUE_CONCURRENCY || 2) + ")");
