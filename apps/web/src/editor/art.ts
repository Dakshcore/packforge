// Artwork selection keys and edits. Every edit goes Konva attrs -> SVG through
// the bridge in @packforge/ai, so the DesignDocument only ever stores SVG.
// No Konva import here: the page can use it during server rendering.
import { getArtNode, konvaToSvg, svgToKonva, updateArtNode, type KonvaAttrs, type KonvaNodeConfig } from "@packforge/ai";
import type { DesignDocument } from "@packforge/shared";
import type { EditorStore } from "./store";

export interface ArtKey { panelId: string; layerId: string; path: number[] }

export function artKey(k: ArtKey): string {
  return "art:" + k.panelId + ":" + k.layerId + ":" + k.path.join(".");
}

export function parseArtKey(s: string | null): ArtKey | null {
  if (!s || !s.startsWith("art:")) return null;
  const parts = s.split(":");
  if (parts.length !== 4) return null;
  const path = parts[3] === "" ? [] : (parts[3] as string).split(".").map(Number);
  return { panelId: parts[1] as string, layerId: parts[2] as string, path };
}

function layerSvg(doc: DesignDocument, k: ArtKey): string | undefined {
  return doc.panels.find(p => p.panelId === k.panelId)?.graphics.find(g => g.id === k.layerId)?.svg;
}

/** The selected artwork node, read back from the stored SVG. */
export function findArtNode(doc: DesignDocument, key: string | null): KonvaNodeConfig | null {
  const k = parseArtKey(key);
  if (!k) return null;
  const svg = layerSvg(doc, k);
  if (!svg) return null;
  return getArtNode(svgToKonva(svg), k.path) ?? null;
}

/** Applies a Konva attr patch to one node and commits the re-exported SVG. */
export function editArtNode(store: EditorStore, key: string, patch: Partial<Omit<KonvaAttrs, "svg">>): void {
  const k = parseArtKey(key);
  if (!k) return;
  const svg = layerSvg(store.getState().doc, k);
  if (!svg) return;
  store.setArtLayerSvg(k.panelId, k.layerId, konvaToSvg(updateArtNode(svgToKonva(svg), k.path, patch)));
}
