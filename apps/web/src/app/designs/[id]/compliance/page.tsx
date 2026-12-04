"use client";
// Compliance review: run the rule packs against the head version, read the
// findings and drafted declarations, then approve as a person.
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Shell, Err, Badge } from "../../../../components/Shell";
import { api, errorText, shortHash, useLoad, type ComplianceRow, type DesignRes } from "../../../../lib/api";

const TONE = { BLOCKER: "bad", WARN: "warn", INFO: undefined } as const;

export default function CompliancePage() {
  const { id } = useParams<{ id: string }>();
  const design = useLoad(() => api<DesignRes>("GET", "/designs/" + id), id);
  const rows = useLoad(() => api<ComplianceRow[]>("GET", "/designs/" + id + "/compliance"), id);
  const [f, setF] = useState({ category: "food", channel: "retail_shelf", netQuantityG: 100, hasNutritionPanel: true, barcode: "8901234567890" });
  const [confirmed, setConfirmed] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const head = design.data?.document.versionHash ?? "";
  const current = (rows.data ?? []).filter(r => r.designVersionHash === head);
  const report = current.find(r => r.approvedAt) ?? current[0];
  const older = (rows.data ?? []).filter(r => r !== report);
  const blockers = report?.report.findings.filter(x => x.severity === "BLOCKER").length ?? 0;
  const me = useLoad(() => api<{ role: string }>("GET", "/me"), "me");
  const isViewer = me.data?.role === "Viewer";

  async function run(fn: () => Promise<unknown>) {
    setBusy(true); setErr(null);
    try { await fn(); rows.reload(); } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }
  const evaluate = () => run(() => api("POST", "/designs/" + id + "/compliance", {
    category: f.category, channel: f.channel, hasNutritionPanel: f.hasNutritionPanel,
    ...(f.netQuantityG > 0 ? { netQuantityG: f.netQuantityG } : {}),
    ...(f.barcode.trim() ? { barcode: { symbology: "EAN13", value: f.barcode.trim(), heightMm: 12, magnification: 1 } } : {}),
  }).then(() => setConfirmed(false)));
  const approve = () => run(() => api("POST", "/compliance/" + report!.id + "/approve", {}));

  return (
    <Shell title="Compliance review" sub={<>Version <span className="mono">{head}</span>. <Link href={"/designs/" + id}>Back to design</Link></>}>
      <Err>{err ?? design.error ?? rows.error}</Err>
      <form className="card" onSubmit={e => { e.preventDefault(); void evaluate(); }}>
        <h2>Check this version</h2>
        <div className="row">
          <label className="field">Product category
            <select value={f.category} onChange={e => setF({ ...f, category: e.target.value })}>
              {["food", "cosmetic", "supplement", "beverage", "electronics", "apparel", "other"].map(c => <option key={c}>{c}</option>)}
            </select></label>
          <label className="field">Sales channel
            <select value={f.channel} onChange={e => setF({ ...f, channel: e.target.value })}>
              <option value="retail_shelf">Retail shelf</option><option value="ecomm_courier">E-commerce courier</option>
              <option value="quick_commerce">Quick commerce</option><option value="export">Export</option>
            </select></label>
          <label className="field">Net quantity (g)<input type="number" min={0} value={f.netQuantityG} onChange={e => setF({ ...f, netQuantityG: Number(e.target.value) })} /></label>
          <label className="field">Barcode (EAN-13)<input value={f.barcode} onChange={e => setF({ ...f, barcode: e.target.value })} /></label>
          <label className="note" style={{ display: "flex", gap: 6, alignItems: "center" }}>
            <input type="checkbox" checked={f.hasNutritionPanel} onChange={e => setF({ ...f, hasNutritionPanel: e.target.checked })} />Has nutrition panel</label>
          <button className="btn primary" disabled={busy || isViewer || !head}>{report ? "Run again" : "Run check"}</button>
        </div>
        <p className="note" style={{ marginBottom: 0 }}>Jurisdiction: India. The check reads the text on the design and the details above.</p>
      </form>

      {rows.loading && <p className="note">Loading reports...</p>}
      {!rows.loading && !report && <p className="note">No report for this version yet. Run the check to see findings.</p>}
      {report && (
        <section className="card">
          <div className="row" style={{ justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <h2 style={{ margin: 0 }}>Findings</h2>
            <span className="note">Ruleset {report.rulesetVersion}, run {new Date(report.createdAt).toLocaleString()}</span>
          </div>
          {report.report.findings.length === 0 && <p className="note">No findings.</p>}
          {report.report.findings.length > 0 && (
            <table className="t">
              <thead><tr><th>Severity</th><th>Rule</th><th>What to fix</th><th>Element</th></tr></thead>
              <tbody>{report.report.findings.map((x, i) => (
                <tr key={i}><td><Badge tone={TONE[x.severity]}>{x.severity === "BLOCKER" ? "Blocker" : x.severity === "WARN" ? "Warning" : "Info"}</Badge></td>
                  <td className="mono">{x.rule}</td><td>{x.message}</td><td className="mono">{x.elementId ?? ""}</td></tr>
              ))}</tbody>
            </table>
          )}
          {report.report.drafted.length > 0 && (
            <>
              <h2 style={{ marginTop: 16 }}>Drafted declarations</h2>
              <p className="note">Suggested wording only. Check each line against your own product facts.</p>
              <table className="t"><tbody>{report.report.drafted.map((d, i) => <tr key={i}><td className="mono">{d.role}</td><td>{d.text}</td></tr>)}</tbody></table>
            </>
          )}
          <div style={{ marginTop: 16 }}>
            {report.approvedAt ? (
              <p><Badge tone="ok">Approved</Badge> by {report.approvedByUserId} on {new Date(report.approvedAt).toLocaleString()}. Approval cannot be changed; a new version needs its own review.</p>
            ) : blockers > 0 ? (
              <p className="note">{blockers} blocker{blockers === 1 ? "" : "s"} must be fixed in the design before this version can be approved.</p>
            ) : isViewer ? (
              <p className="note">Viewers cannot approve. Ask an Owner or Editor.</p>
            ) : (
              <div className="row" style={{ alignItems: "center" }}>
                <label className="note" style={{ display: "flex", gap: 6, alignItems: "center" }}>
                  <input type="checkbox" checked={confirmed} onChange={e => setConfirmed(e.target.checked)} />
                  I have read the findings and take responsibility for this label. Approval is permanent for this version.</label>
                <button className="btn primary" disabled={busy || !confirmed} onClick={() => void approve()}>Approve report</button>
              </div>
            )}
          </div>
        </section>
      )}
      {older.length > 0 && (
        <section className="card">
          <h2>Earlier reports</h2>
          <table className="t">
            <thead><tr><th>Run</th><th>Version</th><th>Blockers</th><th>Status</th></tr></thead>
            <tbody>{older.map(r => (
              <tr key={r.id}><td>{new Date(r.createdAt).toLocaleString()}</td><td className="mono">{shortHash(r.designVersionHash)}</td>
                <td>{r.report.findings.filter(x => x.severity === "BLOCKER").length}</td><td>{r.approvedAt ? "Approved" : "Not approved"}</td></tr>
            ))}</tbody>
          </table>
        </section>
      )}
    </Shell>
  );
}
