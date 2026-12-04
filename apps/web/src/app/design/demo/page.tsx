"use client";

// Phase-1 acceptance demo page: renders the STE 90x40x150 fold viewer, or a
// shared design decoded from #d=<base64> in the URL (read-only + pins).
import { useEffect, useMemo, useState } from "react";
import { instantiate, type PanelGraph } from "@packforge/dielines";
import { FoldViewer, type CommentPin } from "../../../components/viewer/FoldViewer";

interface SharedPayload { graph: PanelGraph; pins: CommentPin[] }

function decodeHash(): SharedPayload | null {
  if (typeof location === "undefined") return null;
  if (!location.hash.startsWith("#d=")) return null;
  try {
    const bin = atob(location.hash.slice(3));
    const bytes = Uint8Array.from(bin, (c) => c.charCodeAt(0));
    return JSON.parse(new TextDecoder().decode(bytes)) as SharedPayload;
  } catch {
    return null;
  }
}

export default function DemoPage() {
  const [shared, setShared] = useState<SharedPayload | null>(null);
  useEffect(() => { setShared(decodeHash()); }, []);
  const graph = useMemo<PanelGraph>(() => {
    if (shared) return shared.graph;
    return instantiate("STE", { L: 90, W: 40, H: 150 }).graph;
  }, [shared]);
  return (
    <main style={{ width: "100vw", height: "100vh", display: "flex", flexDirection: "column" }}>
      <header style={{ padding: "8px 14px", borderBottom: "1px solid #ddd", fontSize: 13 }}>
        PackForge — 3D fold preview{shared ? " (shared, read-only)" : " — Straight Tuck End 90×40×150"}
      </header>
      <div style={{ flex: 1 }}>
        <FoldViewer graph={graph} readOnly={!!shared} />
      </div>
    </main>
  );
}
