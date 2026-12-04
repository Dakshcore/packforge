"use client";
// RFQ detail: who was invited, the quotes that came back, and awarding one.
import { useParams } from "next/navigation";
import { useState } from "react";
import { Shell, Err, Badge } from "../../../components/Shell";
import { api, errorText, inr, useLoad, type Factory, type Rfq } from "../../../lib/api";

interface Award { order: { id: string; qty: number; designVersionHash: string; escrowStatus: string; commissionInr: number } }

export default function RfqPage() {
  const { id } = useParams<{ id: string }>();
  const rfq = useLoad(() => api<Rfq>("GET", "/rfqs/" + id), id);
  const factories = useLoad(() => api<Factory[]>("GET", "/factories"), "factories");
  const [award, setAward] = useState<Award | null>(null);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const r = rfq.data;
  const name = (fid: string) => factories.data?.find(x => x.id === fid)?.legalName ?? fid;
  const open = r?.status === "invited" || r?.status === "quoting";

  async function doAward(quoteId: string) {
    setBusy(true); setErr(null);
    try { setAward(await api<Award>("POST", "/quotes/" + quoteId + "/award", {})); rfq.reload(); } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }

  return (
    <Shell title="RFQ" sub={r ? <>Pinned to version <span className="mono">{r.designVersionHash}</span></> : undefined}>
      <Err>{err ?? rfq.error}</Err>
      {rfq.loading && !r && <p className="note">Loading RFQ...</p>}
      {r && (
        <>
          <section className="card">
            <h2>Request <Badge tone={r.status === "awarded" ? "ok" : undefined}>{r.status}</Badge></h2>
            <table className="t"><tbody>
              <tr><td>Quantity</td><td>{r.qty.toLocaleString("en-IN")}</td></tr>
              <tr><td>Target unit price</td><td>{r.targetUnitPriceInr ? inr(r.targetUnitPriceInr) : "Not set"}</td></tr>
              <tr><td>Quotes due by</td><td>{new Date(r.deadlineIso).toLocaleDateString()}</td></tr>
              <tr><td>Invited</td><td>{r.invitedFactoryIds.length === 0 ? "Nobody yet" : r.invitedFactoryIds.map(name).join(", ")}</td></tr>
              {r.questions.length > 0 && <tr><td>Questions</td><td>{r.questions.map((q, i) => <div key={i}>{q}</div>)}</td></tr>}
            </tbody></table>
          </section>
          <section className="card">
            <h2>Quotes</h2>
            {(r.quotes ?? []).length === 0 && <p className="note">No quotes yet. Invited factories submit quotes from their own account.</p>}
            {(r.quotes ?? []).length > 0 && (
              <table className="t">
                <thead><tr><th>Factory</th><th className="num">Unit price</th><th className="num">Tooling</th><th className="num">Sample</th><th className="num">Lead time</th><th>Terms</th><th>Status</th><th /></tr></thead>
                <tbody>{r.quotes!.map(q => (
                  <tr key={q.id}>
                    <td>{name(q.factoryId)}</td><td className="num">{inr(q.unitPriceInr)}</td><td className="num">{inr(q.toolingCostInr)}</td>
                    <td className="num">{inr(q.sampleCostInr)}</td><td className="num">{q.leadTimeDays} days</td><td>{q.terms}</td>
                    <td><Badge tone={q.status === "accepted" ? "ok" : q.status === "rejected" ? "bad" : undefined}>{q.status}</Badge></td>
                    <td className="num">{open && q.status === "submitted" && <button className="btn primary" disabled={busy} onClick={() => void doAward(q.id)}>Award</button>}</td>
                  </tr>
                ))}</tbody>
              </table>
            )}
          </section>
          {award && (
            <section className="card" role="status">
              <h2>Order created</h2>
              <p>Order <span className="mono">{award.order.id}</span> for {award.order.qty.toLocaleString("en-IN")} units, pinned to version <span className="mono">{award.order.designVersionHash}</span>.</p>
              <p className="note">Marketplace commission owed by the factory: {inr(award.order.commissionInr)}. Escrow is "{award.order.escrowStatus}". No payment gateway is connected, so funding is a status change only.</p>
            </section>
          )}
        </>
      )}
    </Shell>
  );
}
