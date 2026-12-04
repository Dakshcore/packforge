// Orchestrates a direction set spanning the style axis (spec 5.4).
import type { AiProvider, DesignDirection, DirectionRequest } from "./provider.ts";

export async function generateDirectionSet(
  provider: AiProvider, req: DirectionRequest
): Promise<DesignDirection[]> {
  const dirs = await provider.generateDirections(req);
  dirs.sort((a, b) => a.minimalism - b.minimalism);
  if (dirs.length < 6) throw new Error("provider returned fewer than 6 directions");
  return dirs;
}
