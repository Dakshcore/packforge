"use client";
// Design workspace (screen 5): 2D canvas <-> 3D toggle, panel inspector,
// undo/redo. Demo wires STE with the direction picked in the gallery (or a
// demo direction). Panel artwork is SVG, edited in Konva through the bridge in
// @packforge/ai and shown on the 3D fold preview as a texture. The first
// artwork is a free local preview (MockProvider); "Generate" asks the API's
// provider for real artwork as queued /ai/artwork jobs, one per panel, and
// applies the results as one undo step (D69).
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import dynamic from "next/dynamic";
import { instantiate } from "@packforge/dielines";
import { createDesignDocument, stampHash, type DesignDocument } from "@packforge/shared";
import { placeMandatoryElements } from "@packforge/layout";
import { MockProvider, composeSheetSvg, panelBox, svgNum, type ArtworkRequest, type DesignDirection } from "@packforge/ai";
import type { PanelGraph } from "@packforge/dielines";
import { COST_PER_ACTION } from "@packforge/collab";
import { errorText } from "../../../lib/api";
import { runJob, stageText, type JobProgress } from "../../../lib/jobs";
import { chosenDirection } from "../../../lib/directions";
import { createEditorStore } from "../../../editor/store";
import type { EditorStore } from "../../../editor/store";
import { editArtNode, findArtNode } from "../../../editor/art";
// Konva needs the browser canvas, so the 2D editor is loaded client-side only.
const DocumentCanvas = dynamic(() => import("../../../editor/DocumentCanvas").then(m => m.DocumentCanvas), { ssr: false });
function useEditor(store: EditorStore) {
  return useSyncExternalStore(store.subscribe, store.getState, store.getState);
}
import { FoldViewer } from "../../../components/viewer/FoldViewer";

const DEMO_DIRECTION: DesignDirection = {
  id: "dir-demo", name: "Bold Bloom", rationale: "geometric-led, balanced ornament",
  minimalism: 60, seed: 42, palette: ["#f2ead9", "#23301c", "#c96f4a"], motif: "geometric",
};
const DEMO_PRODUCT = "Ashwagandha Gummies";

type Panel = PanelGraph["panels"][number];
const sentence = (t: string): string => (/[.!?]$/.test(t) ? t : t + ".");
interface ArtworkRes { provider: string; panelId: string; svg: string; creditsRemaining: number }
interface GenState { busy: boolean; total: number; done: number; progress: JobProgress | null; message: string | null; failed: boolean }

const artworkRequest = (p: Panel, direction: DesignDirection, productName: string): ArtworkRequest => {
  const pb = panelBox(p);
  return { direction, panelId: p.id, role: p.role, widthMm: Math.round(pb.w * 100) / 100, heightMm: Math.round(pb.h * 100) / 100, productName };
};

function buildDoc(graph: PanelGraph, productName: string): DesignDocument {
  const doc = createDesignDocument("demo-doc", "demo-project", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
  const texts = placeMandatoryElements(graph, { fontFamily: "Inter", overrides: { brand: "ACME", "product-name": productName } });
  const byPanel = new Map<string, typeof texts>();
  for (const t of texts) {
    const pid = t.id.split("-").slice(1, -1).join("-");
    const arr = byPanel.get(pid) ?? [];
    arr.push(t); byPanel.set(pid, arr);
  }
  doc.panels = graph.panels.map((p) => ({ panelId: p.id, graphics: [], texts: byPanel.get(p.id) ?? [], finishes: [] }));
  doc.versionHash = stampHash(doc);
  return doc;
}

export default function EditPage() {
  const graph = useMemo(() => instantiate("STE", { L: 90, W: 40, H: 150 }).graph, []);
  const storeRef = useRef<ReturnType<typeof createEditorStore> | null>(null);
  if (!storeRef.current) storeRef.current = createEditorStore(buildDoc(graph, DEMO_PRODUCT));
  const store = storeRef.current!;
  const s = useEditor(store);
  const [mode, setMode] = useState<"2d" | "3d">("2d");
  // The gallery's pick lives in sessionStorage, so it is read after mount.
  const [design, setDesign] = useState<{ direction: DesignDirection; productName: string }>({ direction: DEMO_DIRECTION, productName: DEMO_PRODUCT });
  const [gen, setGen] = useState<GenState>({ busy: false, total: 0, done: 0, progress: null, message: null, failed: false });

  // Preview one artwork layer per panel with the local mock provider, then
  // load it as the starting document rather than an undoable edit.
  useEffect(() => {
    let alive = true;
    const chosen = chosenDirection() ?? { direction: DEMO_DIRECTION, productName: DEMO_PRODUCT };
    setDesign(chosen);
    const provider = new MockProvider();
    const base = chosen.productName === DEMO_PRODUCT ? store.getState().doc : buildDoc(graph, chosen.productName);
    Promise.all(graph.panels.map(async (p) => {
      const svg = await provider.generatePanelArtwork(artworkRequest(p, chosen.direction, chosen.productName));
      return [p.id, svg] as const;
    })).then((arts) => {
      if (!alive) return;
      const art = new Map(arts);
      const doc: DesignDocument = JSON.parse(JSON.stringify(base));
      for (const pa of doc.panels) {
        const svg = art.get(pa.panelId);
        if (svg) pa.graphics = [{ id: "art-" + pa.panelId, kind: "svg", svg, source: "ai" }];
      }
      doc.versionHash = stampHash(doc);
      store.load(doc);
    });
    return () => { alive = false; };
  }, [graph, store]);

  // Real artwork from the API, one queued job per panel. Panels that succeed are
  // applied together; a failure (for example 402 when credits run out part way)
  // is reported with the count.
  const generate = async (panels: Panel[]) => {
    if (gen.busy || panels.length === 0) return;
    const one = panels.length === 1;
    setGen({ busy: true, total: panels.length, done: 0, progress: null, message: null, failed: false });
    const results = await Promise.allSettled(panels.map(p =>
      runJob<ArtworkRes>("/ai/artwork", { ...artworkRequest(p, design.direction, design.productName) }, prog => { if (one) setGen(g => ({ ...g, progress: prog })); })
        .finally(() => setGen(g => ({ ...g, done: g.done + 1 })))));
    const ok = results.flatMap(r => (r.status === "fulfilled" ? [r.value] : []));
    const errors = results.flatMap(r => (r.status === "rejected" ? [errorText(r.reason)] : []));
    store.replacePanelArt(ok.map(r => ({ panelId: r.panelId, svg: r.svg })));
    const left = ok.length ? Math.min(...ok.map(r => r.creditsRemaining)) : null;
    const parts = [
      ok.length ? "Generated " + ok.length + " of " + panels.length + " panel" + (panels.length === 1 ? "" : "s") + " with the " + (ok[0]?.provider ?? "") + " provider." : "",
      errors.length ? errors.length + " failed: " + sentence(errors[0] ?? "") : "",
      left !== null ? left + " credits left." : "",
    ];
    setGen({ busy: false, total: panels.length, done: panels.length, progress: null, message: parts.filter(Boolean).join(" "), failed: errors.length > 0 });
  };
  const activePanel = graph.panels.find(p => p.id === s.activePanelId) ?? null;
  const renderCost = COST_PER_ACTION.render;

  const artLayers = s.doc.panels.reduce((n, p) => n + p.graphics.filter(g => g.kind === "svg" && g.svg).length, 0);
  const sheetSvg = useMemo(() => (mode === "3d" && artLayers > 0 ? composeSheetSvg(graph, s.doc.panels) : undefined), [mode, artLayers, graph, s.doc]);
  const artNode = findArtNode(s.doc, s.selectedId);
  return (
    <main style={{ display: "grid", gridTemplateRows: "auto 1fr", height: "100vh" }}>
      <header style={{ display: "flex", gap: 8, alignItems: "center", padding: "8px 12px", borderBottom: "1px solid #ddd" }}>
        <strong>PackForge</strong><span style={{ opacity: 0.6 }} data-testid="doc-version">v{s.doc.version} · {s.doc.versionHash}</span>
        <button onClick={() => setMode(mode === "2d" ? "3d" : "2d")}>{mode === "2d" ? "3D view" : "2D edit"}</button>
        <button onClick={() => store.undo()} disabled={!s.canUndo}>Undo</button>
        <button onClick={() => store.redo()} disabled={!s.canRedo}>Redo</button>
        <button onClick={() => store.toggleDieline()}>Dieline: {s.showDieline ? "on" : "off"}</button>
      </header>
      <section style={{ display: "grid", gridTemplateColumns: "180px 1fr 240px", minHeight: 0 }}>
        <nav style={{ borderRight: "1px solid #ddd", padding: 8, overflow: "auto" }}>
          {graph.panels.map((p) => (
            <button key={p.id} onClick={() => store.setActivePanel(p.id)} style={{ display: "block", width: "100%", textAlign: "left", marginBottom: 4, background: s.activePanelId === p.id ? "#eef" : undefined }}>
              {p.name}
            </button>
          ))}
        </nav>
        <div style={{ overflow: "auto", padding: 12 }} data-testid="editor-surface">
          {mode === "2d" ? <DocumentCanvas store={store} graph={graph} /> : <FoldViewer graph={graph} readOnly artworkSvg={sheetSvg} />}
        </div>
        <aside style={{ borderLeft: "1px solid #ddd", padding: 8, fontSize: 13 }} data-testid="inspector">
          <h4>Inspector</h4>
          {s.selectedId ? <p>Selected: <span data-testid="selected-id">{s.selectedId}</span></p> : <p>Nothing selected</p>}
          {artNode && s.selectedId && (
            <div data-testid="art-inspector">
              <p>{artNode.className} at <span data-testid="art-x">{svgNum(artNode.attrs.x ?? 0)}</span>, <span data-testid="art-y">{svgNum(artNode.attrs.y ?? 0)}</span></p>
              {artNode.attrs.fill !== undefined && /^#[0-9a-fA-F]{6}$/.test(artNode.attrs.fill) && (
                <label>Fill <input type="color" aria-label="Fill colour" value={artNode.attrs.fill.toLowerCase()}
                  onChange={(e) => editArtNode(store, s.selectedId as string, { fill: e.target.value })} /></label>
              )}
            </div>
          )}
          <p style={{ marginTop: 12 }}>Materials: {s.doc.materials.substrate} {s.doc.materials.gsm}gsm</p>
          <p>Text elements: {s.doc.panels.reduce((n, p) => n + p.texts.length, 0)}</p>
          <p>Artwork layers: <span data-testid="art-layers">{artLayers}</span></p>
          <section data-testid="ai-artwork" style={{ marginTop: 12, borderTop: "1px solid #eee", paddingTop: 8 }}>
            <h4>AI artwork</h4>
            <p style={{ opacity: 0.7 }}>Direction: {design.direction.name}</p>
            <button style={{ display: "block", width: "100%", marginBottom: 4 }} disabled={gen.busy || !activePanel} onClick={() => activePanel && void generate([activePanel])}>
              {activePanel ? "Generate " + activePanel.name + " (" + renderCost + " credits)" : "Pick a panel to generate"}
            </button>
            <button style={{ display: "block", width: "100%" }} disabled={gen.busy} onClick={() => void generate(graph.panels)}>
              Generate all {graph.panels.length} panels ({graph.panels.length * renderCost} credits)
            </button>
            {gen.busy && <p role="status" data-testid="ai-artwork-status">
              {gen.total === 1 ? (gen.progress ? stageText(gen.progress) : "Queued") : "Generating: " + gen.done + " of " + gen.total + " panels done"}
            </p>}
            {!gen.busy && gen.message && <p role={gen.failed ? "alert" : "status"} data-testid="ai-artwork-status" style={gen.failed ? { color: "#a00" } : undefined}>{gen.message}</p>}
          </section>
        </aside>
      </section>
    </main>
  );
}
