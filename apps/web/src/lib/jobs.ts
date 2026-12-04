"use client";
// Long-running API work (exports, artwork, AI directions; D68). The request is
// sent with async: true. Inline mode answers with the result at once; queued
// mode answers 202 + job id, and the job is followed on the API socket's
// job:{id} channel, or by polling GET /jobs/:id when the socket is unavailable.
import { ApiError, api, authHeaders } from "./api";

export interface JobProgress { stage: string; percent: number }
interface Accepted { jobId: string; state: string; statusUrl: string }
interface JobStatus { id: string; state: string; progress?: JobProgress; result?: unknown; error?: { status: number; message: string } }

const TIMEOUT_MS = 10 * 60 * 1000;
const POLL_MS = 1000;
const isAccepted = (v: unknown): v is Accepted => typeof v === "object" && v !== null && typeof (v as Accepted).jobId === "string" && typeof (v as Accepted).statusUrl === "string";

// NEXT_PUBLIC_API_WS_URL points at the API socket (ws://host:4000/ws) when the
// web server cannot proxy WebSocket upgrades; the default goes through /api.
function socketUrl(): string {
  const configured = process.env.NEXT_PUBLIC_API_WS_URL;
  if (configured) return configured;
  return (window.location.protocol === "https:" ? "wss:" : "ws:") + "//" + window.location.host + "/api/ws";
}

function settle<T>(s: JobStatus): T {
  if (s.state === "completed") return s.result as T;
  throw new ApiError(s.error?.status ?? 500, s.error?.message ?? "job failed", s);
}

async function poll<T>(jobId: string, onProgress: (p: JobProgress) => void, deadline: number): Promise<T> {
  while (Date.now() < deadline) {
    const s = await api<JobStatus>("GET", "/jobs/" + jobId);
    if (s.progress) onProgress(s.progress);
    if (s.state === "completed" || s.state === "failed") return settle<T>(s);
    await new Promise(r => setTimeout(r, POLL_MS));
  }
  throw new ApiError(0, "The job is still running. Check again later.", { jobId });
}

// Resolves with the job result. Falls back to polling if the socket fails at any point
// before the job ends; the poll reads the same org-scoped status.
export async function followJob<T>(jobId: string, onProgress: (p: JobProgress) => void): Promise<T> {
  const deadline = Date.now() + TIMEOUT_MS;
  const headers = await authHeaders();
  const viaSocket = new Promise<T>((resolve, reject) => {
    let ws: WebSocket;
    try { ws = new WebSocket(socketUrl()); } catch (e) { reject(e); return; }
    const channel = "job:" + jobId;
    let finished = false;
    const end = (fn: () => void) => { if (!finished) { finished = true; fn(); ws.close(); } };
    const timer = setTimeout(() => end(() => reject(new Error("socket timeout"))), TIMEOUT_MS);
    ws.onopen = () => ws.send(JSON.stringify({ type: "auth", headers }));
    ws.onerror = () => end(() => reject(new Error("socket error")));
    ws.onclose = () => end(() => reject(new Error("socket closed")));
    ws.onmessage = ev => {
      let m: { type?: string; channel?: string; data?: unknown; message?: string };
      try { m = JSON.parse(String(ev.data)) as typeof m; } catch { return; }
      if (m.type === "ready") { ws.send(JSON.stringify({ type: "subscribe", channel })); return; }
      if (m.channel !== channel && m.type !== "error") return;
      if (m.type === "progress") onProgress(m.data as JobProgress);
      else if (m.type === "snapshot") { const p = (m.data as JobStatus).progress; if (p) onProgress(p); }
      else if (m.type === "completed" || m.type === "failed") {
        clearTimeout(timer);
        const s = m.data as JobStatus;
        end(() => { try { resolve(settle<T>(s)); } catch (e) { reject(e); } });
      } else if (m.type === "error") end(() => reject(new Error(m.message ?? "socket error")));
    };
  });
  try {
    return await viaSocket;
  } catch (e) {
    if (e instanceof ApiError) throw e; // the job itself failed
    return poll<T>(jobId, onProgress, deadline);
  }
}

// POSTs with async: true and returns the result, following the job when one is queued.
export async function runJob<T>(path: string, body: Record<string, unknown>, onProgress: (p: JobProgress) => void): Promise<T> {
  const r = await api<T | Accepted>("POST", path, { ...body, async: true });
  if (!isAccepted(r)) return r as T;
  return followJob<T>(r.jobId, onProgress);
}

const STAGE_TEXT: Record<string, string> = {
  loading: "Loading the design", rendering: "Building the file", converting: "Converting to PDF/X-4",
  storing: "Storing the file", saving: "Saving", generating: "Generating",
};
export const stageText = (p: JobProgress): string => (STAGE_TEXT[p.stage] ?? p.stage) + " (" + p.percent + "%)";
