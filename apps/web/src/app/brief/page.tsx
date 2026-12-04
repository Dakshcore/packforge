"use client";
// Brief wizard (screen 3): product -> commercial -> style -> brand. Validates
 // against BRIEF_SCHEMA before navigating to the directions gallery.
import { useRouter } from "next/navigation";
import { useState } from "react";
import { validateBrief, detectBriefConflicts } from "@packforge/shared";
export default function BriefWizard() {
  const router = useRouter();
  const [step, setStep] = useState(0);
  const [f, setF] = useState({ name: "", category: "food", lMm: 90, wMm: 40, hMm: 150, fragile: false, storage: "ambient", channel: "retail_shelf", cost: 18, qty: 1000, minimalism: 35 });
  const set = (k: string, v: string | number | boolean) => setF({ ...f, [k]: v });
  const brief = {
    productName: f.name, category: f.category, dimensions: { lMm: f.lMm, wMm: f.wMm, hMm: f.hMm },
    fragile: f.fragile, storage: f.storage, channel: f.channel, targetUnitCostInr: f.cost,
    quantityTiers: [100, 500, f.qty], style: { minimalism: f.minimalism, moodChips: [], styleTransferOnly: true }, clarifications: [],
  };
  const check = validateBrief(brief);
  const conflicts = check.ok ? detectBriefConflicts(check.value) : [];
  const steps = ["Product", "Commercial", "Style"];
  return (
    <main style={{ maxWidth: 560, margin: "0 auto", padding: 24 }}>
      <h1>New packaging brief</h1>
      <p style={{ opacity: 0.6 }}>Step {step + 1} of {steps.length}: {steps[step]}</p>
      {step === 0 && (<fieldset>
        <label>Product name <input value={f.name} onChange={(e) => set("name", e.target.value)} /></label>
        <label>Category <select value={f.category} onChange={(e) => set("category", e.target.value)}><option>food</option><option>cosmetic</option><option>supplement</option><option>beverage</option><option>electronics</option><option>apparel</option><option>other</option></select></label>
        <label>L mm <input type="number" value={f.lMm} onChange={(e) => set("lMm", Number(e.target.value))} /></label>
        <label>W mm <input type="number" value={f.wMm} onChange={(e) => set("wMm", Number(e.target.value))} /></label>
        <label>H mm <input type="number" value={f.hMm} onChange={(e) => set("hMm", Number(e.target.value))} /></label>
        <label>Channel <select value={f.channel} onChange={(e) => set("channel", e.target.value)}><option value="retail_shelf">retail shelf</option><option value="ecomm_courier">e-comm courier</option><option value="quick_commerce">quick commerce</option><option value="export">export</option></select></label>
      </fieldset>)}
      {step === 1 && (<fieldset>
        <label>Target unit cost (Rs.) <input type="number" value={f.cost} onChange={(e) => set("cost", Number(e.target.value))} /></label>
        <label>Expected qty <input type="number" value={f.qty} onChange={(e) => set("qty", Number(e.target.value))} /></label>
      </fieldset>)}
      {step === 2 && (<fieldset>
        <label>Vibe: minimal <input type="range" min={0} max={100} value={f.minimalism} onChange={(e) => set("minimalism", Number(e.target.value))} /> maximalist</label>
      </fieldset>)}
      {conflicts.map((c) => <p key={c} style={{ color: "#a05a00", fontSize: 13 }}>{c}</p>)}
      <div style={{ display: "flex", gap: 8, marginTop: 16 }}>
        {step > 0 && <button onClick={() => setStep(step - 1)}>Back</button>}
        {step < 2 && <button onClick={() => setStep(step + 1)} disabled={!f.name}>Next</button>}
        {step === 2 && (
          <button onClick={() => router.push("/brief/directions?" + new URLSearchParams({ name: f.name, category: f.category, minimalism: String(f.minimalism) }).toString())} disabled={!check.ok}>
            Generate directions
          </button>
        )}
      </div>
      {!check.ok && <p style={{ color: "#b00", fontSize: 12 }}>{check.errors.length} schema errors</p>}
    </main>
  );
}