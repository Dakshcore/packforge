"use client";
// Export modal: shows the two gates for this exact version, lets the user pick
// a file kind, and downloads what the API returns. When the API runs exports
// on its job queue, the dialog shows the job's progress (D68). PDF/X-4 needs the
// prepress service; the API refuses it (501) when that is not configured.
import { useEffect, useRef, useState } from "react";
import { errorText } from "../lib/api";
import { runJob, stageText, type JobProgress } from "../lib/jobs";
import { Badge, Err } from "./Shell";

interface Billing { credits: number; plan: { name: string; watermarkExports: boolean } | null; creditCostPerAction: Record<string, number> }
interface ExportRes { filename: string; mimeType: string; encoding: "utf8" | "base64"; content: string; watermarked: boolean; watermarkRequired: boolean; creditsRemaining: number }

const KINDS = [
  { kind: "SVG", label: "SVG dieline", note: "Vector outline for review" },
  { kind: "DXF", label: "DXF", note: "CAD file for die-making" },
  { kind: "CF2", label: "CF2", note: "Die-cutting table format" },
  { kind: "PROOF_PDF", label: "Proof PDF", note: "Structure proof, not press-ready" },
  { kind: "PDF_X4", label: "PDF/X-4", note: "Press-ready, through the prepress service" },
] as const;

function download(r: ExportRes): void {
  const bytes = r.encoding === "base64" ? Uint8Array.from(atob(r.content), c => c.charCodeAt(0)) : new TextEncoder().encode(r.content);
  const url = URL.createObjectURL(new Blob([bytes], { type: r.mimeType }));
  const a = document.createElement("a");
  a.href = url; a.download = r.filename; a.click();
  URL.revokeObjectURL(url);
}

export function ExportModal(p: { designId: string; versionHash: string; complianceApproved: boolean; preflight: "pass" | "fail" | "none"; billing: Billing | null; onClose: () => void; onExported: () => void }) {
  const [kind, setKind] = useState<string>("DXF");
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState<string | null>(null);
  const [done, setDone] = useState<ExportRes | null>(null);
  const [progress, setProgress] = useState<JobProgress | null>(null);
  const closeRef = useRef<HTMLButtonElement>(null);
  const onCloseRef = useRef(p.onClose);
  onCloseRef.current = p.onClose;
  useEffect(() => {
    closeRef.current?.focus();
    const onKey = (e: KeyboardEvent) => { if (e.key === "Escape") onCloseRef.current(); };
    window.addEventListener("keydown", onKey);
    return () => window.removeEventListener("keydown", onKey);
  }, []);

  const cost = p.billing?.creditCostPerAction.export ?? 0;
  const credits = done ? done.creditsRemaining : p.billing?.credits ?? 0;
  const unlocked = p.complianceApproved && p.preflight === "pass";
  const canPay = credits >= cost;

  async function go() {
    setBusy(true); setErr(null); setDone(null); setProgress(null);
    try {
      const r = await runJob<ExportRes>("/designs/" + p.designId + "/exports", { kind, designVersionHash: p.versionHash }, setProgress);
      download(r); setDone(r); p.onExported();
    } catch (e) { setErr(errorText(e)); } finally { setBusy(false); setProgress(null); }
  }

  return (
    <div className="modal-back" onClick={e => { if (e.target === e.currentTarget) p.onClose(); }}>
      <div className="modal" role="dialog" aria-modal="true" aria-labelledby="export-title">
        <h2 id="export-title">Export production files</h2>
        <p className="note">Version <span className="mono">{p.versionHash}</span></p>
        <div className="gate">{p.complianceApproved ? <Badge tone="ok">Done</Badge> : <Badge tone="bad">Missing</Badge>}<span>Compliance report approved for this version</span></div>
        <div className="gate">
          {p.preflight === "pass" ? <Badge tone="ok">Done</Badge> : <Badge tone="bad">{p.preflight === "fail" ? "Failed" : "Missing"}</Badge>}
          <span>Latest preflight passes for this version</span>
        </div>
        <div className="kinds" role="radiogroup" aria-label="File kind">
          {KINDS.map(k => (
            <button key={k.kind} type="button" role="radio" aria-checked={kind === k.kind} className={"kind " + (kind === k.kind ? "on" : "")} onClick={() => setKind(k.kind)}>
              {k.label}<small>{k.note}</small>
            </button>
          ))}
        </div>
        <p className="note">
          Cost: {cost} credits. Balance: {credits}.
          {p.billing?.plan?.watermarkExports && " On the " + p.billing.plan.name + " plan, SVG exports carry a watermark; other kinds do not."}
        </p>
        <Err>{err}</Err>
        {!unlocked && <p className="note">Export is locked until both checks above are done.</p>}
        {unlocked && !canPay && <p className="note">Not enough credits for an export.</p>}
        {busy && progress && <p className="note" role="status">{stageText(progress)}</p>}
        {done && <p className="note" role="status">Downloaded {done.filename}{done.watermarked ? " (watermarked)" : ""}. {done.creditsRemaining} credits left.</p>}
        <div className="row" style={{ justifyContent: "flex-end", marginTop: 12 }}>
          <button className="btn" ref={closeRef} onClick={p.onClose}>Close</button>
          <button className="btn primary" disabled={busy || !unlocked || !canPay} onClick={() => void go()}>{busy ? "Exporting..." : "Export " + (KINDS.find(k => k.kind === kind)?.label ?? kind)}</button>
        </div>
      </div>
    </div>
  );
}
