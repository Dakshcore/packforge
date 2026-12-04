// AiProvider adapter pattern (spec 3): models are swappable; structured
// outputs only. The mock provider is deterministic and runs offline so the
// whole pipeline is testable without keys or network.

export type Motif = "typographic" | "geometric" | "organic" | "stripe" | "frame";

export interface DesignDirection {
  id: string;
  name: string;
  rationale: string;
  minimalism: number;
  seed: number;
  palette: string[];
  motif: Motif;
}
export interface DirectionRequest {
  productName: string;
  category: string;
  brandPalette: string[];
  toneWords: string[];
  minimalism: number;
  count: number;
  baseSeed: number;
}
export interface ArtworkRequest {
  direction: DesignDirection;
  panelId: string;
  role: string;
  widthMm: number;
  heightMm: number;
  productName: string;
}
export interface CopyRequest {
  productName: string;
  toneWords: string[];
  kind: "tagline" | "story" | "ingredients-format";
  count: number;
}

export interface AiProvider {
  readonly name: string;
  generateDirections(req: DirectionRequest): Promise<DesignDirection[]>;
  generatePanelArtwork(req: ArtworkRequest): Promise<string>;
  generateCopy(req: CopyRequest): Promise<string[]>;
}