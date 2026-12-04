# Runs inside the prepress image (needs Ghostscript):
#   docker run --rm packforge-prepress:dev sh -c "pip install -q pytest httpx && python -m pytest -q tests"
import subprocess
import tempfile
from pathlib import Path

import pikepdf
from fastapi.testclient import TestClient

from app.main import app

client = TestClient(app)


def sample_pdf() -> bytes:
    with tempfile.TemporaryDirectory() as td:
        ps, out = Path(td) / "a.ps", Path(td) / "a.pdf"
        ps.write_text("%!PS\n/Helvetica findfont 24 scalefont setfont 1 0 0 setrgbcolor 72 700 moveto (PackForge) show\n"
                      "0 0 1 setrgbcolor 72 72 200 200 rectfill showpage\n")
        subprocess.run(["gs", "-q", "-dBATCH", "-dNOPAUSE", "-sDEVICE=pdfwrite", "-sOutputFile=" + str(out), str(ps)], check=True)
        return out.read_bytes()


def upload(data: bytes):
    return {"pdf_file": ("in.pdf", data, "application/pdf")}


def by_rule(checks):
    return {c["rule"]: c for c in checks}


def test_health_reports_ghostscript_and_profiles():
    r = client.get("/health").json()
    assert r["ready"] is True
    assert r["profiles"]["gs-default-cmyk"] is True


def test_unknown_profile_is_400():
    assert client.post("/pdfx?profile=nope", files=upload(sample_pdf())).status_code == 400
    assert client.post("/preflight?profile=nope", files=upload(sample_pdf())).status_code == 400


def test_non_pdf_is_422():
    assert client.post("/pdfx?profile=gs-default-cmyk", files=upload(b"hello")).status_code == 422


def test_missing_licensed_profile_refuses_instead_of_faking():
    r = client.post("/pdfx?profile=generic-fogra39", files=upload(sample_pdf()))
    if Path("/icc/ISOcoated_v2_300_eci.icc").exists():
        assert r.status_code == 200
    else:
        assert r.status_code == 503
        assert "ICC profile" in r.json()["detail"]


def test_pdfx4_output_has_version_key_and_output_intent():
    r = client.post("/pdfx?profile=gs-default-cmyk&title=Test%20(carton)", files=upload(sample_pdf()))
    assert r.status_code == 200, r.text
    assert r.headers["x-pdfx-version"] == "PDF/X-4"
    assert r.headers["x-press-standard"] == "false"
    with tempfile.NamedTemporaryFile(suffix=".pdf", delete=False) as f:
        f.write(r.content)
    with pikepdf.open(f.name) as pdf:
        assert str(pdf.docinfo["/GTS_PDFXVersion"]) == "PDF/X-4"
        assert str(pdf.docinfo["/Title"]) == "Test (carton)"
        oi = pdf.Root.OutputIntents[0]
        assert str(oi.S) == "/GTS_PDFX"
        assert "/DestOutputProfile" in oi
        assert int(oi.DestOutputProfile.N) == 4


def test_preflight_plain_pdf_fails_structural_checks():
    r = client.post("/preflight?profile=gs-default-cmyk", files=upload(sample_pdf())).json()
    c = by_rule(r["checks"])
    assert r["overallPass"] is False
    assert c["PDFX_VERSION_KEY"]["passed"] is False
    assert c["OUTPUT_INTENT"]["passed"] is False
    assert "TOTAL_INK_COVERAGE" in r["notRun"]


def test_preflight_converted_pdf_passes_what_ran_and_lists_not_run():
    x4 = client.post("/pdfx?profile=gs-default-cmyk", files=upload(sample_pdf())).content
    r = client.post("/preflight?profile=gs-default-cmyk", files=upload(x4)).json()
    assert r["overallPass"] is True, r
    assert sorted(r["notRun"]) == ["FULL_ISO_15930_VALIDATION", "TOTAL_INK_COVERAGE"]
