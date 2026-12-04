"use client";
// Design workspace (screen 5): 2D canvas <-> 3D toggle, panel inspector,
 // undo/redo. Demo wires STE + mock direction until the API lands.
import { useMemo, useRef, useState, useSyncExternalStore } from "react";
import dynamic from "next/dynamic";
import { instantiate } from "@packforge/dielines";
import { createDesignDocument } from "@packforge/shared";
import { placeMandatoryElements } from "@packforge/layout";
import { createEditorStore } from "../../../editor/store";
import type { EditorStore } from "../../../editor/store";
// Konva needs the browser canvas, so the 2D editor is loaded client-side only.
const DocumentCanvas = dynamic(() => import("../../../editor/DocumentCanvas").then(m => m.DocumentCanvas), { ssr: false });
function useEditor(store: EditorStore) {
  return useSyncExternalStore(store.subscribe, store.getState, store.getState);
}
import { FoldViewer } from "../../../components/viewer/FoldViewer";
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
    doc.panels = [...byPanel.entries()].map(([panelId, ts]) => ({ panelId, graphics: [], texts: ts, finishes: [] }));
    storeRef.current = createEditorStore(doc);
  }
  const store = storeRef.current!;
  const s = useEditor(store);
  const [mode, setMode] = useState<"2d" | "3d">("2d");
  return (
    <main style={{ display: "grid", gridTemplateRows: "auto 1fr", height: "100vh" }}>
      <header style={{ display: "flex", gap: 8, alignItems: "center", padding: "8px 12px", borderBottom: "1px solid #ddd" }}>
        <strong>PackForge</strong><span style={{ opacity: 0.6 }}>v{s.doc.version} · {s.doc.versionHash}</span>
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
        <div style={{ overflow: "auto", padding: 12 }}>
          {mode === "2d" ? <DocumentCanvas store={store} graph={graph} /> : <FoldViewer graph={graph} readOnly />}
        </div>
        <aside style={{ borderLeft: "1px solid #ddd", padding: 8, fontSize: 13 }}>
          <h4>Inspector</h4>
          {s.selectedId ? <p>Selected: {s.selectedId}</p> : <p>Nothing selected</p>}
          <p style={{ marginTop: 12 }}>Materials: {s.doc.materials.substrate} {s.doc.materials.gsm}gsm</p>
          <p>Text elements: {s.doc.panels.reduce((n, p) => n + p.texts.length, 0)}</p>
        </aside>
      </section>
    </main>
  );
}
