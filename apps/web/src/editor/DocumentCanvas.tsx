"use client";
// 2D canvas (react-konva): flat-sheet view bound to the DesignDocument.
// Panel artwork (SVG) is drawn as editable Konva nodes through the bridge in
// @packforge/ai; drags are written straight back to the stored SVG. Draggable
// text is constrained to its panel; dieline outlines sit on top of the art.

import { useSyncExternalStore } from "react";
import { Stage, Layer, Rect, Text } from "react-konva";
import type { EditorStore } from "./store";
import { sheetBounds } from "@packforge/dielines";
import type { PanelGraph, Bounds } from "@packforge/dielines";
import { panelBox } from "@packforge/ai";
import { ArtLayerNodes } from "./ArtLayerNodes";
import { editArtNode } from "./art";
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
  const select = (key: string) => store.select(key);
  const move = (key: string, x: number, y: number) => editArtNode(store, key, { x, y });
  return (
    <Stage width={w} height={h} onMouseDown={(e) => { if (e.target === e.target.getStage()) store.select(null); }}>
      <Layer>
        {s.doc.panels.flatMap((pa) => {
          const panel = graph.panels.find(pp => pp.id === pa.panelId);
          if (!panel) return [];
          const pb = panelBox(panel);
          const box = { x: sx(pb.minX), y: sy(pb.maxY), width: pb.w, height: pb.h };
          return pa.graphics.filter(g => g.kind === "svg" && g.svg).map((g) => (
            <ArtLayerNodes key={pa.panelId + "/" + g.id} svg={g.svg} box={box} panelId={pa.panelId} layerId={g.id}
              selectedKey={s.selectedId} onSelect={select} onMove={move} />
          ));
        })}
        {s.showDieline && graph.panels.map((p) => {
          const pb = panelBox(p);
          return <Rect key={p.id} x={sx(pb.minX)} y={sy(pb.maxY)} width={pb.w} height={pb.h} stroke="#FF00AA" strokeWidth={0.4} listening={false} />;
        })}
        {s.doc.panels.flatMap((pa) =>
          pa.texts.map((t) => {
          const panel = graph.panels.find(pp => pp.id === pa.panelId);
          if (!panel) return null;
          const pb = panelBox(panel);
          const sel = s.selectedId === t.id;
          return (
            <Text key={t.id} id={t.id} text={t.text} x={sx(pb.minX + t.x)} y={sy(pb.minY + t.y) - t.fontSizeMm}
              fontSize={t.fontSizeMm * 2.83} fontFamily={t.fontFamily} fill={sel ? "#0066FF" : t.color} draggable
              onMouseDown={() => store.select(t.id)}
              onDragEnd={(e) => {
                const nx = clamp(e.target.x() - sx(pb.minX), 0, Math.max(0, pb.w - 6));
                const ny = clamp(sy(e.target.y()) - pb.minY - t.fontSizeMm, 0, Math.max(0, pb.h - t.fontSizeMm));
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
function clamp(v: number, lo: number, hi: number): number { return Math.max(lo, Math.min(hi, v)); }
