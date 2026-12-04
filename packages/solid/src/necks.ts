// GPI/SP-4xx style neck finishes (subset) - deterministic validation of closure compatibility.
export interface NeckStd { code: string; outerMm: number; heightMm: number }
export const NECK_FINISH_TABLE: NeckStd[] = [
  { code: "13/415", outerMm: 13.0, heightMm: 11.9 },
  { code: "15/415", outerMm: 14.5, heightMm: 13.9 },
  { code: "18/415", outerMm: 17.6, heightMm: 15.9 },
  { code: "20/410", outerMm: 19.9, heightMm: 14.3 },
  { code: "24/410", outerMm: 23.9, heightMm: 15.9 },
  { code: "28/410", outerMm: 27.8, heightMm: 17.0 },
  { code: "38/400", outerMm: 37.9, heightMm: 19.0 },
];
export function matchNeck(outerMm: number, heightMm: number, tolMm = 0.35): NeckStd | null {
  for (const n of NECK_FINISH_TABLE) {
    if (Math.abs(n.outerMm - outerMm) <= tolMm && Math.abs(n.heightMm - heightMm) <= 1.2) return n;
  }
  return null;
}
