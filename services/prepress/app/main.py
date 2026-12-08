# PackForge prepress: PDF -> PDF/X-4 through Ghostscript with a real ICC output
# intent, plus a structural PDF/X check. It never reports a pass it did not
# measure: checks it cannot run come back as passed=None with a NOT_RUN reason.
import os
import shutil
import subprocess
import tempfile
from dataclasses import dataclass
from pathlib import Path

import pikepdf
from fastapi import FastAPI, File, HTTPException, Query, UploadFile
from fastapi.responses import JSONResponse, Response

app = FastAPI(title="PackForge Prepress", version="1.1.0")

MAX_UPLOAD_BYTES = 50 * 1024 * 1024
GS_TIMEOUT_S = 120


@dataclass(frozen=True)
class Profile:
    icc_file: str  # file name inside PREPRESS_ICC_DIR, or an absolute path
    condition: str  # OutputCondition
    identifier: str  # OutputConditionIdentifier (registered name)
    tac_limit_pct: int
    press_standard: bool


def _gs_default_cmyk() -> str:
    """Ghostscript's bundled CMYK profile. Linux distributions keep it in different places:
    share/ghostscript/<version>/iccprofiles (Ghostscript's own layout; on Debian and Ubuntu a
    link to share/color/icc/ghostscript), share/ghostscript/iccprofiles (Arch), or only
    share/color/icc/ghostscript. Looked for under /usr and under the prefix gs is installed in."""
    gs = shutil.which("gs")
    prefixes = [Path("/usr")] + ([Path(gs).resolve().parent.parent] if gs else [])
    for prefix in dict.fromkeys(prefixes):
        share = prefix / "share"
        newest_first = sorted(share.glob("ghostscript/*/iccprofiles/default_cmyk.icc"), reverse=True)
        for candidate in [*newest_first, share / "ghostscript/iccprofiles/default_cmyk.icc",
                          share / "color/icc/ghostscript/default_cmyk.icc"]:
            if candidate.is_file():
                return str(candidate)
    return "/missing/default_cmyk.icc"


PROFILES: dict[str, Profile] = {
    "generic-fogra39": Profile("ISOcoated_v2_300_eci.icc", "Offset commercial, coated paper (FOGRA39)", "FOGRA39", 300, True),
    "capital-cartons": Profile("ISOcoated_v2_300_eci.icc", "Offset, coated board (FOGRA39)", "FOGRA39", 300, True),
    "sabarmati-flexo": Profile("PSO_Uncoated_ISO12647_eci.icc", "Uncoated (FOGRA47)", "FOGRA47", 260, True),
    # Ghostscript's bundled profile, for testing the pipeline without licensed profiles.
    "gs-default-cmyk": Profile(_gs_default_cmyk(), "Ghostscript default CMYK (testing only, not a press standard)", "Custom", 300, False),
}


def icc_path(p: Profile) -> Path:
    path = Path(p.icc_file)
    return path if path.is_absolute() else Path(os.environ.get("PREPRESS_ICC_DIR", "/icc")) / path


def ghostscript() -> str | None:
    return shutil.which("gs") or shutil.which("gswin64c")


def ps_string(s: str) -> str:
    """Escape text for a PostScript (...) string literal."""
    return "(" + s.replace("\\", "\\\\").replace("(", "\\(").replace(")", "\\)") + ")"


def pdfx_def(p: Profile, icc: Path, title: str) -> str:
    """PDFX_def.ps for PDF/X-4 with a CMYK output intent, from Ghostscript's template."""
    return "\n".join([
        "%!PS",
        "[ /GTS_PDFXVersion (PDF/X-4) /Title " + ps_string(title) + " /Trapped /False /DOCINFO pdfmark",
        "[/_objdef {icc_PDFX} /type /stream /OBJ pdfmark",
        "[{icc_PDFX} << /N 4 >> /PUT pdfmark",
        "[{icc_PDFX} " + ps_string(icc.as_posix()) + " (r) file /PUT pdfmark",
        "[/_objdef {OutputIntent_PDFX} /type /dict /OBJ pdfmark",
        "[{OutputIntent_PDFX} << /Type /OutputIntent /S /GTS_PDFX",
        "  /OutputCondition " + ps_string(p.condition),
        "  /OutputConditionIdentifier " + ps_string(p.identifier),
        "  /Info " + ps_string(p.condition),
        "  /RegistryName (http://www.color.org)",
        "  /DestOutputProfile {icc_PDFX} >> /PUT pdfmark",
        "[{Catalog} << /OutputIntents [ {OutputIntent_PDFX} ] >> /PUT pdfmark",
        "",
    ])


def get_profile(name: str) -> Profile:
    p = PROFILES.get(name)
    if p is None:
        raise HTTPException(400, "unknown profile " + repr(name) + "; known: " + ", ".join(sorted(PROFILES)))
    return p


async def read_pdf(upload: UploadFile) -> bytes:
    raw = await upload.read(MAX_UPLOAD_BYTES + 1)
    if len(raw) > MAX_UPLOAD_BYTES:
        raise HTTPException(413, "file larger than " + str(MAX_UPLOAD_BYTES // (1024 * 1024)) + " MB")
    if raw[:5] != b"%PDF-":
        raise HTTPException(422, "upload is not a PDF (missing %PDF- header)")
    return raw


def inspect_pdfx(path: Path) -> list[dict]:
    """Structural PDF/X-4 checks that can be measured from the file itself."""
    checks: list[dict] = []
    try:
        pdf = pikepdf.open(path)
    except pikepdf.PdfError as e:
        return [{"rule": "PDF_PARSE", "passed": False, "detail": "cannot parse PDF: " + str(e)}]
    with pdf:
        checks.append({"rule": "PDF_PARSE", "passed": True, "detail": "PDF " + pdf.pdf_version})
        version = str(pdf.docinfo.get("/GTS_PDFXVersion", ""))
        checks.append({"rule": "PDFX_VERSION_KEY", "passed": version.startswith("PDF/X-4"),
                       "detail": "GTS_PDFXVersion = " + (version or "missing")})
        intents = pdf.Root.get("/OutputIntents")
        gts = [o for o in intents if str(o.get("/S")) == "/GTS_PDFX"] if intents is not None else []
        if gts:
            o = gts[0]
            has_icc = "/DestOutputProfile" in o
            checks.append({"rule": "OUTPUT_INTENT", "passed": has_icc,
                           "detail": str(o.get("/OutputConditionIdentifier", "?")) + (" with embedded ICC" if has_icc else " without embedded ICC")})
        else:
            checks.append({"rule": "OUTPUT_INTENT", "passed": False, "detail": "no GTS_PDFX output intent"})
        no_box = [i + 1 for i, pg in enumerate(pdf.pages) if "/TrimBox" not in pg.obj and "/ArtBox" not in pg.obj]
        checks.append({"rule": "TRIMBOX", "passed": not no_box,
                       "detail": "every page has TrimBox or ArtBox" if not no_box else "missing on pages " + str(no_box[:10])})
        encrypted = pdf.is_encrypted
        checks.append({"rule": "NOT_ENCRYPTED", "passed": not encrypted, "detail": "encrypted" if encrypted else "not encrypted"})
    return checks


@app.get("/health")
def health() -> dict:
    gs = ghostscript()
    profiles = {k: icc_path(p).exists() for k, p in PROFILES.items()}
    return {"ok": True, "ghostscript": gs or "MISSING", "ready": gs is not None, "profiles": profiles}


@app.post("/pdfx")
async def pdfx(pdf_file: UploadFile = File(...), profile: str = Query("generic-fogra39"), title: str = Query("PackForge artwork")):
    p = get_profile(profile)
    gs = ghostscript()
    if gs is None:
        raise HTTPException(503, "Ghostscript is not installed; PDF/X export refused rather than faked")
    icc = icc_path(p)
    if not icc.exists():
        raise HTTPException(503, "ICC profile for " + profile + " is missing (" + icc.name + "); see icc/README.txt")
    raw = await read_pdf(pdf_file)
    with tempfile.TemporaryDirectory() as td:
        src, dst, defs = Path(td) / "in.pdf", Path(td) / "out.pdf", Path(td) / "pdfx_def.ps"
        src.write_bytes(raw)
        defs.write_text(pdfx_def(p, icc, title[:200]), encoding="latin-1", errors="replace")
        cmd = [gs, "-q", "-dBATCH", "-dNOPAUSE", "-dSAFER", "-sDEVICE=pdfwrite", "-dPDFX=4",
               "-sColorConversionStrategy=CMYK", "-sProcessColorModel=DeviceCMYK",
               "-sOutputICCProfile=" + str(icc), "--permit-file-read=" + str(icc),
               "-sOutputFile=" + str(dst), str(defs), str(src)]
        try:
            proc = subprocess.run(cmd, capture_output=True, text=True, timeout=GS_TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise HTTPException(504, "Ghostscript took longer than " + str(GS_TIMEOUT_S) + " s")
        if proc.returncode != 0 or not dst.exists():
            raise HTTPException(500, {"stage": "ghostscript", "exitCode": proc.returncode, "stderr": (proc.stderr or proc.stdout)[-2000:]})
        checks = inspect_pdfx(dst)
        failed = [c for c in checks if c["passed"] is False]
        if failed:
            raise HTTPException(500, {"stage": "verify", "message": "Ghostscript output is not PDF/X-4", "checks": checks})
        data = dst.read_bytes()
    headers = {"Content-Disposition": "attachment; filename=packforge-pdfx4.pdf", "X-PDFX-Version": "PDF/X-4",
               "X-Output-Intent": p.identifier, "X-Press-Standard": "true" if p.press_standard else "false"}
    return Response(content=data, media_type="application/pdf", headers=headers)


@app.post("/preflight")
async def preflight(pdf_file: UploadFile = File(...), profile: str = Query("generic-fogra39")):
    p = get_profile(profile)
    raw = await read_pdf(pdf_file)
    with tempfile.TemporaryDirectory() as td:
        path = Path(td) / "in.pdf"
        path.write_bytes(raw)
        checks = inspect_pdfx(path)
    checks.append({"rule": "TOTAL_INK_COVERAGE", "passed": None,
                   "detail": "NOT_RUN: needs rasterised separations; limit for " + profile + " is " + str(p.tac_limit_pct) + "%"})
    checks.append({"rule": "FULL_ISO_15930_VALIDATION", "passed": None,
                   "detail": "NOT_RUN: no PDF/X validator is installed; only structural checks ran"})
    overall = all(c["passed"] is True for c in checks if c["passed"] is not None)
    not_run = [c["rule"] for c in checks if c["passed"] is None]
    return JSONResponse({"checks": checks, "overallPass": overall, "notRun": not_run,
                         "note": "overallPass covers the checks that ran; notRun lists the ones that did not"})
