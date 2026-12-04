"use client";
// FoldViewer: Phase-1 acceptance viewer. Fold slider, play loop, exploded
// view, environment presets, PNG snapshot, GLB + USDZ export, read-only
// share links (#d=base64 graph) and comment pins anchored to panels.
import { useCallback, useEffect, useRef, useState } from "react";
import { Canvas } from "@react-three/fiber";
import { OrbitControls, Environment, Html } from "@react-three/drei";
import * as THREE from "three";
import { FoldedPanels } from "./FoldScene";
import { useSvgTexture } from "./artworkTexture";
import type { PanelGraph } from "@packforge/dielines";

export interface CommentPin { panelId: string; point: [number, number, number]; text: string }

const ENV: Record<string, "studio" | "city" | "apartment"> = {
  studio: "studio", retail: "city", home: "apartment",
};

function download(name: string, data: BlobPart, type: string): void {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([data], { type }));
  a.download = name;
  a.click();
  URL.revokeObjectURL(a.href);
}

export function FoldViewer({ graph, readOnly, artworkSvg }: {
  graph: PanelGraph; readOnly?: boolean;
  /** Flat-sheet artwork from composeSheetSvg; drawn on the panels as a texture. */
  artworkSvg?: string;
}) {
  const { texture, status: textureStatus } = useSvgTexture(artworkSvg);
  const [fold, setFold] = useState(1);
  const [playing, setPlaying] = useState(false);
  const [exploded, setExploded] = useState(false);
  const [env, setEnv] = useState<keyof typeof ENV>("studio");
  const [pins, setPins] = useState<CommentPin[]>([]);
  const sceneRef = useRef<THREE.Group>(null);
  const glRef = useRef<THREE.WebGLRenderer | null>(null);

  useEffect(() => {
    if (!playing) return;
    let raf = 0; let dir = 1;
    const tick = (): void => {
      setFold(f => {
        let n = f + dir * 0.01;
        if (n >= 1) { n = 1; dir = -1; }
        if (n <= 0) { n = 0; dir = 1; }
        return n;
      });
      raf = requestAnimationFrame(tick);
    };
    raf = requestAnimationFrame(tick);
    return () => cancelAnimationFrame(raf);
  }, [playing]);

  const exportGLB = useCallback(async (): Promise<void> => {
    if (!sceneRef.current) return;
    const mod = await import("three/examples/jsm/exporters/GLTFExporter.js");
    const exporter = new mod.GLTFExporter();
    exporter.parse(sceneRef.current, (result) => {
      download("packforge-model.glb", result as ArrayBuffer, "model/gltf-binary");
    }, (err) => { console.error(err); }, { binary: true });
  }, []);

  const exportUSDZ = useCallback(async (): Promise<void> => {
    if (!sceneRef.current) return;
    const mod = await import("three/examples/jsm/exporters/USDZExporter.js");
    const exporter = new mod.USDZExporter();
    const ab = await exporter.parseAsync(sceneRef.current);
    download("packforge-model.usdz", ab, "model/vnd.usdz+zip");
  }, []);

  const snapshot = useCallback((): void => {
    const gl = glRef.current;
    if (!gl) return;
    const a = document.createElement("a");
    a.href = gl.domElement.toDataURL("image/png");
    a.download = "packforge-render.png";
    a.click();
  }, []);

  const shareLink = useCallback((): void => {
    const json = JSON.stringify({ graph, pins });
    const b64 = btoa(String.fromCharCode(...new TextEncoder().encode(json)));
    const url = location.origin + "/design/demo#d=" + b64;
    navigator.clipboard.writeText(url);
  }, [graph, pins]);

  const addPin = useCallback((panelId: string, point: [number, number, number]): void => {
    if (readOnly) return;
    setPins(ps => [...ps, { panelId, point, text: "Note " + (ps.length + 1) }]);
  }, [readOnly]);

  return (
    <div style={{ position: "relative", width: "100%", height: "100%" }} data-testid="fold-viewer" data-artwork-texture={textureStatus}>
      <Canvas
        shadows
        gl={{ preserveDrawingBuffer: true }}
        camera={{ position: [260, 220, 260], fov: 40, near: 1, far: 5000 }}
        onCreated={({ gl }) => { glRef.current = gl; }}
      >
        <color attach="background" args={["#f4f1ea"]} />
        <ambientLight intensity={0.5} />
        <directionalLight position={[300, 500, 200]} intensity={1.1} castShadow />
        <Environment preset={ENV[env]} />
        <group ref={sceneRef}>
          <FoldedPanels graph={graph} fold={fold} exploded={exploded} texture={texture} onPanelClick={addPin} />
          {pins.map((pin, i) => (
            <mesh key={i} position={pin.point}>
              <sphereGeometry args={[4, 12, 12]} />
              <meshStandardMaterial color="#ff4444" />
              <Html distanceFactor={400}>
                <div style={{ background: "#fff", border: "1px solid #ccc", borderRadius: 4, padding: "2px 6px", fontSize: 11 }}>{pin.text}</div>
              </Html>
            </mesh>
          ))}
        </group>
        <OrbitControls makeDefault />
      </Canvas>
      <div style={{ position: "absolute", left: 12, bottom: 12, right: 12, display: "flex", gap: 8, alignItems: "center", flexWrap: "wrap", background: "rgba(255,255,255,0.85)", borderRadius: 8, padding: 8 }}>
        <button onClick={() => setPlaying(p => !p)}>{playing ? "Pause" : "Play"}</button>
        <input type="range" min={0} max={100} value={Math.round(fold * 100)} onChange={(e) => { setPlaying(false); setFold(Number(e.target.value) / 100); }} style={{ flex: 1, minWidth: 140 }} />
        <span style={{ fontVariantNumeric: "tabular-nums", width: 42 }}>{Math.round(fold * 100)}%</span>
        <label><input type="checkbox" checked={exploded} onChange={(e) => setExploded(e.target.checked)} /> Exploded</label>
        <select value={env} onChange={(e) => setEnv(e.target.value as keyof typeof ENV)}>
          <option value="studio">Studio</option>
          <option value="retail">Retail shelf</option>
          <option value="home">Home</option>
        </select>
        <button onClick={snapshot}>PNG</button>
        <button onClick={exportGLB}>GLB</button>
        <button onClick={exportUSDZ}>USDZ</button>
        {!readOnly && <button onClick={shareLink}>Share link</button>}
        <span style={{ fontSize: 11, opacity: 0.6 }}>{pins.length} pin(s)</span>
      </div>
    </div>
  );
}
