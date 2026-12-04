// BullMQ job queue for exports, artwork renders and AI direction sets (B10,
// D67, D68). Off unless REDIS_URL is set; then work runs in a worker (in this
// process unless QUEUE_WORKER=off, or in `node dist/worker.js`). Callers either
// wait for the result (same response as inline mode) or get 202 with a job id
// to poll at GET /jobs/:id or follow on the job:{id} socket channel.
import { EventEmitter } from "node:events";
import { HttpException, Injectable, NotFoundException, type OnModuleDestroy, type OnModuleInit } from "@nestjs/common";
import { Job, Queue, QueueEvents, Worker } from "bullmq";
import * as Sentry from "@sentry/node";
import { Db } from "./common.ts";
import { Storage } from "./storage.ts";
import { runDirections, runExport, runRender, type DirectionsJob, type ExportJob, type Progress, type RenderJob, type ReportProgress } from "./work.ts";

const QUEUE = "packforge-jobs";
const env = (name: string): string => (process.env[name] ?? "").trim();
type JobName = "export" | "render" | "directions";
type JobData = ExportJob | RenderJob | DirectionsJob;
// What the socket forwards. Terminal events carry no payload: listeners read the
// org-scoped status, so a result never reaches a subscriber from another org.
export type JobEvent = { jobId: string; kind: "progress"; progress: Progress } | { jobId: string; kind: "completed" | "failed" };
// HTTP errors are results, not job failures: they are final and must keep their status.
type Outcome = { ok: true; value: Record<string, unknown> } | { ok: false; status: number; message: string };
export type RunResult = { queued: false; value: Record<string, unknown> } | { queued: true; jobId: string; state: string };

function unwrap(o: Outcome): Record<string, unknown> {
  if (!o.ok) throw new HttpException(o.message, o.status);
  return o.value;
}

@Injectable()
export class Jobs implements OnModuleInit, OnModuleDestroy {
  private queue: Queue | null = null;
  private events: QueueEvents | null = null;
  private worker: Worker | null = null;
  private readonly bus = new EventEmitter().setMaxListeners(0);

  constructor(private readonly db: Db, private readonly storage: Storage) {}

  get enabled(): boolean { return this.queue !== null; }

  async onModuleInit(): Promise<void> {
    const url = env("REDIS_URL");
    if (!url) return;
    const connection = { url };
    // QUEUE_PREFIX keeps separate stacks (tests, staging) apart on one Redis.
    const prefix = env("QUEUE_PREFIX") || "bull";
    this.queue = new Queue(QUEUE, {
      connection, prefix,
      defaultJobOptions: { attempts: 1, removeOnComplete: { age: 24 * 3600, count: 1000 }, removeOnFail: { age: 7 * 24 * 3600 } },
    });
    this.events = new QueueEvents(QUEUE, { connection, prefix });
    // QueueEvents reads the Redis event stream, so this sees jobs run by any worker process.
    this.events.on("progress", ({ jobId, data }) => {
      if (isProgress(data)) this.bus.emit("event", { jobId, kind: "progress", progress: data } satisfies JobEvent);
    });
    this.events.on("completed", ({ jobId }) => this.bus.emit("event", { jobId, kind: "completed" } satisfies JobEvent));
    this.events.on("failed", ({ jobId }) => this.bus.emit("event", { jobId, kind: "failed" } satisfies JobEvent));
    await Promise.all([this.queue.waitUntilReady(), this.events.waitUntilReady()]);
    if (env("QUEUE_WORKER") !== "off") {
      this.worker = new Worker(QUEUE, job => this.process(job.name as JobName, job.data as JobData, p => job.updateProgress(p)), {
        connection, prefix, concurrency: Number(env("QUEUE_CONCURRENCY") || 2),
      });
      this.worker.on("failed", (_job, err) => Sentry.captureException(err));
      await this.worker.waitUntilReady();
    }
  }

  async onModuleDestroy(): Promise<void> {
    await this.worker?.close();
    await this.events?.close();
    await this.queue?.close();
    this.storage.close();
  }

  // Every job event, from any worker. Returns the unsubscribe function.
  onEvent(listener: (e: JobEvent) => void): () => void {
    this.bus.on("event", listener);
    return () => { this.bus.off("event", listener); };
  }

  private async process(name: JobName, data: JobData, progress?: ReportProgress): Promise<Outcome> {
    try {
      const value = name === "export" ? await runExport(this.db, this.storage, data as ExportJob, progress)
        : name === "render" ? await runRender(this.db, data as RenderJob, progress)
        : await runDirections(this.db, data as DirectionsJob, progress);
      return { ok: true, value };
    } catch (e) {
      if (e instanceof HttpException) return { ok: false, status: e.getStatus(), message: e.message };
      throw e;
    }
  }

  // wait=true keeps the inline contract: the response carries the result. If the
  // job is still running after QUEUE_WAIT_MS the caller gets the job id instead.
  async run(name: JobName, data: JobData, wait: boolean): Promise<RunResult> {
    if (!this.queue || !this.events) return { queued: false, value: unwrap(await this.process(name, data)) };
    const job = await this.queue.add(name, data);
    if (wait) {
      try {
        return { queued: false, value: unwrap(await job.waitUntilFinished(this.events, Number(env("QUEUE_WAIT_MS") || 30000)) as Outcome) };
      } catch (e) {
        if (e instanceof HttpException) throw e;
        if ((await job.getState()) === "failed") throw new HttpException(name + " job failed: " + (e as Error).message, 500);
      }
    }
    return { queued: true, jobId: job.id!, state: await job.getState() };
  }

  async status(jobId: string, orgId: string): Promise<Record<string, unknown>> {
    if (!this.queue) throw new NotFoundException("job queue is not configured (REDIS_URL); work runs inline");
    const job = await Job.fromId(this.queue, jobId);
    if (!job || (job.data as JobData).ctx.orgId !== orgId) throw new NotFoundException("job not found");
    const state = await job.getState();
    const base = { id: job.id, name: job.name, state, ...(isProgress(job.progress) ? { progress: job.progress } : {}) };
    if (state === "failed") return { ...base, error: { status: 500, message: job.failedReason } };
    if (state !== "completed") return base;
    const o = job.returnvalue as Outcome;
    return o.ok ? { ...base, result: o.value } : { ...base, state: "failed", error: { status: o.status, message: o.message } };
  }
}

function isProgress(v: unknown): v is Progress {
  return typeof v === "object" && v !== null && typeof (v as Progress).stage === "string" && typeof (v as Progress).percent === "number";
}
