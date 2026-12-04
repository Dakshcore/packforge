"use client";
// AI design directions from the API (POST /ai/directions, a queued job; D68, D69).
// Results are kept in sessionStorage per request, so reloading the gallery shows
// the same set instead of spending another generation. The direction picked in
// the gallery is handed to the editor the same way.
import type { DesignDirection, DirectionRequest } from "@packforge/ai";

export interface DirectionsResult { provider: string; directions: DesignDirection[]; creditsRemaining: number }
export interface ChosenDirection { direction: DesignDirection; productName: string }

const CACHE = "packforge.directions:";
const CHOSEN = "packforge.chosenDirection";

const key = (r: DirectionRequest): string =>
  CACHE + JSON.stringify([r.productName, r.category, r.minimalism, r.count, r.baseSeed, r.brandPalette, r.toneWords]);

function read<T>(k: string): T | null {
  try { const v = window.sessionStorage.getItem(k); return v ? (JSON.parse(v) as T) : null; } catch { return null; }
}
function write(k: string, v: unknown): void {
  try { window.sessionStorage.setItem(k, JSON.stringify(v)); } catch { /* storage full or disabled: only the cache is lost */ }
}

export const cachedDirections = (r: DirectionRequest): DirectionsResult | null => read<DirectionsResult>(key(r));
export const cacheDirections = (r: DirectionRequest, res: DirectionsResult): void => write(key(r), res);
export const chooseDirection = (c: ChosenDirection): void => write(CHOSEN, c);
export const chosenDirection = (): ChosenDirection | null => read<ChosenDirection>(CHOSEN);
