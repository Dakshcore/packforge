"use client";
// Directions gallery (screen 4): 6-10 directions spanning the style axis, live
// SVG thumbnails, one-line rationale, regenerate. Directions come from the API
// (POST /ai/directions), which runs them as a queued job and charges a
// generation; the page follows the job's progress (D68, D69). The request lives
// in the URL and its result in sessionStorage, so a reload costs nothing.
// Thumbnails are local previews of each direction's palette, motif and seed
// (MockProvider, free); the editor generates real panel artwork through the API.
import { Suspense, useEffect, useMemo, useRef, useState } from "react";
import { useRouter, useSearchParams } from "next/navigation";
import { MockProvider, type DesignDirection, type DirectionRequest } from "@packforge/ai";
import { COST_PER_ACTION } from "@packforge/collab";
import { ApiError, errorText } from "../../../lib/api";
import { runJob, stageText, type JobProgress } from "../../../lib/jobs";
import { cacheDirections, cachedDirections, chooseDirection, type DirectionsResult } from "../../../lib/directions";

const PALETTE = ["#f2ead9", "#23301c", "#c96f4a"];
const TONE = ["warm", "honest"];
const COUNT = 8;
const FIRST_SEED = 1000;

function Thumb({ dir, w, h }: { dir: DesignDirection; w: number; h: number }) {
  const [svg, setSvg] = useState("");
  useEffect(() => {
    let alive = true;
    new MockProvider().generatePanelArtwork({ direction: dir, panelId: "front", role: "body", widthMm: w, heightMm: h, productName: "P" }).then(s => { if (alive) setSvg(s); });
    return () => { alive = false; };
  }, [dir, w, h]);
  return <div dangerouslySetInnerHTML={{ __html: svg }} style={{ width: "100%", aspectRatio: w + "/" + h, borderRadius: 6, overflow: "hidden" }} />;
}

function intParam(v: string | null, min: number, max: number, fallback: number): number {
  const n = v === null ? NaN : Number(v);
  return Number.isInteger(n) && n >= min && n <= max ? n : fallback;
}

function GalleryInner() {
  const params = useSearchParams();
  const router = useRouter();
  const name = params.get("name") || "Your product";
  const category = params.get("category") || "food";
  const minimalism = intParam(params.get("minimalism"), 0, 100, 50);
  const seed = intParam(params.get("seed"), 0, 1_000_000_000, FIRST_SEED);
  const request = useMemo<DirectionRequest>(() => ({
    productName: name, category, brandPalette: PALETTE, toneWords: TONE, minimalism, count: COUNT, baseSeed: seed,
  }), [name, category, minimalism, seed]);
  const reqKey = JSON.stringify(request);

  const [result, setResult] = useState<{ key: string; res: DirectionsResult } | null>(null);
  const [failure, setFailure] = useState<{ key: string; status: number; message: string } | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const [attempt, setAttempt] = useState(0);
  const [draft, setDraft] = useState(minimalism);
  useEffect(() => setDraft(minimalism), [minimalism]);

  // One job per request: the ref survives React's double-run of effects in
  // development, and results for a request the page has moved away from are
  // cached but not shown.
  const started = useRef<string | null>(null);
  const current = useRef(reqKey);
  current.current = reqKey;
  useEffect(() => {
    const cached = cachedDirections(request);
    if (cached) { setResult({ key: reqKey, res: cached }); return; }
    if (started.current === reqKey) return;
    started.current = reqKey;
    setProgress(null);
    runJob<DirectionsResult>("/ai/directions", { ...request }, p => { if (current.current === reqKey) setProgress(p); }).then(
      res => {
        cacheDirections(request, res);
        if (current.current === reqKey) setResult({ key: reqKey, res });
      },
      e => {
        started.current = null;
        if (current.current === reqKey) setFailure({ key: reqKey, status: e instanceof ApiError ? e.status : 0, message: errorText(e) });
      },
    );
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [reqKey, attempt]);

  const shown = result?.key === reqKey ? result.res : null;
  const failed = failure?.key === reqKey ? failure : null;
  const busy = !shown && !failed;
  const cost = COST_PER_ACTION.generation;

  const regenerate = () => {
    const q = new URLSearchParams(params.toString());
    q.set("minimalism", String(draft));
    q.set("seed", String(seed + 7));
    router.replace("/brief/directions?" + q.toString());
  };
  const retry = () => { setFailure(null); setAttempt(a => a + 1); };
  const open = (d: DesignDirection) => { chooseDirection({ direction: d, productName: name }); router.push("/design/edit"); };

  return (
    <main style={{ maxWidth: 1100, margin: "0 auto", padding: 24 }}>
      <h1>Design directions for {name}</h1>
      <div style={{ display: "flex", flexWrap: "wrap", gap: 12, alignItems: "center", margin: "12px 0" }}>
        <label>Style axis: minimal{" "}
          <input type="range" min={0} max={100} value={draft} aria-label="Minimalism" onChange={(e) => setDraft(Number(e.target.value))} /> maximalist
        </label>
        <button onClick={regenerate} disabled={busy}>Regenerate ({cost} credits)</button>
        {shown && <span style={{ fontSize: 13, opacity: 0.7 }} data-testid="directions-meta">
          {shown.provider} provider. {shown.creditsRemaining} credits left.
        </span>}
      </div>
      {busy && <p role="status" data-testid="directions-status">{progress ? stageText(progress) : "Queued"}</p>}
      {failed && (
        <div role="alert" style={{ color: "#a00", margin: "12px 0" }}>
          <p>Could not generate directions: {failed.message}</p>
          {failed.status === 402
            ? <p><a href="/billing">Buy credits or change plan</a></p>
            : <button onClick={retry}>Try again</button>}
        </div>
      )}
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(220px,1fr))", gap: 16 }}>
        {(shown?.directions ?? []).map((d) => (
          <div key={d.id} data-testid="direction-card" style={{ border: "1px solid #ddd", borderRadius: 8, padding: 10 }}>
            <Thumb dir={d} w={90} h={150} />
            <h3 style={{ margin: "8px 0 2px", fontSize: 15 }}>{d.name}</h3>
            <p style={{ fontSize: 12, opacity: 0.7, minHeight: 32 }}>{d.rationale}</p>
            <button style={{ width: "100%" }} onClick={() => open(d)}>Open in editor</button>
          </div>
        ))}
      </div>
    </main>
  );
}

export default function DirectionsPage() {
  return <Suspense fallback={<main style={{ padding: 24 }}>Loading directions...</main>}><GalleryInner /></Suspense>;
}
