// Color feedback loop (spec 5.12): after sample delivery the user records
// observed color; per-factory calibration offsets accumulate and are applied
// to FUTURE renders for that factory. Start simple: brightness/saturation.

export interface CalibrationOffset {
  brightness: number; // -1..1 additive
  saturation: number; // -1..1 multiplicative delta
}
export interface ColorFeedback {
  orderId: string;
  designVersionHash: string;
  observedBrightnessDelta: number; // +1 = print came out brighter than render
  observedSaturationDelta: number;
  note?: string;
  photoAssetId?: string;
}
export const MAX_OFFSET = 0.35;
const clamp1 = (v: number): number => Math.max(-MAX_OFFSET, Math.min(MAX_OFFSET, v));
// Exponential moving average: newest observation weighs 30%, history 70%.
export function applyFeedback(current: CalibrationOffset, fb: ColorFeedback): CalibrationOffset {
  const blend = (hist: number, obs: number): number => clamp1(hist * 0.7 + obs * 0.3);
  return {
    brightness: blend(current.brightness, fb.observedBrightnessDelta),
    saturation: blend(current.saturation, fb.observedSaturationDelta),
  };
}

// Render-side correction: pre-compensate so print MATCHES the on-screen render.
export function correctedRender(rgb: [number, number, number], cal: CalibrationOffset): [number, number, number] {
  const lum = 0.2126 * rgb[0] + 0.7152 * rgb[1] + 0.0722 * rgb[2];
  const adj = (c: number): number => Math.max(0, Math.min(255, Math.round(c + cal.brightness * 255 * (lum / 255) + (c - lum) * cal.saturation)));
  return [adj(rgb[0]), adj(rgb[1]), adj(rgb[2])];
}