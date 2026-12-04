// Analytics (spec 5.12): projects funnel + export->RFQ->order conversion.

export interface FunnelCounts {
  projects: number; designs: number; exports: number; rfqs: number; quotes: number; orders: number;
}
export function conversionRates(f: FunnelCounts): Array<{ stage: string; pct: number }> {
  const pct = (a: number, b: number): number => (b === 0 ? 0 : Math.round((a / b) * 1000) / 10);
  return [
    { stage: "project->design", pct: pct(f.designs, f.projects) },
    { stage: "design->export", pct: pct(f.exports, f.designs) },
    { stage: "export->rfq", pct: pct(f.rfqs, f.exports) },
    { stage: "rfq->quote", pct: pct(f.quotes, f.rfqs) },
    { stage: "quote->order", pct: pct(f.orders, f.quotes) },
  ];
}