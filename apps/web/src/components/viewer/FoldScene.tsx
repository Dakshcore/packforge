"use client";

// FoldScene: builds one mesh per dieline panel and applies the SAME fold
// solver used by tests and GLB export (Law #4). UVs map the sheet 1:1 so the
// flat-sheet artwork texture (composeSheetSvg + useSvgTexture) lands exactly
// on the panels.

import { useEffect, useMemo, useRef } from "react";
import * as THREE from "three";
import { solveFold, sheetBounds, type PanelGraph, type Vec2 } from "@packforge/dielines";

const ROLE_COLORS: Record<string, string> = {
  body: "#e8e2d4", base: "#d8cdb8", lid: "#e8e2d4", "tuck-flap": "#d4c8ac",
  "dust-flap": "#cfc2a4", "glue-tab": "#b8ad92", "joint-tab": "#b8ad92",
  "top-flap": "#d4c8ac", "bottom-flap": "#d4c8ac", wing: "#d4c8ac",
};

function triFan(poly: Vec2[]): number[] {
  const out: number[] = [];
  for (let i = 1; i < poly.length - 1; i++) {
    const a = poly[0] as Vec2, b = poly[i] as Vec2, c = poly[i + 1] as Vec2;
    out.push(a.x, a.y, 0, b.x, b.y, 0, c.x, c.y, 0);
  }
  return out;
}

export function usePanelMeshes(graph: PanelGraph) {
  return useMemo(() => {
    const b = sheetBounds(graph);
    const group = new THREE.Group();
    const meshes: THREE.Mesh<THREE.BufferGeometry, THREE.MeshStandardMaterial>[] = [];
    for (const panel of graph.panels) {
      const pos = triFan(panel.polygon);
      const uvs: number[] = [];
      for (let i = 0; i < pos.length; i += 3) {
        uvs.push((pos[i] as number - b.minX) / (b.maxX - b.minX), (pos[i + 1] as number - b.minY) / (b.maxY - b.minY));
      }
      const geo = new THREE.BufferGeometry();
      geo.setAttribute("position", new THREE.Float32BufferAttribute(pos, 3));
      geo.setAttribute("uv", new THREE.Float32BufferAttribute(uvs, 2));
      geo.computeVertexNormals();
      const mat = new THREE.MeshStandardMaterial({
        color: new THREE.Color(roleColor(panel.role)),
        side: THREE.DoubleSide, roughness: 0.85, metalness: 0.05,
      });
      const mesh = new THREE.Mesh(geo, mat);
      mesh.matrixAutoUpdate = false;
      mesh.userData.panelId = panel.id;
      mesh.userData.role = panel.role;
      meshes.push(mesh);
      group.add(mesh);
    }
    return { group, meshes };
  }, [graph]);
}

function roleColor(role: string): string { return ROLE_COLORS[role] ?? "#ddd5c2"; }

export function FoldedPanels({ graph, fold, exploded, texture, onPanelClick }: {
  graph: PanelGraph; fold: number; exploded: boolean; texture?: THREE.Texture | null;
  onPanelClick?: (panelId: string, point: [number, number, number]) => void;
}) {
  const { group, meshes } = usePanelMeshes(graph);
  // Artwork texture replaces the role colours; without one the board shows.
  useEffect(() => {
    for (const mesh of meshes) {
      mesh.material.map = texture ?? null;
      mesh.material.color.set(texture ? "#ffffff" : roleColor(mesh.userData.role as string));
      mesh.material.needsUpdate = true;
    }
  }, [meshes, texture]);
  const ref = useRef<THREE.Group>(null);
  useEffect(() => {
    const el = ref.current;
    el?.add(group);
    return () => { el?.remove(group); };
  }, [group]);
  useEffect(() => {
    const mats = solveFold(graph, fold);
    const b = sheetBounds(graph);
    const cx = (b.minX + b.maxX) / 2, cy = (b.minY + b.maxY) / 2;
    for (const mesh of meshes) {
      const m = mats.get(mesh.userData.panelId as string);
      if (!m) continue;
      const tm = new THREE.Matrix4().fromArray(Array.from(m));
      if (exploded) {
        const panel = graph.panels.find(p => p.id === mesh.userData.panelId);
        if (panel) {
          const n = panel.polygon.length;
          const px = panel.polygon.reduce((s, q) => s + q.x, 0) / n;
          const py = panel.polygon.reduce((s, q) => s + q.y, 0) / n;
          tm.multiply(new THREE.Matrix4().makeTranslation((px - cx) * 0.6, (py - cy) * 0.6, 0));
        }
      }
      mesh.matrix.copy(tm);
    }
  }, [graph, meshes, fold, exploded]);
  return (
    <group
      ref={ref}
      onClick={(e) => {
        e.stopPropagation();
        const pid = (e.object.userData.panelId as string) ?? "";
        onPanelClick?.(pid, [e.point.x, e.point.y, e.point.z]);
      }}
    />
  );
}
