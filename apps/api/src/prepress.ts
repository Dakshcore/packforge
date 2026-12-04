// Client for services/prepress (Ghostscript + pikepdf). The service converts a
// PDF to PDF/X-4 and verifies the output before returning it; this client
// checks the version header again and never falls back to the unconverted PDF.
import { HttpException } from "@nestjs/common";

export interface PdfX4Result { bytes: Uint8Array; outputIntent: string; pressStandard: boolean }

export function prepressUrl(): string | null {
  const u = process.env.PREPRESS_URL?.trim();
  return u ? u.replace(/\/$/, "") : null;
}

export async function convertToPdfX4(pdf: Uint8Array, title: string): Promise<PdfX4Result> {
  const base = prepressUrl();
  if (!base) throw new HttpException("PDF/X-4 export needs the prepress service: set PREPRESS_URL. No metadata-only PDF/X is ever produced.", 501);
  const profile = process.env.PREPRESS_PROFILE || "generic-fogra39";
  const form = new FormData();
  form.append("pdf_file", new Blob([new Uint8Array(pdf)], { type: "application/pdf" }), "proof.pdf");
  const url = base + "/pdfx?profile=" + encodeURIComponent(profile) + "&title=" + encodeURIComponent(title);
  let res: Response;
  try {
    res = await fetch(url, { method: "POST", body: form, signal: AbortSignal.timeout(Number(process.env.PREPRESS_TIMEOUT_MS ?? 120000)) });
  } catch (e) {
    throw new HttpException("prepress service unreachable at " + base + ": " + (e as Error).message, 502);
  }
  if (!res.ok) {
    const detail = (await res.text()).slice(0, 2000);
    // 503 from the service means it is up but cannot convert (no Ghostscript or ICC profile).
    throw new HttpException("prepress conversion failed (HTTP " + res.status + "): " + detail, res.status === 503 ? 503 : 502);
  }
  if (res.headers.get("x-pdfx-version") !== "PDF/X-4") throw new HttpException("prepress service returned a PDF without the PDF/X-4 version marker", 502);
  const bytes = new Uint8Array(await res.arrayBuffer());
  if (new TextDecoder().decode(bytes.subarray(0, 5)) !== "%PDF-") throw new HttpException("prepress service returned something that is not a PDF", 502);
  return { bytes, outputIntent: res.headers.get("x-output-intent") ?? "", pressStandard: res.headers.get("x-press-standard") === "true" };
}
