"use client";
// Directions gallery (screen 4): 6-10 directions spanning the style axis,
 // live SVG thumbnails, one-line rationale, regenerate slider.
import { Suspense, useCallback, useEffect, useState } from "react";
import { useSearchParams } from "next/navigation";
import Link from "next/link";
import { MockProvider } from "@packforge/ai";
import { instantiate } from "@packforge/dielines";
import type { DesignDirection } from "@packforge/ai";
function Thumb({ dir, w, h }: { dir: DesignDirection; w: number; h: number }) {
  const [svg, setSvg] = useState("");
  useEffect(() => {
    let alive = true;
    new MockProvider().generatePanelArtwork({ direction: dir, panelId: "front", role: "body", widthMm: w, heightMm: h, productName: "P" }).then(s => { if (alive) setSvg(s); });
    return () => { alive = false; };
  }, [dir, w, h]);
  return <div dangerouslySetInnerHTML={{ __html: svg }} style={{ width: "100%", aspectRatio: w + "/" + h, borderRadius: 6, overflow: "hidden" }} />;
}
function GalleryInner() {
  const params = useSearchParams();
  const name = params.get("name") ?? "Your product";
  const [dirs, setDirs] = useState<DesignDirection[]>([]);
  const [regen, setRegen] = useState(0);
  const gen = useCallback(() => {
    new MockProvider().generateDirections({ productName: name, category: "food", brandPalette: ["#f2ead9", "#23301c", "#c96f4a"], toneWords: ["warm", "honest"], minimalism: 50, count: 8, baseSeed: 1000 + regen * 7 }).then(setDirs);
  }, [name, regen]);
  useEffect(gen, [gen]);
  return (
    <main style={{ maxWidth: 1100, margin: "0 auto", padding: 24 }}>
      <h1>Design directions for {name}</h1>
      <label style={{ display: "block", margin: "12px 0" }}>Style axis: minimal 
        <input type="range" min={0} max={10} value={regen} onChange={(e) => setRegen(Number(e.target.value))} /> maximalist
      </label>
      <div style={{ display: "grid", gridTemplateColumns: "repeat(auto-fill,minmax(220px,1fr))", gap: 16 }}>
        {dirs.map((d) => (
          <div key={d.id} data-testid="direction-card" style={{ border: "1px solid #ddd", borderRadius: 8, padding: 10 }}>
            <Thumb dir={d} w={90} h={150} />
            <h3 style={{ margin: "8px 0 2px", fontSize: 15 }}>{d.name}</h3>
            <p style={{ fontSize: 12, opacity: 0.7, minHeight: 32 }}>{d.rationale}</p>
            <Link href="/design/edit"><button style={{ width: "100%" }}>Open in editor</button></Link>
          </div>
        ))}
      </div>
    </main>
  );
}
export default function DirectionsPage() {
  return <Suspense fallback={<main style={{ padding: 24 }}>Loading directions...</main>}><GalleryInner /></Suspense>;
}