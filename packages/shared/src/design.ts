// Canonical DesignDocument (Law #3).
import { canonicalHash } from "./hash.ts";
export type TextRole = "brand" | "product-name" | "variant" | "net-quantity" | "mrp"
  | "ingredients" | "allergens" | "fssai-license" | "veg-mark" | "nonveg-mark"
  | "manufacturer" | "consumer-care" | "country-of-origin" | "barcode-human"
  | "recycling" | "marketing" | "other";

export interface ArtLayer {
  id: string;
  kind: "svg" | "barcode";
  svg: string;
  source: "ai" | "stock" | "manual" | "engine";
  digits?: string; // barcode layers: the encoded value, checked by preflight
}
export interface TextElement {
  id: string;
  role: TextRole;
  text: string;
  x: number; y: number;
  fontSizeMm: number;
  fontFamily: string;
  anchor: "start" | "middle" | "end";
  color: string;
}
export interface FinishMask {
  id: string;
  kind: "foil" | "emboss" | "spot-uv";
  path: string;
}
export interface PanelArtwork {
  panelId: string;
  graphics: ArtLayer[];
  texts: TextElement[];
  finishes: FinishMask[];
}
export interface DesignDocument {
  id: string;
  projectId: string;
  templateCode: string;
  params: Record<string, number>;
  panels: PanelArtwork[];
  materials: { substrate: string; gsm: number };
  version: number;
  versionHash: string;
  parentVersionHash?: string;
}
export function createDesignDocument(
  id: string, projectId: string, templateCode: string,
  params: Record<string, number>, substrate: string, gsm: number
): DesignDocument {
  const doc: DesignDocument = { id, projectId, templateCode, params, panels: [], materials: { substrate, gsm }, version: 1, versionHash: "" };
  doc.versionHash = stampHash(doc);
  return doc;
}
export function stampHash(doc: DesignDocument): string {
  const { versionHash, ...rest } = doc;
  return canonicalHash(rest);
}
export function bumpVersion(doc: DesignDocument, mutate: (d: DesignDocument) => void): DesignDocument {
  const next = JSON.parse(JSON.stringify(doc)) as DesignDocument;
  next.parentVersionHash = doc.versionHash;
  next.version = doc.version + 1;
  mutate(next);
  next.versionHash = stampHash(next);
  return next;
}
