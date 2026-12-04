// Editor store: zustand-vanilla API (subscribe/getState/setState) bound to
// React via useSyncExternalStore. Swapping in the zustand package later is
// drop-in (DECISIONS D23). Owns: document, selection, undo/redo history.

import { bumpVersion, type DesignDocument, type TextElement } from "@packforge/shared";
export interface EditorState {
  doc: DesignDocument;
  selectedId: string | null;
  canUndo: boolean; canRedo: boolean;
  activePanelId: string | null;
  showDieline: boolean;
}
export interface EditorStore {
  getState(): EditorState;
  subscribe(fn: () => void): () => void;
  select(id: string | null): void;
  setActivePanel(id: string | null): void;
  toggleDieline(): void;
  commit(mutate: (d: DesignDocument) => void): void;
  undo(): void; redo(): void;
  moveText(id: string, x: number, y: number): void;
  /** Replaces the document and clears undo/redo (initial load, not an edit). */
  load(doc: DesignDocument): void;
  /** Writes an artwork layer's SVG back after a Konva edit (one undo step). */
  setArtLayerSvg(panelId: string, layerId: string, svg: string): void;
  /** Replaces panels' artwork layers with generated SVG (one undo step). */
  replacePanelArt(arts: ReadonlyArray<{ panelId: string; svg: string }>): void;
}
export function createEditorStore(initial: DesignDocument): EditorStore {
  let state: EditorState = { doc: initial, selectedId: null, canUndo: false, canRedo: false, activePanelId: null, showDieline: true };
  const listeners = new Set<() => void>();
  const undoStack: DesignDocument[] = [];
  const redoStack: DesignDocument[] = [];
  const emit = () => listeners.forEach(fn => fn());
  const set = (patch: Partial<EditorState>) => { state = { ...state, ...patch }; emit(); };
  return {
    getState: () => state,
    subscribe(fn) { listeners.add(fn); return () => listeners.delete(fn); },
    select: (id) => set({ selectedId: id }),
    setActivePanel: (id) => set({ activePanelId: id }),
    toggleDieline: () => set({ showDieline: !state.showDieline }),
    commit(mutate) {
      undoStack.push(state.doc); redoStack.length = 0;
      const next = bumpVersion(state.doc, mutate);
      set({ doc: next, canUndo: true, canRedo: false });
    },
    undo() {
      const prev = undoStack.pop();
      if (!prev) return;
      redoStack.push(state.doc);
      set({ doc: prev, canUndo: undoStack.length > 0, canRedo: true });
    },
    redo() {
      const nxt = redoStack.pop();
      if (!nxt) return;
      undoStack.push(state.doc);
      set({ doc: nxt, canUndo: true, canRedo: redoStack.length > 0 });
    },
    moveText(id, x, y) {
      this.commit((d) => {
        for (const p of d.panels) {
          const t = p.texts.find(t => t.id === id);
          if (t) { t.x = x; t.y = y; }
        }
      });
    },
    load(doc) {
      undoStack.length = 0; redoStack.length = 0;
      set({ doc, selectedId: null, canUndo: false, canRedo: false });
    },
    setArtLayerSvg(panelId, layerId, svg) {
      this.commit((d) => {
        const layer = d.panels.find(p => p.panelId === panelId)?.graphics.find(g => g.id === layerId);
        if (layer) layer.svg = svg;
      });
    },
    replacePanelArt(arts) {
      if (arts.length === 0) return;
      this.commit((d) => {
        for (const a of arts) {
          const p = d.panels.find(p => p.panelId === a.panelId);
          if (!p) continue;
          const layer = { id: "art-" + a.panelId, kind: "svg" as const, svg: a.svg, source: "ai" as const };
          const i = p.graphics.findIndex(g => g.id === layer.id);
          if (i >= 0) p.graphics[i] = layer; else p.graphics.unshift(layer);
        }
      });
      // A selected artwork node may not exist in the new SVG.
      if (arts.some(a => state.selectedId?.startsWith("art:" + a.panelId + ":"))) set({ selectedId: null });
    },
  };
}