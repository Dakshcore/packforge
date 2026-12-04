"use client";
// Thin client for apps/api, reached through the /api rewrite in next.config.mjs.
// With NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY set, requests carry the Clerk session token.
// Without it they carry the API's dev-header identity (development only).
import { useCallback, useEffect, useState } from "react";

export interface Identity { userId: string; orgId: string; role: "Owner" | "Editor" | "Viewer" }
const KEY = "packforge.devIdentity";
const DEFAULT: Identity = { userId: "demo-user", orgId: "demo-org", role: "Owner" };

export function getIdentity(): Identity {
  if (typeof window === "undefined") return DEFAULT;
  try { return { ...DEFAULT, ...(JSON.parse(window.localStorage.getItem(KEY) ?? "{}") as Partial<Identity>) }; } catch { return DEFAULT; }
}
export function setIdentity(id: Identity): void {
  window.localStorage.setItem(KEY, JSON.stringify(id));
}

// True when the app was built with a Clerk publishable key. The API must then run with AUTH_MODE=clerk.
export const CLERK_ENABLED = Boolean(process.env.NEXT_PUBLIC_CLERK_PUBLISHABLE_KEY);

type ClerkGlobal = { loaded?: boolean; session?: { getToken(): Promise<string | null> } | null };
// ClerkProvider puts the loaded client on window.Clerk. Wait for it, then ask for a fresh token.
async function clerkToken(): Promise<string | null> {
  const w = window as unknown as { Clerk?: ClerkGlobal };
  for (let i = 0; i < 100 && !w.Clerk?.loaded; i++) await new Promise(r => setTimeout(r, 50));
  return (await w.Clerk?.session?.getToken()) ?? null;
}
export async function authHeaders(): Promise<Record<string, string>> {
  if (!CLERK_ENABLED) {
    const id = getIdentity();
    return { "x-user-id": id.userId, "x-org-id": id.orgId, "x-role": id.role };
  }
  const token = await clerkToken();
  if (!token) throw new ApiError(401, "Sign in to continue.", null);
  return { authorization: "Bearer " + token };
}

export class ApiError extends Error {
  constructor(public status: number, message: string, public data: unknown) { super(message); }
}

export async function api<T>(method: "GET" | "POST", path: string, body?: unknown): Promise<T> {
  const auth = await authHeaders();
  let res: Response;
  try {
    res = await fetch("/api" + path, {
      method,
      headers: { ...auth, ...(body === undefined ? {} : { "content-type": "application/json" }) },
      ...(body === undefined ? {} : { body: JSON.stringify(body) }),
    });
  } catch {
    throw new ApiError(0, "Cannot reach the API. Is it running?", null);
  }
  const text = await res.text();
  let data: unknown = null;
  try { data = text ? JSON.parse(text) : null; } catch { data = text; }
  if (!res.ok) {
    const m = (data as { message?: unknown } | null)?.message;
    const message = typeof m === "string" ? m : res.status >= 500 && typeof data === "string" ? "Cannot reach the API. Is it running?" : "Request failed (" + res.status + ")";
    throw new ApiError(res.status, message, data);
  }
  return data as T;
}

export const errorText = (e: unknown): string => (e instanceof Error ? e.message : String(e));

// Loads data on mount and whenever `key` changes; `reload` refetches.
export function useLoad<T>(load: () => Promise<T>, key: string): { data: T | null; error: string | null; loading: boolean; reload: () => void } {
  const [state, setState] = useState<{ data: T | null; error: string | null; loading: boolean }>({ data: null, error: null, loading: true });
  const [tick, setTick] = useState(0);
  useEffect(() => {
    let live = true;
    setState(s => ({ ...s, loading: true }));
    load().then(
      data => { if (live) setState({ data, error: null, loading: false }); },
      e => { if (live) setState({ data: null, error: errorText(e), loading: false }); },
    );
    return () => { live = false; };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [key, tick]);
  const reload = useCallback(() => setTick(t => t + 1), []);
  return { ...state, reload };
}

// ---- response shapes (mirrors apps/api) ----
export interface DesignDoc {
  id: string; projectId: string; templateCode: string; params: Record<string, number>;
  panels: Array<{ panelId: string; texts: Array<{ id: string; role: string; text: string }>; graphics: unknown[]; finishes: unknown[] }>;
  materials: { substrate: string; gsm: number }; version: number; versionHash: string; parentVersionHash?: string;
}
export interface DesignRes { id: string; projectId: string; document: DesignDoc }
export interface Finding { rule: string; severity: "BLOCKER" | "WARN" | "INFO"; message: string; elementId?: string }
export interface ComplianceRow {
  id: string; designVersionHash: string; rulesetVersion: string; createdAt: string; approvedAt: string | null; approvedByUserId: string | null;
  report: { jurisdiction: string; category: string; findings: Finding[]; drafted: Array<{ role: string; text: string }> };
}
export interface PreflightRow {
  id: string; designVersionHash: string; overallPass: boolean; createdAt: string;
  report: { checks: Array<{ rule: string; severity: string; state: string; detail: string; elementId?: string }> };
}
export interface Factory {
  id: string; legalName: string; gstin: string; location: { city: string; state: string; lat: number; lng: number };
  processes: string[]; substrates: string[]; maxSheetSizeMm: { w: number; h: number }; minQty: number; certifications: string[];
  finishes: string[]; leadTimeDays: number; rating: number; capacityPerMonth: number; dielineFamilies: string[]; status: string; description?: string;
}
export interface Match { factory: Factory; score: number; eligible: boolean; reasons: string[]; disqualifications: string[]; explanation: string }
export interface Quote { id: string; rfqId: string; factoryId: string; unitPriceInr: number; toolingCostInr: number; leadTimeDays: number; sampleCostInr: number; terms: string; status: string }
export interface Rfq { id: string; designVersionHash: string; qty: number; targetUnitPriceInr?: number; deadlineIso: string; questions: string[]; invitedFactoryIds: string[]; status: string; quotes?: Quote[] }

export const inr = (n: number): string => "Rs. " + n.toLocaleString("en-IN", { maximumFractionDigits: 2 });
export const shortHash = (h: string): string => (h.length > 10 ? h.slice(0, 10) : h);
