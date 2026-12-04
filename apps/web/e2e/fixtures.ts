// Shared API mocks for the AI generation specs (D69). The job socket is mocked
// with page.routeWebSocket, so the web client's real protocol code runs.
import type { Page, Request, WebSocketRoute } from "@playwright/test";

const MOTIFS = ["typographic", "geometric", "organic", "stripe", "frame"] as const;
export const DIRECTIONS = Array.from({ length: 8 }, (_, i) => ({
  id: "dir-" + i, name: "Direction " + i, rationale: "test rationale " + i, minimalism: i * 12,
  seed: 1000 + i, palette: ["#f2ead9", "#23301c", "#c96f4a"], motif: MOTIFS[i % MOTIFS.length],
}));
export const directionsResult = (creditsRemaining = 20) => ({ provider: "mock", directions: DIRECTIONS, creditsRemaining });

/** Answers POST /ai/directions inline (200) and records each request body. */
export async function mockDirectionsInline(page: Page, creditsRemaining = 20): Promise<Array<Record<string, unknown>>> {
  const bodies: Array<Record<string, unknown>> = [];
  await page.route("**/api/ai/directions", r => {
    bodies.push(r.request().postDataJSON() as Record<string, unknown>);
    return r.fulfill({ json: directionsResult(creditsRemaining) });
  });
  return bodies;
}

export const accepted = (jobId: string) => ({ status: 202, json: { jobId, state: "waiting", statusUrl: "/jobs/" + jobId } });

export interface SocketMock {
  /** Channels the page subscribed to, in order. */
  subscribed: string[];
  /** Resolves when the page has subscribed to the channel. */
  waitForSubscribe(channel: string): Promise<WebSocketRoute>;
  send(ws: WebSocketRoute, msg: Record<string, unknown>): void;
}

/** A job socket that answers auth with ready; the test drives everything after subscribe. */
export async function mockJobSocket(page: Page, orgId = "demo-org"): Promise<SocketMock> {
  const subscribed: string[] = [];
  const waiters = new Map<string, (ws: WebSocketRoute) => void>();
  const seen = new Map<string, WebSocketRoute>();
  await page.routeWebSocket("**/api/ws", ws => {
    ws.onMessage(raw => {
      const m = JSON.parse(String(raw)) as { type: string; channel?: string; headers?: Record<string, string> };
      if (m.type === "auth") ws.send(JSON.stringify({ type: "ready", orgId: m.headers?.["x-org-id"] ?? orgId }));
      if (m.type === "subscribe" && m.channel) {
        subscribed.push(m.channel);
        seen.set(m.channel, ws);
        waiters.get(m.channel)?.(ws);
      }
    });
  });
  return {
    subscribed,
    waitForSubscribe: channel => new Promise(resolve => {
      const ws = seen.get(channel);
      if (ws) resolve(ws); else waiters.set(channel, resolve);
    }),
    send: (ws, msg) => ws.send(JSON.stringify(msg)),
  };
}

export const body = (req: Request): Record<string, unknown> => req.postDataJSON() as Record<string, unknown>;
