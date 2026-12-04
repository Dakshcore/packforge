// Cloth-physics bridge: emit simulation-ready profiles (CLO3D + Browzwear conventions).
import type { FabricPhysics } from "./fabrics.ts";
export interface Clo3dProfile { particleDistance: number; stretchWarp: number; stretchWeft: number; bendWarp: number; bendWeft: number; shear: number; friction: number; thicknessMm: number; collisionThicknessMm: number }
// CLO3D: stretch 0-66 (lower = more elastic); particleDistance 5-10 (8-10 stable, 5 for creases).
export function toClo3d(p: FabricPhysics, detail: "stable" | "detailed" = "stable"): Clo3dProfile { return { particleDistance: detail === "detailed" ? 5 : 8, stretchWarp: p.stretchWarp, stretchWeft: p.stretchWeft, bendWarp: p.bendWarp, bendWeft: p.bendWeft, shear: p.shear, friction: p.friction, thicknessMm: p.thicknessMm, collisionThicknessMm: Math.round(p.thicknessMm * 2.5 * 100) / 100 }; }
// Browzwear V-Stitcher: stretch N/m (higher = stiffer), bend stiffness factor 0-1.
export interface BrowzwearProfile { elasticityLinearNm: number; bendStiffnessFactor: number; stretchPercentMax: number; compressionDiagonalPct: number }
export function toBrowzwear(p: FabricPhysics): BrowzwearProfile { return { elasticityLinearNm: Math.round((p.stretchWarp * 1.8 + 10) * 10) / 10, bendStiffnessFactor: Math.round(Math.min(1, p.bendWarp / 1.2) * 100) / 100, stretchPercentMax: Math.round((66 - p.stretchWarp) * 1.2), compressionDiagonalPct: Math.round(p.shear * 0.8) }; }
// Drape coefficient estimation (Cusick 0-1) from physics - validated against library entries.
export function estimateDrape(p: FabricPhysics): number { const stiffness = p.bendWarp / 1.0; const shearF = p.shear / 90; const stretchF = p.stretchWarp / 66; const raw = 0.25 + stiffness * 0.45 + shearF * 0.2 - stretchF * 0.15; return Math.round(Math.max(0.1, Math.min(0.95, raw)) * 100) / 100; }
