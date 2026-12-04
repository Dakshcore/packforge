// Version lock & reorder (spec 5.12): reorders pin the exact versionHash;
// restore returns a NEW version forked from the pinned snapshot. Diff view
// walks both documents and reports changed panels/elements.
import { bumpVersion, type DesignDocument } from "@packforge/shared";

export interface ReorderRequest {
  pinnedVersionHash: string;
  qty: number;
  note?: string;
}
// One-click reorder: restores the pinned snapshot as the new head. The pin
// is verified BEFORE restoring - a wrong hash aborts (Law #7).
export function reorderFromSnapshot(snapshot: DesignDocument, req: ReorderRequest): DesignDocument {
  if (snapshot.versionHash !== req.pinnedVersionHash) {
    throw new Error("version hash mismatch: pinned " + req.pinnedVersionHash + " but snapshot is " + snapshot.versionHash);
  }
  return bumpVersion(snapshot, () => {});
}

export interface DocDiff {
  materialChanged: boolean;
  paramsChanged: string[];
  textChanges: Array<{ panelId: string; textId: string; field: string; from: unknown; to: unknown }>;
}
export function diffDocuments(a: DesignDocument, b: DesignDocument): DocDiff {
  const paramsChanged = Object.keys(a.params).filter(k => a.params[k] !== b.params[k]);
  const textChanges: DocDiff["textChanges"] = [];
  for (const pa of a.panels) {
    const pb = b.panels.find(x => x.panelId === pa.panelId);
    if (!pb) {
      for (const ta of pa.texts) textChanges.push({ panelId: pa.panelId, textId: ta.id, field: "deleted", from: ta.text, to: null });
      continue;
    }
    for (const ta of pa.texts) {
      const tb = pb.texts.find(x => x.id === ta.id);
      if (!tb) { textChanges.push({ panelId: pa.panelId, textId: ta.id, field: "deleted", from: ta.text, to: null }); continue; }
      if (ta.text !== tb.text) textChanges.push({ panelId: pa.panelId, textId: ta.id, field: "text", from: ta.text, to: tb.text });
      if (ta.x !== tb.x || ta.y !== tb.y) textChanges.push({ panelId: pa.panelId, textId: ta.id, field: "position", from: [ta.x, ta.y], to: [tb.x, tb.y] });
    }
  }
  for (const pb of b.panels) {
    const pa = a.panels.find(x => x.panelId === pb.panelId);
    for (const tb of pb.texts) {
      if (!pa || !pa.texts.some(x => x.id === tb.id)) textChanges.push({ panelId: pb.panelId, textId: tb.id, field: "added", from: null, to: tb.text });
    }
  }
  return {
    materialChanged: a.materials.substrate !== b.materials.substrate || a.materials.gsm !== b.materials.gsm,
    paramsChanged,
    textChanges,
  };
}