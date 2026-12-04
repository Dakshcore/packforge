"use client";
// RFQ composer: describe the job, find factories that can make it, pick who to
// invite, send. The RFQ pins the current design version.
import Link from "next/link";
import { useParams, useRouter } from "next/navigation";
import { useMemo, useState } from "react";
import { instantiate, sheetBounds } from "@packforge/dielines";
import { Shell, Err, Badge } from "../../../../components/Shell";
import { api, errorText, useLoad, type DesignRes, type Match, type Rfq } from "../../../../lib/api";

interface Template { code: string; family: string }
const PROCESSES = ["offset", "digital", "flexo", "gravure", "screen", "corrugation"];
const inDays = (n: number): string => new Date(Date.now() + n * 86400000).toISOString().slice(0, 10);

export default function RfqComposer() {
  const { id } = useParams<{ id: string }>();
  const router = useRouter();
  const design = useLoad(() => api<DesignRes>("GET", "/designs/" + id), id);
  const templates = useLoad(() => api<Template[]>("GET", "/templates"), "templates");
  const [f, setF] = useState({ qty: 1000, target: "", deadline: inDays(14), questions: "", process: "offset", finishes: "" });
  const [matches, setMatches] = useState<Match[] | null>(null);
  const [picked, setPicked] = useState<string[]>([]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);

  const doc = design.data?.document;
  const family = templates.data?.find(t => t.code === doc?.templateCode)?.family ?? "";
  // The flat sheet the factory must be able to run, from the dieline itself.
  const sheet = useMemo(() => {
    if (!doc) return null;
    try {
      const b = sheetBounds(instantiate(doc.templateCode, doc.params).graph);
      return { w: Math.ceil(b.maxX - b.minX), h: Math.ceil(b.maxY - b.minY) };
    } catch { return null; }
  }, [doc]);

  async function find() {
    if (!doc || !sheet) return;
    setBusy(true); setErr(null);
    try {
      const m = await api<Match[]>("POST", "/match", {
        process: f.process, substrate: doc.materials.substrate, sheetW: sheet.w, sheetH: sheet.h, qty: f.qty, dielineFamily: family,
        finishes: f.finishes.split(",").map(s => s.trim()).filter(Boolean),
      });
      setMatches(m); setPicked(m.filter(x => x.eligible).map(x => x.factory.id));
    } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }
  async function send() {
    if (!doc) return;
    setBusy(true); setErr(null);
    try {
      const rfq = await api<Rfq>("POST", "/rfqs", {
        designId: id, designVersionHash: doc.versionHash, qty: f.qty, deadlineIso: new Date(f.deadline + "T00:00:00Z").toISOString(),
        questions: f.questions.split("\n").map(s => s.trim()).filter(Boolean),
        ...(Number(f.target) > 0 ? { targetUnitPriceInr: Number(f.target) } : {}),
      });
      await api("POST", "/rfqs/" + rfq.id + "/invite", { factoryIds: picked });
      router.push("/rfqs/" + rfq.id);
    } catch (e) { setErr(errorText(e)); setBusy(false); }
  }
  const toggle = (fid: string) => setPicked(picked.includes(fid) ? picked.filter(x => x !== fid) : [...picked, fid]);

  return (
    <Shell title="Request quotes" sub={<>Version <span className="mono">{doc?.versionHash ?? ""}</span>. <Link href={"/designs/" + id}>Back to design</Link></>}>
      <Err>{err ?? design.error}</Err>
      <section className="card">
        <h2>The job</h2>
        <div className="row">
          <label className="field">Quantity<input type="number" min={1} value={f.qty} onChange={e => { setF({ ...f, qty: Number(e.target.value) }); setMatches(null); }} /></label>
          <label className="field">Target unit price (Rs., optional)<input type="number" min={0} step="0.01" value={f.target} onChange={e => setF({ ...f, target: e.target.value })} /></label>
          <label className="field">Quotes due by<input type="date" value={f.deadline} min={inDays(1)} onChange={e => setF({ ...f, deadline: e.target.value })} /></label>
        </div>
        <label className="field" style={{ marginTop: 12 }}>Questions for factories (one per line, optional)
          <textarea rows={3} value={f.questions} onChange={e => setF({ ...f, questions: e.target.value })} /></label>
        {doc && sheet && <p className="note" style={{ marginBottom: 0 }}>From the design: {doc.templateCode} ({family}), {doc.materials.substrate} {doc.materials.gsm} gsm, flat sheet {sheet.w} x {sheet.h} mm.</p>}
      </section>
      <section className="card">
        <h2>Find factories</h2>
        <div className="row">
          <label className="field">Print process
            <select value={f.process} onChange={e => { setF({ ...f, process: e.target.value }); setMatches(null); }}>{PROCESSES.map(p => <option key={p}>{p}</option>)}</select></label>
          <label className="field">Finishes needed (comma separated)<input value={f.finishes} placeholder="foil, spot-uv" onChange={e => { setF({ ...f, finishes: e.target.value }); setMatches(null); }} /></label>
          <button className="btn" disabled={busy || !doc || !sheet || f.qty < 1} onClick={() => void find()}>Find factories</button>
        </div>
        {matches?.length === 0 && <p className="note">No verified factories yet. Factories appear here once a platform admin has verified them. See <Link href="/factories">Factories</Link>.</p>}
        {matches && matches.length > 0 && (
          <table className="t" style={{ marginTop: 12 }}>
            <thead><tr><th>Invite</th><th>Factory</th><th>Location</th><th className="num">Score</th><th>Why</th></tr></thead>
            <tbody>{matches.map(m => (
              <tr key={m.factory.id}>
                <td><input type="checkbox" aria-label={"Invite " + m.factory.legalName} disabled={!m.eligible} checked={picked.includes(m.factory.id)} onChange={() => toggle(m.factory.id)} /></td>
                <td>{m.factory.legalName}<br /><span className="note">Lead time {m.factory.leadTimeDays} days{m.factory.rating > 0 ? ", rating " + m.factory.rating : ", not rated yet"}</span></td>
                <td>{m.factory.location.city}, {m.factory.location.state}</td>
                <td className="num">{m.eligible ? m.score : ""}</td>
                <td>{m.eligible ? <Badge tone="ok">Eligible</Badge> : <Badge tone="bad">Not eligible</Badge>} {(m.eligible ? m.reasons : m.disqualifications).join(", ")}</td>
              </tr>
            ))}</tbody>
          </table>
        )}
      </section>
      <div className="row" style={{ justifyContent: "flex-end", alignItems: "center" }}>
        <span className="note">{matches ? picked.length + " selected" : "Find factories before sending."}</span>
        <button className="btn primary" disabled={busy || picked.length === 0 || !f.deadline} onClick={() => void send()}>Send RFQ</button>
      </div>
    </Shell>
  );
}
