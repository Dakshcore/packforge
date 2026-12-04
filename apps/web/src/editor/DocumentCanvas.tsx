"use client";
// 2D canvas (react-konva): flat-sheet view bound to the DesignDocument.
// Draggable text constrained to its panel safe zone; dieline underlay.

import { useRef, useSyncExternalStore } from "react";
import { Stage, Layer, Rect, Text, Group } from "react-konva";
import type { EditorStore } from "./store";
import { instantiate, sheetBounds } from "@packforge/dielines";
import type { PanelGraph, Bounds } from "@packforge/dielines";
export function useEditor(store: EditorStore) {
  return useSyncExternalStore(store.subscribe, store.getState);
}
export function DocumentCanvas({ store, graph }: { store: EditorStore; graph: PanelGraph }) {
  const s = useEditor(store);
  const b: Bounds = sheetBounds(graph);
  const pad = 10;
  const w = b.maxX - b.minX + pad * 2;
  const h = b.maxY - b.minY + pad * 2;
  const sx = (v: number) => v - b.minX + pad;
  const sy = (v: number) => b.maxY - v + pad;
  return (
    <Stage width={w} height={h} onMouseDown={(e) => { if (e.target === e.target.getStage()) store.select(null); }}>
      <Layer>
        {s.showDieline && graph.panels.map((p) => {
          const pb = panelBoundsLocal(p);
          return <Rect key={p.id} x={sx(pb.x)} y={sy(pb.y + pb.h)} width={pb.w} height={pb.h} stroke="#FF00AA" strokeWidth={0.4} listening={false} />;
        })}
        {s.doc.panels.flatMap((pa) =>
          pa.texts.map((t) => {
          const panel = graph.panels.find(pp => pp.id === pa.panelId);
          if (!panel) return null;
          const pb = panelBoundsLocal(panel);
          const sel = s.selectedId === t.id;
          return (
            <Text key={t.id} id={t.id} text={t.text} x={sx(pb.x + t.x)} y={sy(pb.y + t.y) - t.fontSizeMm}
              fontSize={t.fontSizeMm * 2.83} fontFamily={t.fontFamily} fill={sel ? "#0066FF" : t.color} draggable
              onMouseDown={() => store.select(t.id)}
              onDragEnd={(e) => {
                const nx = clamp(e.target.x() - sx(pb.x), 0, Math.max(0, pb.w - 6));
                const ny = clamp(sy(e.target.y()) - pb.y - t.fontSizeMm, 0, Math.max(0, pb.h - t.fontSizeMm));
                store.moveText(t.id, Math.round(nx * 100) / 100, Math.round(ny * 100) / 100);
              }}
            />
          );
          })
        )}
      </Layer>
    </Stage>
  );
}
function panelBoundsLocal(p: { polygon: Array<{ x: number; y: number }> }) {
  let minX = Infinity, minY = Infinity, maxX = -Infinity, maxY = -Infinity;
  for (const q of p.polygon) { if (q.x < minX) minX = q.x; if (q.y < minY) minY = q.y; if (q.x > maxX) maxX = q.x; if (q.y > maxY) maxY = q.y; }
  return { x: minX, y: minY, w: maxX - minX, h: maxY - minY };
}
function clamp(v: number, lo: number, hi: number): number { return Math.max(lo, Math.min(hi, v)); }
