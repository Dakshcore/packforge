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
  };
}