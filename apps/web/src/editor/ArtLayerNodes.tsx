"use client";
// Renders one panel artwork layer (stored as SVG) as Konva nodes through the
// @packforge/ai bridge. Leaves are draggable; a drag reports the node's new
// x/y in artwork units, which the caller writes back to SVG (art.ts).
import { useEffect, useMemo, useState } from "react";
import { Group, Rect, Circle, Ellipse, Line, Path, Text, Image as KImage } from "react-konva";
import { artViewBox, placeViewBox, svgToKonva, type Box, type KonvaAttrs, type KonvaNodeConfig } from "@packforge/ai";
import { artKey } from "./art";

interface Handlers {
  panelId: string;
  layerId: string;
  selectedKey: string | null;
  onSelect(key: string): void;
  onMove(key: string, x: number, y: number): void;
}

function par(a: KonvaAttrs): string | undefined {
  return a.svg.extra.find(([k]) => k === "preserveAspectRatio")?.[1];
}

/** Konva props for a node: everything except the SVG bookkeeping. */
function nodeProps(a: KonvaAttrs): Record<string, unknown> {
  const { svg: _svg, src: _src, ...rest } = a;
  return rest;
}

function useHtmlImage(src: string | undefined): HTMLImageElement | null {
  const [img, setImg] = useState<HTMLImageElement | null>(null);
  useEffect(() => {
    if (!src) { setImg(null); return; }
    let alive = true;
    const el = new window.Image();
    el.onload = () => { if (alive) setImg(el); };
    el.src = src;
    return () => { alive = false; };
  }, [src]);
  return img;
}

// An SVG <image> fitted into its width x height by preserveAspectRatio: the
// outer Group carries the node transform (and is what gets dragged).
function ArtImage({ node, common }: { node: KonvaNodeConfig; common: Record<string, unknown> }) {
  const a = node.attrs;
  const img = useHtmlImage(a.src);
  const w = a.width ?? 0, h = a.height ?? 0;
  const { width: _w, height: _h, ...groupProps } = nodeProps(a);
  const fit = img ? placeViewBox([0, 0, img.naturalWidth || 1, img.naturalHeight || 1], { x: 0, y: 0, width: w, height: h }, par(a)) : null;
  return (
    <Group {...groupProps} {...common} clipX={0} clipY={0} clipWidth={w} clipHeight={h}>
      <Rect width={w} height={h} fill="transparent" />
      {img && fit && <KImage image={img} x={fit.x} y={fit.y} width={(img.naturalWidth || 1) * fit.scaleX} height={(img.naturalHeight || 1) * fit.scaleY} listening={false} />}
    </Group>
  );
}

function ArtNode({ node, path, h }: { node: KonvaNodeConfig; path: number[]; h: Handlers }) {
  const a = node.attrs;
  if (a.svg.raw !== undefined) return null;
  if (node.className === "Group") {
    return (
      <Group {...nodeProps(a)}>
        {(node.children ?? []).map((c, i) => <ArtNode key={i} node={c} path={[...path, i]} h={h} />)}
      </Group>
    );
  }
  const key = artKey({ panelId: h.panelId, layerId: h.layerId, path });
  const selected = h.selectedKey === key;
  const common: Record<string, unknown> = {
    name: "pf-art",
    artKey: key,
    draggable: true,
    shadowColor: "#0066FF",
    shadowBlur: selected ? 8 : 0,
    shadowEnabled: selected,
    onMouseDown: () => h.onSelect(key),
    onTap: () => h.onSelect(key),
    onDragEnd: (e: { target: { x(): number; y(): number } }) => h.onMove(key, e.target.x(), e.target.y()),
  };
  const p = { ...nodeProps(a), ...common };
  switch (node.className) {
    case "Rect": return <Rect {...p} />;
    case "Circle": return <Circle {...p} />;
    case "Ellipse": return <Ellipse {...p} radiusX={a.radiusX ?? 0} radiusY={a.radiusY ?? 0} />;
    case "Line": return <Line {...p} points={a.points ?? []} />;
    case "Path": return <Path {...p} data={a.data ?? ""} />;
    case "Text": return <Text {...p} text={a.text ?? ""} />;
    case "Image": return <ArtImage node={node} common={common} />;
    default: return null;
  }
}

/** One artwork layer placed into a panel box given in stage coordinates. */
export function ArtLayerNodes({ svg, box, ...h }: Handlers & { svg: string; box: Box }) {
  const root = useMemo(() => {
    try { return svgToKonva(svg); } catch { return null; }
  }, [svg]);
  if (!root || !root.attrs.svg.viewBox) return null;
  const pl = placeViewBox(artViewBox(root), box, par(root.attrs));
  return (
    <Group x={box.x} y={box.y} clipX={0} clipY={0} clipWidth={box.width} clipHeight={box.height} name="pf-art-layer" panelId={h.panelId} layerId={h.layerId}>
      <Group x={pl.x - box.x} y={pl.y - box.y} scaleX={pl.scaleX} scaleY={pl.scaleY}>
        {(root.children ?? []).map((c, i) => <ArtNode key={i} node={c} path={[i]} h={h} />)}
      </Group>
    </Group>
  );
}
