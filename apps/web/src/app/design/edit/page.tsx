"use client";
// Design workspace (screen 5): 2D canvas <-> 3D toggle, panel inspector,
// undo/redo. Demo wires STE + mock direction until the API lands. Panel
// artwork is SVG from the AI provider, edited in Konva through the bridge in
// @packforge/ai and shown on the 3D fold preview as a texture.
import { useEffect, useMemo, useRef, useState, useSyncExternalStore } from "react";
import dynamic from "next/dynamic";
import { instantiate } from "@packforge/dielines";
import { createDesignDocument, stampHash, type DesignDocument } from "@packforge/shared";
import { placeMandatoryElements } from "@packforge/layout";
import { MockProvider, composeSheetSvg, panelBox, svgNum, type DesignDirection } from "@packforge/ai";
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

export default function EditPage() {
  const graph = useMemo(() => instantiate("STE", { L: 90, W: 40, H: 150 }).graph, []);
  const storeRef = useRef<ReturnType<typeof createEditorStore> | null>(null);
  if (!storeRef.current) {
    const doc = createDesignDocument("demo-doc", "demo-project", "STE", { L: 90, W: 40, H: 150 }, "SBS", 350);
    const texts = placeMandatoryElements(graph, { fontFamily: "Inter", overrides: { brand: "ACME", "product-name": "Ashwagandha Gummies" } });
    const byPanel = new Map<string, typeof texts>();
    for (const t of texts) {
      const pid = t.id.split("-").slice(1, -1).join("-");
      const arr = byPanel.get(pid) ?? [];
      arr.push(t); byPanel.set(pid, arr);
    }
    doc.panels = graph.panels.map((p) => ({ panelId: p.id, graphics: [], texts: byPanel.get(p.id) ?? [], finishes: [] }));
    doc.versionHash = stampHash(doc);
    storeRef.current = createEditorStore(doc);
  }
  const store = storeRef.current!;
  const s = useEditor(store);
  const [mode, setMode] = useState<"2d" | "3d">("2d");

  // Generate one artwork layer per panel (deterministic mock provider), then
  // load it as the starting document rather than an undoable edit.
  useEffect(() => {
    let alive = true;
    const provider = new MockProvider();
    const base = store.getState().doc;
    Promise.all(graph.panels.map(async (p) => {
      const pb = panelBox(p);
      const svg = await provider.generatePanelArtwork({ direction: DEMO_DIRECTION, panelId: p.id, role: p.role, widthMm: Math.round(pb.w * 100) / 100, heightMm: Math.round(pb.h * 100) / 100, productName: "Ashwagandha Gummies" });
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
        </aside>
      </section>
    </main>
  );
}
