"use client";
// Projects list: create a project, add a design from a dieline template.
import Link from "next/link";
import { useRouter } from "next/navigation";
import { useState } from "react";
import { Shell, Err } from "../../components/Shell";
import { api, errorText, shortHash, useLoad, type DesignRes } from "../../lib/api";

interface Project { id: string; name: string; designs: Array<{ id: string; templateCode: string; headVersion: number; headVersionHash: string }> }
interface Template { code: string; family: string; name: string; required: string[] }
const DEFAULTS: Record<string, number> = { L: 90, W: 40, H: 150, bandHeight: 60, width: 120, height: 160 };

// Sample back-panel copy for a packaged food. It gives the compliance review
// something real to check; every line is meant to be replaced.
const T = (id: string, role: string, text: string, y: number) => ({ id, role, text, x: 10, y, fontSizeMm: 2, fontFamily: "Inter", anchor: "start", color: "#000" });
const SAMPLE_PANELS = [{
  panelId: "back",
  graphics: [{ id: "bc1", kind: "barcode", svg: "", source: "engine", digits: "8901234567890" }],
  texts: [
    T("t1", "net-quantity", "Net Qty: 100 g", 10), T("t2", "mrp", "MRP Rs. 299 incl. of all taxes", 20),
    T("t3", "manufacturer", "Mfd by ACME", 30), T("t4", "consumer-care", "care@acme.in", 40),
    T("t5", "country-of-origin", "Origin: India", 50), T("t6", "fssai-license", "FSSAI Lic. No. 10012345678901", 60),
    T("t7", "veg-mark", "[Veg]", 70), T("t8", "ingredients", "Ingredients: ...", 80),
  ],
  finishes: [],
}];

export default function ProjectsPage() {
  const router = useRouter();
  const projects = useLoad(() => api<Project[]>("GET", "/projects"), "projects");
  const templates = useLoad(() => api<Template[]>("GET", "/templates"), "templates");
  const substrates = useLoad(() => api<Record<string, { name: string }>>("GET", "/substrates"), "substrates");
  const [name, setName] = useState("");
  const [err, setErr] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);
  const [openFor, setOpenFor] = useState<string | null>(null);
  const [f, setF] = useState({ templateCode: "STE", substrate: "SBS", gsm: 350, sample: true, params: { ...DEFAULTS } });
  const tpl = templates.data?.find(t => t.code === f.templateCode);

  async function run(fn: () => Promise<void>) {
    setBusy(true); setErr(null);
    try { await fn(); } catch (e) { setErr(errorText(e)); } finally { setBusy(false); }
  }
  const createProject = () => run(async () => {
    await api("POST", "/projects", { name });
    setName(""); projects.reload();
  });
  const createDesign = (projectId: string) => run(async () => {
    const params = Object.fromEntries((tpl?.required ?? []).map(k => [k, f.params[k] ?? 0]));
    const d = await api<DesignRes>("POST", "/projects/" + projectId + "/designs", { templateCode: f.templateCode, params, substrate: f.substrate, gsm: f.gsm });
    if (f.sample) {
      // Templates without a "back" panel reject the sample copy; the design still exists.
      try { await api("POST", "/designs/" + d.id + "/versions", { parentVersionHash: d.document.versionHash, panels: SAMPLE_PANELS }); } catch { /* keep the empty design */ }
    }
    router.push("/designs/" + d.id);
  });

  return (
    <Shell title="Projects" sub="Each project holds designs. A design is a versioned document built on a dieline template.">
      <Err>{err ?? projects.error}</Err>
      <form className="card row" onSubmit={e => { e.preventDefault(); void createProject(); }}>
        <label className="field">New project name<input value={name} onChange={e => setName(e.target.value)} maxLength={120} /></label>
        <button className="btn primary" disabled={busy || !name.trim()}>Create project</button>
      </form>
      {projects.loading && <p className="note">Loading projects...</p>}
      {projects.data?.length === 0 && <p className="note">No projects yet. Create one above to start.</p>}
      {projects.data?.map(p => (
        <section className="card" key={p.id}>
          <div className="row" style={{ justifyContent: "space-between", alignItems: "center", marginBottom: 8 }}>
            <h2 style={{ margin: 0 }}>{p.name}</h2>
            <button className="btn" onClick={() => setOpenFor(openFor === p.id ? null : p.id)}>{openFor === p.id ? "Cancel" : "Add design"}</button>
          </div>
          {p.designs.length === 0 && openFor !== p.id && <p className="note">No designs in this project.</p>}
          {p.designs.length > 0 && (
            <table className="t">
              <thead><tr><th>Template</th><th>Version</th><th>Hash</th><th /></tr></thead>
              <tbody>{p.designs.map(d => (
                <tr key={d.id}><td>{d.templateCode}</td><td>v{d.headVersion}</td><td className="mono">{shortHash(d.headVersionHash)}</td>
                  <td className="num"><Link className="btn" href={"/designs/" + d.id}>Open</Link></td></tr>
              ))}</tbody>
            </table>
          )}
          {openFor === p.id && (
            <form className="row" style={{ marginTop: 12 }} onSubmit={e => { e.preventDefault(); void createDesign(p.id); }}>
              <label className="field">Template
                <select value={f.templateCode} onChange={e => setF({ ...f, templateCode: e.target.value })}>
                  {templates.data?.map(t => <option key={t.code} value={t.code}>{t.name}</option>)}
                </select></label>
              {tpl?.required.map(k => (
                <label className="field" key={k}>{k} (mm)
                  <input type="number" min={1} style={{ minWidth: 80, width: 80 }} value={f.params[k] ?? ""} onChange={e => setF({ ...f, params: { ...f.params, [k]: Number(e.target.value) } })} /></label>
              ))}
              <label className="field">Substrate
                <select value={f.substrate} onChange={e => setF({ ...f, substrate: e.target.value })}>
                  {Object.entries(substrates.data ?? {}).map(([code, s]) => <option key={code} value={code}>{s.name}</option>)}
                </select></label>
              <label className="field">GSM<input type="number" min={1} style={{ minWidth: 80, width: 80 }} value={f.gsm} onChange={e => setF({ ...f, gsm: Number(e.target.value) })} /></label>
              <label className="note" style={{ display: "flex", gap: 6, alignItems: "center" }}>
                <input type="checkbox" checked={f.sample} onChange={e => setF({ ...f, sample: e.target.checked })} />Add sample food label copy</label>
              <button className="btn primary" disabled={busy}>Create design</button>
            </form>
          )}
        </section>
      ))}
    </Shell>
  );
}
