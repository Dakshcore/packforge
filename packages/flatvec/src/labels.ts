// Roll labels: repeat layout, die count across web, linear meterage.
export interface LabelRepeat { labelWmm: number; labelHmm: number; gapMm: number; webWidthMm: number }
export interface RollPlan { across: number; pitchHmm: number; labelsPerMeter: number; wastePct: number; areaPerLabelM2: number }
export function planRoll(r: LabelRepeat): RollPlan { const across = Math.max(1, Math.floor((r.webWidthMm + r.gapMm) / (r.labelWmm + r.gapMm))); const pitch = r.labelHmm + r.gapMm; const perMeter = Math.floor(1000 / pitch) * across; const used = across * (r.labelWmm + r.gapMm) - r.gapMm; const waste = ((r.webWidthMm - used) / r.webWidthMm) * 100;
return { across, pitchHmm: pitch, labelsPerMeter: perMeter, wastePct: Math.round(waste * 10) / 10, areaPerLabelM2: Math.round(((r.labelWmm * r.labelHmm) / 1e6) * 10000) / 10000 }; }
