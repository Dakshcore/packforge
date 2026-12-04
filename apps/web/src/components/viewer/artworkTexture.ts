"use client";
// Rasterises the flat-sheet artwork SVG (composeSheetSvg in @packforge/ai) into
// a THREE.CanvasTexture. The SVG's viewBox equals the dieline sheet bounds and
// FoldScene's UVs map those bounds 0..1, so the texture lands 1:1 on panels.
// Embedded images are data URIs, so the canvas is never tainted.
import { useEffect, useState } from "react";
import * as THREE from "three";

export type TextureStatus = "none" | "loading" | "ready" | "error";
const MAX_SIDE = 4096;

export function useSvgTexture(svg: string | undefined): { texture: THREE.Texture | null; status: TextureStatus } {
  const [state, setState] = useState<{ texture: THREE.Texture | null; status: TextureStatus }>({ texture: null, status: svg ? "loading" : "none" });
  useEffect(() => {
    if (!svg) { setState({ texture: null, status: "none" }); return; }
    let alive = true;
    let texture: THREE.CanvasTexture | null = null;
    setState(s => ({ texture: s.texture, status: "loading" }));
    const url = URL.createObjectURL(new Blob([svg], { type: "image/svg+xml" }));
    const img = new Image();
    img.onload = () => {
      URL.revokeObjectURL(url);
      if (!alive) return;
      const w = img.naturalWidth || 1024, h = img.naturalHeight || 1024;
      const k = Math.min(1, MAX_SIDE / Math.max(w, h));
      const canvas = document.createElement("canvas");
      canvas.width = Math.max(1, Math.round(w * k));
      canvas.height = Math.max(1, Math.round(h * k));
      const ctx = canvas.getContext("2d");
      if (!ctx) { setState({ texture: null, status: "error" }); return; }
      ctx.drawImage(img, 0, 0, canvas.width, canvas.height);
      texture = new THREE.CanvasTexture(canvas);
      texture.colorSpace = THREE.SRGBColorSpace;
      texture.anisotropy = 4;
      setState({ texture, status: "ready" });
    };
    img.onerror = () => {
      URL.revokeObjectURL(url);
      if (alive) setState({ texture: null, status: "error" });
    };
    img.src = url;
    return () => { alive = false; texture?.dispose(); };
  }, [svg]);
  return state;
}
