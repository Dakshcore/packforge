"use client";
// Factory storefront: directory of verified factories, plus onboarding for an
// org that runs a factory. New listings stay pending until an admin verifies.
import { useState } from "react";
import { Shell, Err, Badge } from "../../components/Shell";
import { api, errorText, useLoad, type Factory } from "../../lib/api";

const PROCESSES = ["offset", "digital", "flexo", "gravure", "screen", "corrugation"];
const list = (s: string): string[] => s.split(",").map(x => x.trim()).filter(Boolean);
const EMPTY = {
  legalName: "", gstin: "", udyamReg: "", city: "", state: "", lat: "", lng: "", processes: ["offset"] as string[], substrates: "SBS, KRAFT",
  sheetW: 720, sheetH: 1020, minQty: 500, leadTimeDays: 12, capacityPerMonth: 100000, certifications: "", finishes: "", dielineFamilies: "tuck-end", description: "",
};

function FactoryCard({ f }: { f: Factory }) {
  return (
    <section className="card">
      <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
        <h2 style={{ margin: 0 }}>{f.legalName}</h2>
        <Badge tone={f.status === "verified" ? "ok" : f.status === "pending" ? "warn" : "bad"}>{f.status}</Badge>
      </div>
      <p className="note">{f.location.city}, {f.location.state}{f.rating > 0 ? ". Rating " + f.rating : ""}</p>
      {f.description && <p>{f.description}</p>}
      <table className="t"><tbody>
        <tr><td>Processes</td><td>{f.processes.join(", ")}</td></tr>
        <tr><td>Substrates</td><td>{f.substrates.join(", ")}</td></tr>
        <tr><td>Box styles</td><td>{f.dielineFamilies.join(", ")}</td></tr>
        <tr><td>Finishes</td><td>{f.finishes.join(", ") || "None listed"}</td></tr>
        <tr><td>Certifications</td><td>{f.certifications.join(", ") || "None listed"}</td></tr>
        <tr><td>Max sheet</td><td>{f.maxSheetSizeMm.w} x {f.maxSheetSizeMm.h} mm</td></tr>
        <tr><td>Minimum order</td><td>{f.minQty.toLocaleString("en-IN")} units, {f.leadTimeDays} days lead time</td></tr>
      </tbody></table>
    </section>
  );
}

export default function FactoriesPage() {
  const all = useLoad(() => api<Factory[]>("GET", "/factories"), "factories");
  const [f, setF] = useState(EMPTY);
  const [open, setOpen] = useState(false);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [issues, setIssues] = useState<string[]>([]);
  const verified = (all.data ?? []).filter(x => x.status === "verified");
  const pending = (all.data ?? []).filter(x => x.status !== "verified");
  const set = (k: keyof typeof EMPTY, v: string | number | string[]) => setF({ ...f, [k]: v });

  async function submit() {
    setBusy(true); setErr(null); setIssues([]);
    try {
      await api("POST", "/factories", {
        legalName: f.legalName, gstin: f.gstin.trim().toUpperCase(), udyamReg: f.udyamReg.trim().toUpperCase(),
        location: { lat: Number(f.lat), lng: Number(f.lng), city: f.city, state: f.state },
        processes: f.processes, substrates: list(f.substrates), maxSheetSizeMm: { w: f.sheetW, h: f.sheetH }, minQty: f.minQty,
        certifications: list(f.certifications), finishes: list(f.finishes), leadTimeDays: f.leadTimeDays, capacityPerMonth: f.capacityPerMonth,
        dielineFamilies: list(f.dielineFamilies), ...(f.description.trim() ? { description: f.description.trim() } : {}),
      });
      setF(EMPTY); setOpen(false); all.reload();
    } catch (e) {
      setErr(errorText(e));
      const raw = (e as { data?: { issues?: unknown[] } }).data?.issues ?? [];
      setIssues(raw.map(i => (typeof i === "string" ? i : [(i as { path?: string }).path, (i as { message?: string }).message].filter(Boolean).join(": "))));
    } finally { setBusy(false); }
  }
  const num = (k: "sheetW" | "sheetH" | "minQty" | "leadTimeDays" | "capacityPerMonth", label: string) => (
    <label className="field">{label}<input type="number" min={1} value={f[k]} onChange={e => set(k, Number(e.target.value))} /></label>
  );
  const txt = (k: "legalName" | "gstin" | "udyamReg" | "city" | "state" | "lat" | "lng" | "substrates" | "certifications" | "finishes" | "dielineFamilies", label: string, ph?: string) => (
    <label className="field">{label}<input value={f[k]} placeholder={ph} onChange={e => set(k, e.target.value)} /></label>
  );

  return (
    <Shell title="Factories" sub="Verified print and packaging factories you can invite to quote.">
      <Err>{all.error}</Err>
      {all.loading && <p className="note">Loading factories...</p>}
      {!all.loading && !all.error && verified.length === 0 && (
        <p className="note">No verified factories yet. A listing is verified only after a live GSTIN/Udyam registry check and an admin document check. The registry check is not built yet, so nothing can be verified outside a development stub.</p>
      )}
      <div className="grid2">{verified.map(x => <FactoryCard key={x.id} f={x} />)}</div>

      {pending.length > 0 && <><h2 style={{ marginTop: 8 }}>Your listings awaiting verification</h2><div className="grid2">{pending.map(x => <FactoryCard key={x.id} f={x} />)}</div></>}

      <section className="card">
        <div className="row" style={{ justifyContent: "space-between", alignItems: "center" }}>
          <div><h2 style={{ marginBottom: 4 }}>Run a factory?</h2><p className="note" style={{ margin: 0 }}>List it here. Buyers see it once it is verified.</p></div>
          <button className="btn" onClick={() => setOpen(!open)}>{open ? "Cancel" : "List your factory"}</button>
        </div>
        {open && (
          <form style={{ marginTop: 16 }} onSubmit={e => { e.preventDefault(); void submit(); }}>
            <Err>{err}</Err>
            {issues.length > 0 && <ul className="note">{issues.map((i, n) => <li key={n}>{i}</li>)}</ul>}
            <div className="row">
              {txt("legalName", "Legal name")}{txt("gstin", "GSTIN", "07AAECC1234E1Z5")}{txt("udyamReg", "Udyam registration", "UDYAM-DL-09-0012345")}
              {txt("city", "City")}{txt("state", "State")}{txt("lat", "Latitude", "28.61")}{txt("lng", "Longitude", "77.21")}
            </div>
            <fieldset style={{ border: 0, padding: 0, margin: "12px 0" }}>
              <legend className="note">Print processes</legend>
              <div className="row">{PROCESSES.map(p => (
                <label key={p} style={{ display: "flex", gap: 4, fontSize: 14 }}>
                  <input type="checkbox" checked={f.processes.includes(p)} onChange={() => set("processes", f.processes.includes(p) ? f.processes.filter(x => x !== p) : [...f.processes, p])} />{p}</label>
              ))}</div>
            </fieldset>
            <div className="row">
              {txt("substrates", "Substrates (comma separated)")}{txt("dielineFamilies", "Box styles (comma separated)")}
              {txt("finishes", "Finishes (comma separated)")}{txt("certifications", "Certifications (comma separated)")}
              {num("sheetW", "Max sheet width (mm)")}{num("sheetH", "Max sheet height (mm)")}{num("minQty", "Minimum order qty")}
              {num("leadTimeDays", "Lead time (days)")}{num("capacityPerMonth", "Capacity per month")}
            </div>
            <label className="field" style={{ marginTop: 12 }}>Description (optional)<textarea rows={2} value={f.description} onChange={e => set("description", e.target.value)} /></label>
            <div className="row" style={{ justifyContent: "flex-end", marginTop: 12 }}>
              <button className="btn primary" disabled={busy || !f.legalName || !f.gstin || !f.udyamReg || !f.city || !f.state || f.lat === "" || f.lng === "" || f.processes.length === 0}>Submit for verification</button>
            </div>
          </form>
        )}
      </section>
    </Shell>
  );
}
