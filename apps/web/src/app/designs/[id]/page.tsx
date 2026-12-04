"use client";
// Design hub: current version, compliance and preflight status, export, quotes,
// and the review trail: versions with a compare view, comments, approvals (D70).
import Link from "next/link";
import { useParams } from "next/navigation";
import { useState } from "react";
import { Shell, Err, Badge } from "../../../components/Shell";
import { ExportModal } from "../../../components/ExportModal";
import { DesignReview } from "../../../components/DesignReview";
import { api, errorText, useLoad, type ComplianceRow, type DesignRes, type PreflightRow } from "../../../lib/api";

interface Billing { credits: number; plan: { name: string; watermarkExports: boolean } | null; creditCostPerAction: Record<string, number> }

export default function DesignPage() {
  const { id } = useParams<{ id: string }>();
  const design = useLoad(() => api<DesignRes>("GET", "/designs/" + id), id);
  const compliance = useLoad(() => api<ComplianceRow[]>("GET", "/designs/" + id + "/compliance"), id);
  const preflights = useLoad(() => api<PreflightRow[]>("GET", "/designs/" + id + "/preflight"), id);
  const billing = useLoad(() => api<Billing>("GET", "/billing"), "billing");
  const me = useLoad(() => api<{ role: string }>("GET", "/me"), "me");
  const [exporting, setExporting] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const doc = design.data?.document;
  const head = doc?.versionHash ?? "";
  const reports = (compliance.data ?? []).filter(r => r.designVersionHash === head);
  const approved = reports.some(r => r.approvedAt);
  const latest = reports[0];
  const blockers = latest?.report.findings.filter(f => f.severity === "BLOCKER").length ?? 0;
  const pre = (preflights.data ?? []).find(r => r.designVersionHash === head);
  const preState = pre ? (pre.overallPass ? "pass" : "fail") : "none";

  async function runPreflight() {
    setBusy(true); setErr(null);
    try { await api("POST", "/designs/" + id + "/preflight", {}); preflights.reload(); } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }

  return (
    <Shell title="Design" sub={doc ? <>Template {doc.templateCode}, version {doc.version}, <span className="mono">{head}</span></> : undefined}>
      <Err>{err ?? design.error}</Err>
      {design.loading && <p className="note">Loading design...</p>}
      {doc && (
        <>
          <div className="grid2">
            <section className="card">
              <h2>This version</h2>
              <table className="t"><tbody>
                <tr><td>Dimensions</td><td>{Object.entries(doc.params).map(([k, v]) => k + " " + v + " mm").join(", ")}</td></tr>
                <tr><td>Material</td><td>{doc.materials.substrate}, {doc.materials.gsm} gsm</td></tr>
                <tr><td>Panels with content</td><td>{doc.panels.length}</td></tr>
                <tr><td>Text elements</td><td>{doc.panels.reduce((n, p) => n + p.texts.length, 0)}</td></tr>
              </tbody></table>
            </section>
            <section className="card">
              <h2>Compliance</h2>
              <p>
                {approved ? <Badge tone="ok">Approved</Badge> : !latest ? <Badge>Not reviewed</Badge> : blockers > 0 ? <Badge tone="bad">{blockers} blocker{blockers === 1 ? "" : "s"}</Badge> : <Badge tone="warn">Awaiting approval</Badge>}
              </p>
              <p className="note">Labelling rules are checked per version. A person must approve the report before export.</p>
              <Link className="btn" href={"/designs/" + id + "/compliance"}>Review compliance</Link>
            </section>
          </div>
          <section className="card">
            <div className="row" style={{ justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
              <h2 style={{ margin: 0 }}>Preflight {pre && (pre.overallPass ? <Badge tone="ok">Pass</Badge> : <Badge tone="bad">Fail</Badge>)}</h2>
              <button className="btn" disabled={busy} onClick={() => void runPreflight()}>{pre ? "Run again" : "Run preflight"}</button>
            </div>
            {!pre && <p className="note">Preflight has not been run for this version.</p>}
            {pre && (
              <table className="t">
                <thead><tr><th>Check</th><th>Result</th><th>Detail</th></tr></thead>
                <tbody>{pre.report.checks.map((c, i) => (
                  <tr key={i}><td>{c.rule}</td>
                    <td><Badge tone={c.state === "PASS" ? "ok" : c.state === "FAIL" ? (c.severity === "BLOCKER" ? "bad" : "warn") : undefined}>{c.state === "NOT_RUN" ? "Not run" : c.state}</Badge></td>
                    <td>{c.detail}</td></tr>
                ))}</tbody>
              </table>
            )}
            {pre?.report.checks.some(c => c.state === "NOT_RUN") && <p className="note">Checks marked "Not run" need the prepress service, which is not built yet. They are not counted as passed.</p>}
          </section>
          <section className="card row" style={{ justifyContent: "space-between", alignItems: "center" }}>
            <div><h2 style={{ marginBottom: 4 }}>Production</h2><p className="note" style={{ margin: 0 }}>Export die files, or send this version to factories for quotes.</p></div>
            <div className="row">
              <button className="btn primary" onClick={() => setExporting(true)}>Export files</button>
              <Link className="btn" href={"/designs/" + id + "/rfq"}>Request quotes</Link>
            </div>
          </section>
          <DesignReview designId={id} doc={doc} role={me.data?.role ?? null} />
          {exporting && (
            <ExportModal designId={id} versionHash={head} complianceApproved={approved} preflight={preState} billing={billing.data}
              onClose={() => setExporting(false)} onExported={billing.reload} />
          )}
        </>
      )}
    </Shell>
  );
}
