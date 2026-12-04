"use client";
// Billing: current plan, credit balance, what actions cost, and the ledger.
import { Shell, Err, Badge } from "../../components/Shell";
import { api, inr, useLoad } from "../../lib/api";

interface Plan { code: string; name: string; monthlyInr: number; monthlyCredits: number; maxProjects: number; seats: number; whiteLabel: boolean; watermarkExports: boolean }
interface Billing { orgId: string; planCode: string; plan: Plan | null; credits: number; creditCostPerAction: Record<string, number> }
interface Entry { id: string; reason: string; debit: number; credit: number; balanceAfter: number; refId: string | null; createdAt: string }
const REASON: Record<string, string> = { generation: "AI design directions", render: "Render", export: "File export", subscription_grant: "Plan credits", purchase: "Credit top-up", commission: "Commission" };
const limit = (n: number): string => (Number.isFinite(n) && n < 100000 ? String(n) : "Unlimited");

export default function BillingPage() {
  const billing = useLoad(() => api<Billing>("GET", "/billing"), "billing");
  const plans = useLoad(() => api<{ plans: Record<string, Plan> }>("GET", "/plans"), "plans");
  const ledger = useLoad(() => api<Entry[]>("GET", "/billing/ledger"), "ledger");
  const b = billing.data;
  return (
    <Shell title="Billing" sub={b ? "Organisation " + b.orgId : undefined}>
      <Err>{billing.error ?? ledger.error}</Err>
      {billing.loading && <p className="note">Loading billing...</p>}
      {b && (
        <div className="grid2">
          <section className="card">
            <h2>Credits</h2>
            <p style={{ fontSize: 32, margin: "0 0 8px", fontVariantNumeric: "tabular-nums" }}>{b.credits}</p>
            <table className="t"><tbody>{Object.entries(b.creditCostPerAction).map(([k, v]) => <tr key={k}><td>{REASON[k] ?? k}</td><td className="num">{v} credits</td></tr>)}</tbody></table>
          </section>
          <section className="card">
            <h2>Plan <Badge tone="ok">{b.plan?.name ?? b.planCode}</Badge></h2>
            {b.plan && <table className="t"><tbody>
              <tr><td>Price</td><td className="num">{b.plan.monthlyInr === 0 ? "Free" : inr(b.plan.monthlyInr) + " / month"}</td></tr>
              <tr><td>Monthly credits</td><td className="num">{b.plan.monthlyCredits}</td></tr>
              <tr><td>Projects</td><td className="num">{limit(b.plan.maxProjects)}</td></tr>
              <tr><td>Watermark on exports</td><td className="num">{b.plan.watermarkExports ? "Yes" : "No"}</td></tr>
            </tbody></table>}
          </section>
        </div>
      )}
      {plans.data && (
        <section className="card">
          <h2>Plans</h2>
          <table className="t">
            <thead><tr><th>Plan</th><th className="num">Price / month</th><th className="num">Credits / month</th><th className="num">Projects</th><th className="num">Seats</th><th>Watermark</th><th>White label</th></tr></thead>
            <tbody>{Object.values(plans.data.plans).map(p => (
              <tr key={p.code}><td>{p.name} {b?.planCode === p.code && <Badge>Current</Badge>}</td><td className="num">{p.monthlyInr === 0 ? "Free" : inr(p.monthlyInr)}</td>
                <td className="num">{p.monthlyCredits}</td><td className="num">{limit(p.maxProjects)}</td><td className="num">{limit(p.seats)}</td>
                <td>{p.watermarkExports ? "Yes" : "No"}</td><td>{p.whiteLabel ? "Yes" : "No"}</td></tr>
            ))}</tbody>
          </table>
          <p className="note" style={{ marginBottom: 0 }}>Plan changes and credit purchases are not available here yet: no payment gateway is connected. A platform admin can grant credits.</p>
        </section>
      )}
      <section className="card">
        <h2>Ledger</h2>
        {ledger.data?.length === 0 && <p className="note">No entries yet.</p>}
        {ledger.data && ledger.data.length > 0 && (
          <table className="t">
            <thead><tr><th>Date</th><th>Entry</th><th className="num">Spent</th><th className="num">Added</th><th className="num">Balance</th></tr></thead>
            <tbody>{[...ledger.data].reverse().map(e => (
              <tr key={e.id}><td>{new Date(e.createdAt).toLocaleString()}</td><td>{REASON[e.reason] ?? e.reason}</td>
                <td className="num">{e.debit || ""}</td><td className="num">{e.credit || ""}</td><td className="num">{e.balanceAfter}</td></tr>
            ))}</tbody>
          </table>
        )}
      </section>
    </Shell>
  );
}
