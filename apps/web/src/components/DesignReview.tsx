"use client";
// Review trail for a design (D70): the version history with a compare view,
// comments pinned to panels, and approval decisions per version. Everything
// reads and writes the API's design endpoints; the page passes the head doc.
import { useMemo, useState } from "react";
import { instantiate } from "@packforge/dielines";
import { Badge } from "./Shell";
import { api, errorText, shortHash, useLoad, type DesignDoc } from "../lib/api";

export interface VersionRow { version: number; versionHash: string; parentVersionHash: string | null; createdById: string; createdAt: string }
export interface DocDiff {
  materialChanged: boolean; paramsChanged: string[];
  textChanges: Array<{ panelId: string; textId: string; field: string; from: unknown; to: unknown }>;
}
export interface CommentRow {
  id: string; designVersionHash: string; authorId: string; body: string; mentions: string[];
  anchor: { kind: "panel2d" | "point3d"; panelId?: string; x?: number; y?: number }; status: "open" | "resolved"; createdAt: string;
}
type Decision = "approved" | "changes-requested";
export interface ApprovalTrail {
  trail: Array<{ decision: Decision; designVersionHash: string; actorId: string; actorRole: string; note?: string; atIso: string }>;
  headVersionHash: string; headDecision: Decision | null;
}

const when = (iso: string): string => new Date(iso).toLocaleString("en-IN", { dateStyle: "medium", timeStyle: "short" });
const DECISION: Record<Decision, { label: string; tone: "ok" | "warn" }> = {
  approved: { label: "Approved", tone: "ok" },
  "changes-requested": { label: "Changes requested", tone: "warn" },
};
function lastDecision(trail: ApprovalTrail["trail"], hash: string): Decision | null {
  const evs = trail.filter(e => e.designVersionHash === hash);
  return evs.length ? evs[evs.length - 1]!.decision : null;
}
function DecisionBadge({ d }: { d: Decision | null }) {
  return d ? <Badge tone={DECISION[d].tone}>{DECISION[d].label}</Badge> : <Badge>No decision</Badge>;
}

// Panel names and centres from the dieline, so comments can be pinned by name.
function usePanels(doc: DesignDoc): Array<{ id: string; name: string; x: number; y: number }> {
  return useMemo(() => {
    try {
      return instantiate(doc.templateCode, doc.params).graph.panels.map(p => {
        const xs = p.polygon.map(q => q.x), ys = p.polygon.map(q => q.y);
        const r = (n: number) => Math.round(n * 10) / 10;
        return { id: p.id, name: p.name, x: r((Math.max(...xs) - Math.min(...xs)) / 2), y: r((Math.max(...ys) - Math.min(...ys)) / 2) };
      });
    } catch {
      return doc.panels.map(p => ({ id: p.panelId, name: p.panelId, x: 0, y: 0 }));
    }
  }, [doc.templateCode, doc.params, doc.panels]);
}

function Mentions({ body }: { body: string }) {
  const parts = body.split(/(@[a-zA-Z0-9_-]+)/g);
  return <>{parts.map((s, i) => (i % 2 ? <strong key={i}>{s}</strong> : s))}</>;
}

const fmt = (v: unknown): string => {
  if (v === null || v === undefined) return "";
  if (Array.isArray(v)) return v.map(n => (typeof n === "number" ? Math.round(n * 10) / 10 : String(n))).join(", ") + " mm";
  return String(v);
};
const CHANGE: Record<string, string> = { text: "Text changed", position: "Moved", added: "Added", deleted: "Removed" };

export function DesignReview({ designId, doc, role }: { designId: string; doc: DesignDoc; role: string | null }) {
  const head = doc.versionHash;
  const versions = useLoad(() => api<VersionRow[]>("GET", "/designs/" + designId + "/versions"), designId + head);
  const comments = useLoad(() => api<CommentRow[]>("GET", "/designs/" + designId + "/comments"), designId);
  const approvals = useLoad(() => api<ApprovalTrail>("GET", "/designs/" + designId + "/approvals"), designId);
  const panels = usePanels(doc);
  const panelName = (id?: string) => panels.find(p => p.id === id)?.name ?? id ?? "";
  const canDecide = role !== null && role !== "Viewer";
  const trail = approvals.data?.trail ?? [];
  const list = versions.data ?? [];
  const versionOf = (hash: string) => list.find(v => v.versionHash === hash)?.version;

  return (
    <>
      <Versions designId={designId} head={head} list={list} error={versions.error} loading={versions.loading}
        trail={trail} comments={comments.data ?? []} panelName={panelName} />
      <div className="grid2">
        <Comments designId={designId} head={head} rows={comments.data ?? []} error={comments.error} reload={comments.reload}
          panels={panels} panelName={panelName} versionOf={versionOf} canResolve={canDecide} />
        <Approvals designId={designId} head={head} data={approvals.data} error={approvals.error} reload={approvals.reload}
          canDecide={canDecide} versionOf={versionOf} />
      </div>
    </>
  );
}

function Versions({ designId, head, list, error, loading, trail, comments, panelName }: {
  designId: string; head: string; list: VersionRow[]; error: string | null; loading: boolean;
  trail: ApprovalTrail["trail"]; comments: CommentRow[]; panelName: (id?: string) => string;
}) {
  // Default comparison: the previous version against the head.
  const [pick, setPick] = useState<{ from: string; to: string } | null>(null);
  const prev = list.length > 1 ? list[list.length - 2]!.versionHash : "";
  const from = pick?.from ?? prev;
  const to = pick?.to ?? head;
  const ready = Boolean(from && to && from !== to);
  const diff = useLoad<{ diff: DocDiff; a: DesignDoc; b: DesignDoc } | null>(async () => {
    if (!ready) return null;
    const base = "/designs/" + designId;
    const [d, a, b] = await Promise.all([
      api<DocDiff>("GET", base + "/diff?" + new URLSearchParams({ from, to }).toString()),
      api<DesignDoc>("GET", base + "/versions/" + encodeURIComponent(from)),
      api<DesignDoc>("GET", base + "/versions/" + encodeURIComponent(to)),
    ]);
    return { diff: d, a, b };
  }, designId + ":" + from + ":" + to);

  const label = (v: VersionRow) => "v" + v.version + " · " + shortHash(v.versionHash) + (v.versionHash === head ? " (current)" : "");
  const roleOf = (a: DesignDoc, panelId: string, textId: string) =>
    a.panels.find(p => p.panelId === panelId)?.texts.find(t => t.id === textId)?.role ?? textId;
  const d = diff.data;
  const changes = d ? d.diff.textChanges.length + d.diff.paramsChanged.length + (d.diff.materialChanged ? 1 : 0) : 0;

  return (
    <section className="card" data-testid="versions">
      <h2>Versions</h2>
      {error && <div className="err">{error}</div>}
      {loading && !list.length && <p className="note">Loading versions...</p>}
      {list.length > 0 && (
        <table className="t">
          <thead><tr><th>Version</th><th>Hash</th><th>Saved by</th><th>Saved</th><th>Review</th><th className="num">Open comments</th></tr></thead>
          <tbody>{[...list].reverse().map(v => (
            <tr key={v.versionHash} data-testid="version-row">
              <td>v{v.version}{v.versionHash === head && <> <Badge tone="ok">Current</Badge></>}</td>
              <td className="mono">{shortHash(v.versionHash)}</td>
              <td>{v.createdById}</td>
              <td>{when(v.createdAt)}</td>
              <td><DecisionBadge d={lastDecision(trail, v.versionHash)} /></td>
              <td className="num">{comments.filter(c => c.designVersionHash === v.versionHash && c.status === "open").length}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
      {list.length === 1 && <p className="note">This design has one version. Save a change in the editor to compare versions.</p>}
      {list.length > 1 && (
        <div style={{ marginTop: 16 }} data-testid="compare">
          <div className="row">
            <label className="field">Compare
              <select aria-label="Compare from" value={from} onChange={e => setPick({ from: e.target.value, to })}>
                {list.map(v => <option key={v.versionHash} value={v.versionHash}>{label(v)}</option>)}
              </select>
            </label>
            <label className="field">with
              <select aria-label="Compare to" value={to} onChange={e => setPick({ from, to: e.target.value })}>
                {list.map(v => <option key={v.versionHash} value={v.versionHash}>{label(v)}</option>)}
              </select>
            </label>
          </div>
          {!ready && <p className="note">Pick two different versions.</p>}
          {ready && diff.error && <div className="err" role="alert">Could not compare: {diff.error}</div>}
          {ready && diff.loading && !d && <p className="note">Comparing...</p>}
          {ready && d && (
            <div data-testid="diff" style={{ marginTop: 12 }}>
              <p className="note" data-testid="diff-summary">
                {changes === 0 ? "No differences in materials, dimensions or text." : changes + " change" + (changes === 1 ? "" : "s") + "."} Artwork is not compared.
              </p>
              {(d.diff.materialChanged || d.diff.paramsChanged.length > 0) && (
                <table className="t" style={{ marginBottom: 12 }}>
                  <thead><tr><th>Setting</th><th>Before</th><th>After</th></tr></thead>
                  <tbody>
                    {d.diff.materialChanged && (
                      <tr><td>Material</td><td>{d.a.materials.substrate}, {d.a.materials.gsm} gsm</td><td>{d.b.materials.substrate}, {d.b.materials.gsm} gsm</td></tr>
                    )}
                    {d.diff.paramsChanged.map(k => (
                      <tr key={k}><td>{k}</td><td>{d.a.params[k] ?? ""} mm</td><td>{d.b.params[k] ?? ""} mm</td></tr>
                    ))}
                  </tbody>
                </table>
              )}
              {d.diff.textChanges.length > 0 && (
                <table className="t">
                  <thead><tr><th>Panel</th><th>Element</th><th>Change</th><th>Before</th><th>After</th></tr></thead>
                  <tbody>{d.diff.textChanges.map((c, i) => (
                    <tr key={i} data-testid="diff-row">
                      <td>{panelName(c.panelId)}</td>
                      <td>{roleOf(c.field === "added" ? d.b : d.a, c.panelId, c.textId)}</td>
                      <td>{CHANGE[c.field] ?? c.field}</td>
                      <td>{fmt(c.from)}</td>
                      <td>{fmt(c.to)}</td>
                    </tr>
                  ))}</tbody>
                </table>
              )}
            </div>
          )}
        </div>
      )}
    </section>
  );
}

function Comments({ designId, head, rows, error, reload, panels, panelName, versionOf, canResolve }: {
  designId: string; head: string; rows: CommentRow[]; error: string | null; reload: () => void;
  panels: Array<{ id: string; name: string; x: number; y: number }>; panelName: (id?: string) => string;
  versionOf: (hash: string) => number | undefined; canResolve: boolean;
}) {
  const [body, setBody] = useState("");
  const [panelId, setPanelId] = useState("");
  const [showResolved, setShowResolved] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const target = panels.find(p => p.id === panelId) ?? panels[0];
  const resolved = rows.filter(c => c.status === "resolved").length;
  const shown = rows.filter(c => showResolved || c.status === "open");

  async function post() {
    if (!target || !body.trim()) return;
    setBusy(true); setErr(null);
    try {
      await api("POST", "/designs/" + designId + "/comments", {
        designVersionHash: head, body, anchor: { kind: "panel2d", panelId: target.id, x: target.x, y: target.y },
      });
      setBody("");
      reload();
    } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }
  async function resolve(id: string) {
    setErr(null);
    try { await api("POST", "/comments/" + id + "/resolve", {}); reload(); } catch (e) { setErr(errorText(e)); reload(); }
  }

  return (
    <section className="card" data-testid="comments">
      <h2>Comments</h2>
      {(err ?? error) && <div className="err" role="alert">{err ?? error}</div>}
      {rows.length === 0 && !error && <p className="note">No comments yet.</p>}
      {rows.length > 0 && resolved === rows.length && <p className="note">No open comments.</p>}
      {resolved > 0 && (
        <label className="note" style={{ display: "block", marginBottom: 8 }}>
          <input type="checkbox" checked={showResolved} onChange={e => setShowResolved(e.target.checked)} /> Show {resolved} resolved
        </label>
      )}
      <ul style={{ listStyle: "none", padding: 0, margin: 0 }}>
        {shown.map(c => (
          <li key={c.id} data-testid="comment" style={{ borderTop: "1px solid var(--line)", padding: "8px 0", opacity: c.status === "resolved" ? 0.6 : 1 }}>
            <div className="note">
              <strong style={{ color: "var(--ink)" }}>{c.authorId}</strong> on {c.anchor.kind === "panel2d" ? panelName(c.anchor.panelId) : "3D view"},{" "}
              v{versionOf(c.designVersionHash) ?? "?"}{c.designVersionHash !== head && " (older version)"}, {when(c.createdAt)}
              {c.status === "resolved" && <> <Badge>Resolved</Badge></>}
            </div>
            <p style={{ margin: "4px 0" }}><Mentions body={c.body} /></p>
            {c.status === "open" && canResolve && <button className="btn" onClick={() => void resolve(c.id)}>Resolve</button>}
          </li>
        ))}
      </ul>
      <form style={{ marginTop: 12 }} onSubmit={e => { e.preventDefault(); void post(); }}>
        <label className="field">Panel
          <select value={target?.id ?? ""} onChange={e => setPanelId(e.target.value)}>
            {panels.map(p => <option key={p.id} value={p.id}>{p.name}</option>)}
          </select>
        </label>
        <label className="field" style={{ marginTop: 8 }}>Comment on this version (use @name to mention someone)
          <textarea rows={3} value={body} onChange={e => setBody(e.target.value)} />
        </label>
        <button className="btn primary" style={{ marginTop: 8 }} disabled={busy || !body.trim() || !target}>Post comment</button>
      </form>
    </section>
  );
}

function Approvals({ designId, head, data, error, reload, canDecide, versionOf }: {
  designId: string; head: string; data: ApprovalTrail | null; error: string | null; reload: () => void;
  canDecide: boolean; versionOf: (hash: string) => number | undefined;
}) {
  const [note, setNote] = useState("");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  async function decide(decision: Decision) {
    setBusy(true); setErr(null);
    try {
      await api("POST", "/designs/" + designId + "/approvals", { designVersionHash: head, decision, ...(note.trim() ? { note: note.trim() } : {}) });
      setNote("");
      reload();
    } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }
  const trail = [...(data?.trail ?? [])].reverse();
  return (
    <section className="card" data-testid="approvals">
      <h2>Approval</h2>
      {(err ?? error) && <div className="err" role="alert">{err ?? error}</div>}
      {data && <p>This version: <span data-testid="head-decision"><DecisionBadge d={data.headDecision} /></span></p>}
      {canDecide ? (
        <form onSubmit={e => e.preventDefault()}>
          <label className="field">Note (optional)
            <input value={note} onChange={e => setNote(e.target.value)} />
          </label>
          <div className="row" style={{ marginTop: 8 }}>
            <button type="button" className="btn primary" disabled={busy} onClick={() => void decide("approved")}>Approve this version</button>
            <button type="button" className="btn" disabled={busy} onClick={() => void decide("changes-requested")}>Request changes</button>
          </div>
        </form>
      ) : <p className="note">Viewers can comment but cannot approve.</p>}
      {trail.length > 0 && (
        <table className="t" style={{ marginTop: 12 }}>
          <thead><tr><th>Decision</th><th>Version</th><th>By</th><th>When</th></tr></thead>
          <tbody>{trail.map((e, i) => (
            <tr key={i} data-testid="approval-row">
              <td><DecisionBadge d={e.decision} />{e.note && <div className="note">{e.note}</div>}</td>
              <td>v{versionOf(e.designVersionHash) ?? "?"}{e.designVersionHash === head ? "" : " (older)"}</td>
              <td>{e.actorId} ({e.actorRole})</td>
              <td>{when(e.atIso)}</td>
            </tr>
          ))}</tbody>
        </table>
      )}
      <p className="note" style={{ marginTop: 8 }}>Decisions apply to one version. Saving a new version starts its review again.</p>
    </section>
  );
}
