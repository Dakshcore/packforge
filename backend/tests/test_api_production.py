"""Compliance, preflight and exports (app/routers/production.py) over HTTP, against a real Postgres.

The first test is "export gate: compliance approval + preflight, and PDF/X-4
via the prepress service" from apps/api/test/e2e.test.mjs, step for step. The
others cover the routes and error paths that test does not reach, with
CONTRACT.md section 5.4 as the spec.

Where the TS test sets PREPRESS_URL in the middle of the run, this one builds
a second client with `api_factory(prepress_url=...)` on the same database:
settings are read once, at startup.
"""

import asyncio
import base64
import re
import threading
from collections.abc import AsyncIterator, Iterator
from contextlib import asynccontextmanager, contextmanager
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

import httpx
import pytest
from sqlalchemy import select, update

from app import ledger
from app.db.models import (
    AuditEvent,
    ComplianceReport,
    Design,
    DesignVersion,
    Export,
    LedgerEntry,
    Org,
    PreflightReport,
    Project,
)
from app.domain.shared import canonical_hash
from app.schema import iso_ms
from tests.conftest import ApiFactory
from tests.design_setup import (
    COMPLIANCE,
    MadeDesign,
    add_version,
    audit_events,
    credits,
    make_design,
    sessions_for,
)
from tests.helpers import who

# --- a stand-in for services/prepress ---


class PrepressStub:
    """An HTTP server on 127.0.0.1 playing services/prepress, as the TS test's `http.createServer` does.

    mode "ok": a converted PDF with the PDF/X-4 marker; "unmarked": the same
    without the marker; "down": 503 "ICC profile missing".
    """

    def __init__(self) -> None:
        self.mode = "ok"
        self.received: dict[str, Any] | None = None
        stub = self

        class Handler(BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802 (http.server's name)
                body = self.rfile.read(int(self.headers.get("content-length") or 0))
                stub.received = {
                    "url": self.path,
                    "body": body.decode("latin-1"),
                    "headers": dict(self.headers),
                }
                if stub.mode == "down":
                    self._answer(503, {}, b"ICC profile missing")
                    return
                headers = {
                    "content-type": "application/pdf",
                    "x-output-intent": "FOGRA39",
                    "x-press-standard": "true",
                }
                if stub.mode == "ok":
                    headers["x-pdfx-version"] = "PDF/X-4"
                self._answer(200, headers, b"%PDF-1.6 converted")

            def _answer(self, status: int, headers: dict[str, str], body: bytes) -> None:
                self.send_response(status)
                for name, value in headers.items():
                    self.send_header(name, value)
                self.send_header("content-length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

            def log_message(self, format: str, *args: Any) -> None:
                pass  # keep the test output quiet

        self.server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()

    @property
    def url(self) -> str:
        host, port = self.server.server_address[:2]
        return f"http://{host}:{port}"

    def close(self) -> None:
        self.server.shutdown()
        self.server.server_close()


@contextmanager
def prepress_stub() -> Iterator[PrepressStub]:
    stub = PrepressStub()
    try:
        yield stub
    finally:
        stub.close()


def export(
    api: httpx.AsyncClient, design: MadeDesign, headers: dict[str, str], kind: str, **extra: Any
) -> Any:
    return api.post(f"/designs/{design.design_id}/exports", headers=headers, json={"kind": kind, **extra})


def shape_a(status: int, message: str) -> dict[str, Any]:
    reasons = {
        400: "Bad Request",
        403: "Forbidden",
        404: "Not Found",
        409: "Conflict",
        422: "Unprocessable Entity",
    }
    return {"message": message, "error": reasons[status], "statusCode": status}


def shape_b(status: int, message: str) -> dict[str, Any]:
    return {"statusCode": status, "message": message}


# --- the TS e2e test, ported ---


async def test_export_gate_compliance_approval_preflight_and_pdfx4(
    api_factory: ApiFactory, engine_bridge_url: str, tables_url: str
) -> None:
    h = who("u-e", "org-e")
    async with api_factory(engine_bridge_url=engine_bridge_url) as api:
        d = await make_design(api, h, tables_url, engine_bridge_url)

        assert (await export(api, d, h, "PDF_X4")).status_code == 501
        locked = await export(api, d, h, "DXF")
        assert locked.status_code == 409
        assert "no approved compliance report" in locked.json()["message"]

        # The empty first version has BLOCKER findings, so it cannot be approved.
        empty = await api.post(
            f"/designs/{d.design_id}/compliance", headers=h, json={**COMPLIANCE, "designVersionHash": d.v1}
        )
        assert empty.status_code == 201
        assert any(f["severity"] == "BLOCKER" for f in empty.json()["report"]["findings"])
        assert (await api.post(f"/compliance/{empty.json()['id']}/approve", headers=h)).status_code == 409

        rep = await api.post(f"/designs/{d.design_id}/compliance", headers=h, json=COMPLIANCE)
        assert rep.status_code == 201
        assert rep.json()["designVersionHash"] == d.v2
        blockers = [f for f in rep.json()["report"]["findings"] if f["severity"] == "BLOCKER"]
        assert blockers == [], rep.json()["report"]["findings"]
        rid = rep.json()["id"]
        viewer = who("u-e-view", "org-e", "Viewer")
        assert (await api.post(f"/compliance/{rid}/approve", headers=viewer)).status_code == 403
        assert (await api.post(f"/compliance/{rid}/approve", headers=who("u-x", "org-x"))).status_code == 404
        ok = await api.post(f"/compliance/{rid}/approve", headers=h)
        assert ok.status_code == 200, ok.text
        assert ok.json()["report"]["approvedByUserId"] == "u-e"
        assert (await api.post(f"/compliance/{rid}/approve", headers=h)).status_code == 409

        no_pre = await export(api, d, h, "DXF")
        assert no_pre.status_code == 409
        assert "preflight has not been run" in no_pre.json()["message"]
        pre = await api.post(f"/designs/{d.design_id}/preflight", headers=h)
        assert pre.status_code == 201
        assert pre.json()["report"]["overallPass"] is True, pre.json()["report"]["checks"]
        assert any(c["state"] == "NOT_RUN" for c in pre.json()["report"]["checks"])

        dxf = await export(api, d, h, "DXF")
        assert dxf.status_code == 201, dxf.text
        assert dxf.json()["designVersionHash"] == d.v2
        assert "ENTITIES" in dxf.json()["content"]
        assert dxf.json()["creditsRemaining"] == 25
        svg = await export(api, d, h, "SVG")
        assert svg.json()["watermarked"] is True
        assert "PackForge Free plan" in svg.json()["content"]
        pdf = await export(api, d, h, "PROOF_PDF")
        assert pdf.status_code == 201
        assert base64.b64decode(pdf.json()["content"])[:5] == b"%PDF-"
        assert (await export(api, d, h, "CF2")).status_code == 201
        assert await credits(tables_url, "org-e") == 10
        assert (await export(api, d, h, "PDF_X4")).status_code == 501

    # PDF/X-4 goes through the prepress service; failures there are surfaced and cost nothing.
    with prepress_stub() as stub:
        async with api_factory(engine_bridge_url=engine_bridge_url, prepress_url=stub.url + "/") as api:
            x4 = await export(api, d, h, "PDF_X4")
            assert x4.status_code == 201, x4.text
            assert base64.b64decode(x4.json()["content"]) == b"%PDF-1.6 converted"
            assert x4.json()["pdfx"] == {"outputIntent": "FOGRA39", "pressStandard": True}
            assert x4.json()["filename"].endswith("-pdfx4.pdf")
            assert stub.received is not None
            assert re.match(r"^/pdfx\?profile=generic-fogra39&title=", stub.received["url"])
            assert "%PDF-" in stub.received["body"], "the proof PDF is uploaded"
            stub.mode = "down"
            down = await export(api, d, h, "PDF_X4")
            assert down.status_code == 503
            assert "ICC profile missing" in down.json()["message"]
            stub.mode = "unmarked"
            assert (await export(api, d, h, "PDF_X4")).status_code == 502
            assert await credits(tables_url, "org-e") == 5

    # A new version is locked again until it gets its own approval.
    async with api_factory(engine_bridge_url=engine_bridge_url) as api:
        await add_version(tables_url, d, "u-e", "org-e", d.v2, {"L": 95, "W": 40, "H": 150})
        assert (await export(api, d, h, "DXF")).status_code == 409


# --- shared set-up for the tests below ---


@pytest.fixture
async def gated(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> AsyncIterator[tuple[httpx.AsyncClient, MadeDesign]]:
    """A design whose head (v2) has an approved compliance and a passing preflight: exports are open."""
    h = who("u-o", "org-o")
    d = await make_design(engine_api, h, tables_url, engine_bridge_url)
    rep = await engine_api.post(f"/designs/{d.design_id}/compliance", headers=h, json=COMPLIANCE)
    assert (await engine_api.post(f"/compliance/{rep.json()['id']}/approve", headers=h)).status_code == 200
    assert (await engine_api.post(f"/designs/{d.design_id}/preflight", headers=h)).status_code == 201
    yield engine_api, d


@asynccontextmanager
async def db(tables_url: str) -> AsyncIterator[Any]:
    async with sessions_for(tables_url) as sessions, sessions() as session:
        yield session


OWNER = who("u-o", "org-o")


# --- POST /designs/:id/compliance ---


async def test_compliance_report_is_stored_as_returned_without_an_audit_event(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    before = len(await audit_events(tables_url, "org-o"))
    res = await engine_api.post(f"/designs/{d.design_id}/compliance", headers=OWNER, json=COMPLIANCE)
    assert res.status_code == 201
    body = res.json()
    assert list(body) == ["id", "designVersionHash", "report"]
    assert list(body["report"]) == ["jurisdiction", "category", "rulesetVersion", "findings", "drafted"]
    assert body["report"]["jurisdiction"] == "IN"  # the default
    async with db(tables_url) as session:
        row = await session.get(ComplianceReport, body["id"])
    assert row.report == body["report"]
    assert (row.org_id, row.design_version_hash, row.ruleset_version) == ("org-o", d.v2, "in-1.0.0")
    assert row.approved_at is None and row.approved_by_user_id is None
    assert len(await audit_events(tables_url, "org-o")) == before


async def test_compliance_texts_get_their_panel_area(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    """The letter-height rule depends on the area of the panel each text sits on (from the engine)."""
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    res = await engine_api.post(f"/designs/{d.design_id}/compliance", headers=OWNER, json=COMPLIANCE)
    # 2 mm text on the STE back panel (90 x 150 mm = 13,500 mm2) needs 2 mm letters: no LM_FONT finding.
    assert not [f for f in res.json()["report"]["findings"] if f["rule"].startswith("LM_FONT")]
    big = await engine_api.post(
        f"/designs/{d.design_id}/compliance",
        headers=OWNER,
        json={**COMPLIANCE, "jurisdiction": "XX", "category": "cosmetic", "channel": "online"},
    )
    assert big.status_code == 201
    assert big.json()["report"]["jurisdiction"] == "XX"  # copied, never used to pick rules


@pytest.mark.parametrize(
    "body",
    [
        {},  # category and channel are required
        {**COMPLIANCE, "category": ""},
        {**COMPLIANCE, "barcode": None},  # .optional() is not .nullable()
        {**COMPLIANCE, "netQuantityG": 0},
        {**COMPLIANCE, "hasNutritionPanel": "yes"},
        {**COMPLIANCE, "barcode": {**COMPLIANCE["barcode"], "heightMm": 0}},
        {**COMPLIANCE, "designVersionHash": 5},
        {**COMPLIANCE, "jurisdiction": None},
    ],
)
async def test_compliance_bad_bodies_are_400_even_for_viewers(
    api: httpx.AsyncClient, body: dict[str, Any]
) -> None:
    res = await api.post("/designs/nope/compliance", headers=who("u-v", "org-v", "Viewer"), json=body)
    assert res.status_code == 400
    assert res.json()["message"] == "validation failed"


async def test_compliance_checks_role_then_design_then_version(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    url = f"/designs/{d.design_id}/compliance"
    viewer = await engine_api.post(url, headers=who("u-o-view", "org-o", "Viewer"), json=COMPLIANCE)
    assert viewer.json() == shape_a(403, "Viewers have read-only access")
    other = await engine_api.post(url, headers=who("u-other", "org-other"), json=COMPLIANCE)
    assert other.json() == shape_a(404, "design not found")
    missing = await engine_api.post(url, headers=OWNER, json={**COMPLIANCE, "designVersionHash": "deadbeef"})
    assert missing.json() == shape_a(404, "design version not found")
    # An empty hash is a hash, not "use the head" (`??` only replaces undefined).
    empty = await engine_api.post(url, headers=OWNER, json={**COMPLIANCE, "designVersionHash": ""})
    assert empty.json() == shape_a(404, "design version not found")


async def test_a_bad_upc_a_value_is_422_and_nothing_is_stored(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    """PORTING_NOTES.md 4c oddity 3: the rule pack throws instead of reporting a finding."""
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    upca = {
        **COMPLIANCE,
        "barcode": {"symbology": "UPCA", "value": "123", "heightMm": 12, "magnification": 1},
    }
    res = await engine_api.post(f"/designs/{d.design_id}/compliance", headers=OWNER, json=upca)
    assert res.status_code == 422
    assert res.json() == shape_a(422, "UPC-A must be 12 digits")
    listed = await engine_api.get(f"/designs/{d.design_id}/compliance", headers=OWNER)
    assert listed.json() == []


async def test_compliance_without_a_running_engine_is_a_500(api: httpx.AsyncClient, tables_url: str) -> None:
    """The engine bridge being down is not the caller's fault: 500, never 422."""
    h = who("u-down", "org-down")
    assert (await api.get("/rfqs", headers=h)).status_code == 200
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        project = Project(org_id="org-down", name="p")
        session.add(project)
        await session.flush()
        design = Design(
            project_id=project.id,
            org_id="org-down",
            template_code="STE",
            head_version=1,
            head_version_hash="h1",
        )
        session.add(design)
        await session.flush()
        doc = {
            "id": design.id, "projectId": project.id, "templateCode": "STE",
            "params": {"L": 90, "W": 40, "H": 150}, "panels": [],
            "materials": {"substrate": "SBS", "gsm": 350}, "version": 1, "versionHash": "h1",
        }  # fmt: skip
        session.add(
            DesignVersion(design_id=design.id, version=1, version_hash="h1", doc=doc, created_by_id="u-down")
        )
    res = await api.post(f"/designs/{design.id}/compliance", headers=h, json=COMPLIANCE)
    assert res.status_code == 500
    assert res.json() == shape_b(500, "Internal server error")


# --- GET /designs/:id/compliance ---


async def test_compliance_reports_list_raw_rows_newest_first(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    url = f"/designs/{d.design_id}/compliance"
    first = (await engine_api.post(url, headers=OWNER, json={**COMPLIANCE, "designVersionHash": d.v1})).json()
    await asyncio.sleep(0.005)  # createdAt has millisecond precision
    second = (await engine_api.post(url, headers=OWNER, json=COMPLIANCE)).json()
    listed = await engine_api.get(url, headers=who("u-o-view2", "org-o", "Viewer"))  # Members may read
    assert listed.status_code == 200
    rows = listed.json()
    assert [r["id"] for r in rows] == [second["id"], first["id"]]
    assert list(rows[0]) == [
        "id", "designId", "orgId", "designVersionHash", "rulesetVersion", "report",
        "approvedByUserId", "approvedAt", "createdAt",
    ]  # fmt: skip
    assert rows[0]["approvedAt"] is None
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", rows[0]["createdAt"])
    other = await engine_api.get(url, headers=who("u-other", "org-other"))
    assert other.json() == shape_a(404, "design not found")


# --- POST /compliance/:id/approve ---


async def test_approval_records_who_and_when_and_audits(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    rep = (await engine_api.post(f"/designs/{d.design_id}/compliance", headers=OWNER, json=COMPLIANCE)).json()
    editor = who("u-o-ed", "org-o", "Editor")
    ok = await engine_api.post(f"/compliance/{rep['id']}/approve", headers=editor)
    assert ok.status_code == 200
    body = ok.json()
    assert list(body) == ["id", "designVersionHash", "report"]
    assert body["designVersionHash"] == d.v2
    # The stored report comes back in jsonb's key order, with the approval appended.
    assert list(body["report"])[-2:] == ["approvedByUserId", "approvedAt"]
    assert body["report"]["approvedByUserId"] == "u-o-ed"
    async with db(tables_url) as session:
        row = await session.get(ComplianceReport, rep["id"])
        events = (
            await session.execute(select(AuditEvent).where(AuditEvent.action == "compliance.approve"))
        ).scalars().all()  # fmt: skip
    assert row.approved_by_user_id == "u-o-ed"
    assert body["report"]["approvedAt"] == row.report["approvedAt"]
    assert iso_ms(row.approved_at) == body["report"]["approvedAt"]
    assert [(e.org_id, e.actor_id, e.entity_type, e.entity_id, e.data) for e in events] == [
        ("org-o", "u-o-ed", "ComplianceReport", rep["id"], {"versionHash": d.v2})
    ]
    again = await engine_api.post(f"/compliance/{rep['id']}/approve", headers=OWNER)
    assert again.json() == shape_a(409, "compliance report already approved (immutable)")


async def test_approval_errors(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    empty = await engine_api.post(
        f"/designs/{d.design_id}/compliance", headers=OWNER, json={**COMPLIANCE, "designVersionHash": d.v1}
    )
    blockers = sum(f["severity"] == "BLOCKER" for f in empty.json()["report"]["findings"])
    refused = await engine_api.post(f"/compliance/{empty.json()['id']}/approve", headers=OWNER)
    assert refused.json() == shape_a(409, f"cannot approve: {blockers} BLOCKER finding(s) unresolved")
    missing = await engine_api.post("/compliance/nope/approve", headers=OWNER)
    assert missing.json() == shape_a(404, "compliance report not found")
    viewer = await engine_api.post("/compliance/nope/approve", headers=who("u-o-v", "org-o", "Viewer"))
    assert viewer.json() == shape_a(403, "Viewers have read-only access")  # role before lookup


async def test_two_concurrent_approvals_approve_once(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    """Both requests may pass the domain check; the guarded update lets only one write."""
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    rep = (await engine_api.post(f"/designs/{d.design_id}/compliance", headers=OWNER, json=COMPLIANCE)).json()
    results = await asyncio.gather(
        *(engine_api.post(f"/compliance/{rep['id']}/approve", headers=OWNER) for _ in range(5))
    )
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409]
    events = [e for e in await audit_events(tables_url, "org-o") if e.action == "compliance.approve"]
    assert len(events) == 1


# --- preflight ---


async def test_preflight_is_stored_and_listed_newest_first(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    url = f"/designs/{d.design_id}/preflight"
    first = await engine_api.post(url, headers=OWNER, json={"designVersionHash": d.v1})
    assert first.status_code == 201
    assert list(first.json()) == ["id", "designVersionHash", "report"]
    assert first.json()["designVersionHash"] == d.v1
    assert list(first.json()["report"]) == ["checks", "overallPass", "generatedAt"]
    await asyncio.sleep(0.005)
    second = await engine_api.post(url, headers=OWNER)  # no body at all: the head
    assert second.json()["designVersionHash"] == d.v2
    rows = (await engine_api.get(url, headers=OWNER)).json()
    assert [r["id"] for r in rows] == [second.json()["id"], first.json()["id"]]
    assert list(rows[0]) == [
        "id",
        "designId",
        "orgId",
        "designVersionHash",
        "overallPass",
        "report",
        "createdAt",
    ]
    assert rows[0]["report"]["overallPass"] == rows[0]["overallPass"]
    events = await audit_events(tables_url, "org-o")
    assert not [e for e in events if "preflight" in e.action]


async def test_preflight_errors(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    url = f"/designs/{d.design_id}/preflight"
    bad = await engine_api.post(url, headers=who("u-o-v", "org-o", "Viewer"), json={"designVersionHash": 7})
    assert bad.status_code == 400
    viewer = await engine_api.post(url, headers=who("u-o-v", "org-o", "Viewer"))
    assert viewer.json() == shape_a(403, "Viewers have read-only access")
    other = await engine_api.post(url, headers=who("u-z", "org-z"))
    assert other.json() == shape_a(404, "design not found")
    assert (await engine_api.get(url, headers=who("u-z", "org-z"))).json() == shape_a(404, "design not found")
    missing = await engine_api.post(url, headers=OWNER, json={"designVersionHash": "nope"})
    assert missing.json() == shape_a(404, "design version not found")


# --- POST /designs/:id/exports ---


async def test_export_result_record_ledger_and_audit(
    gated: tuple[httpx.AsyncClient, MadeDesign], tables_url: str
) -> None:
    api, d = gated
    res = await export(api, d, OWNER, "SVG")
    assert res.status_code == 201
    body = res.json()
    assert list(body) == [
        "id", "kind", "designVersionHash", "filename", "mimeType", "encoding", "content",
        "watermarkRequired", "watermarked", "creditsRemaining",
    ]  # fmt: skip
    assert body["filename"] == f"packforge-{d.design_id}-{d.v2}.svg"
    assert (body["mimeType"], body["encoding"]) == ("image/svg+xml", "utf8")
    assert body["watermarkRequired"] is True and body["watermarked"] is True
    assert body["content"].count("PackForge Free plan") == 1
    assert body["content"].endswith(
        '<text x="4" y="8" font-size="6" fill="#999999">PackForge Free plan</text></svg>'
    )
    async with db(tables_url) as session:
        row = await session.get(Export, body["id"])
        spend = (
            await session.execute(select(LedgerEntry).where(LedgerEntry.ref_id == body["id"]))
        ).scalar_one()  # fmt: skip
        event = (
            await session.execute(select(AuditEvent).where(AuditEvent.action == "design.export"))
        ).scalar_one()  # fmt: skip
    assert (row.design_id, row.org_id, row.design_version_hash, row.kind) == (
        d.design_id,
        "org-o",
        d.v2,
        "SVG",
    )
    assert row.watermarked is True and row.storage_key is None and row.created_by_id == "u-o"
    assert row.content_hash == canonical_hash(body["content"])
    assert (spend.reason, spend.debit, spend.balance_after) == ("export", 5, body["creditsRemaining"])
    assert (event.entity_type, event.entity_id, event.data) == (
        "Design",
        d.design_id,
        {"kind": "SVG", "versionHash": d.v2, "exportId": body["id"]},
    )


async def test_export_kinds_and_their_files(gated: tuple[httpx.AsyncClient, MadeDesign]) -> None:
    api, d = gated
    base = f"packforge-{d.design_id}-{d.v2}"
    dxf = (await export(api, d, OWNER, "DXF")).json()
    assert (dxf["filename"], dxf["mimeType"], dxf["encoding"]) == (base + ".dxf", "application/dxf", "utf8")
    # Only SVG is ever watermarked (PORTING_NOTES.md, prompt 0, note 5).
    assert (dxf["watermarkRequired"], dxf["watermarked"]) == (True, False)
    cf2 = (await export(api, d, OWNER, "CF2")).json()
    assert (cf2["filename"], cf2["mimeType"]) == (base + ".cf2", "application/octet-stream")
    assert base in cf2["content"]  # the CF2 order name
    proof = (await export(api, d, OWNER, "PROOF_PDF")).json()
    assert (proof["filename"], proof["mimeType"], proof["encoding"]) == (
        base + "-proof.pdf",
        "application/pdf",
        "base64",
    )
    assert "pdfx" not in proof
    assert proof["creditsRemaining"] == 30 - 3 * 5


async def test_paid_plans_are_not_watermarked(
    gated: tuple[httpx.AsyncClient, MadeDesign], tables_url: str
) -> None:
    api, d = gated
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        await session.execute(update(Org).where(Org.id == "org-o").values({Org.plan_code: "PRO"}))
    body = (await export(api, d, OWNER, "SVG")).json()
    assert (body["watermarkRequired"], body["watermarked"]) == (False, False)
    assert "PackForge Free plan" not in body["content"]


async def test_errors_inside_the_export_are_shape_b(
    gated: tuple[httpx.AsyncClient, MadeDesign], tables_url: str
) -> None:
    """An HTTP error raised inside the job keeps its status but loses its shape (CONTRACT.md section 6)."""
    api, d = gated
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        await session.execute(update(Org).where(Org.id == "org-o").values({Org.plan_code: "GOLD"}))
    res = await export(api, d, OWNER, "DXF")
    assert res.status_code == 404
    assert res.json() == shape_b(404, "plan not found")  # "plan not found" is shape A everywhere else
    assert await credits(tables_url, "org-o") == 30


async def test_export_gate_order(
    engine_api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    viewer = who("u-o-v", "org-o", "Viewer")
    # 400 before 403, 403 before the 501, the 501 before the design is even looked up.
    assert (
        await engine_api.post("/designs/nope/exports", headers=viewer, json={"kind": "PNG"})
    ).status_code == 400
    assert (await engine_api.post("/designs/nope/exports", headers=viewer, json={})).status_code == 400
    assert (await export_raw(engine_api, "nope", viewer, "PDF_X4")).json() == shape_a(
        403, "Viewers have read-only access"
    )
    assert (await export_raw(engine_api, "nope", OWNER, "PDF_X4")).json() == shape_b(
        501,
        "PDF/X-4 export is unavailable: the prepress service is not configured (PREPRESS_URL)."
        " No metadata-only PDF/X is ever produced.",
    )
    assert (await export_raw(engine_api, "nope", OWNER, "SVG")).json() == shape_a(404, "design not found")
    d = await make_design(engine_api, OWNER, tables_url, engine_bridge_url)
    other = await export(engine_api, d, who("u-z", "org-z"), "SVG")
    assert other.json() == shape_a(404, "design not found")
    missing = await export(engine_api, d, OWNER, "SVG", designVersionHash="nope")
    assert missing.json() == shape_a(404, "design version not found")
    locked = await export(engine_api, d, OWNER, "SVG")
    assert locked.json() == shape_a(409, "export locked: no approved compliance report for version " + d.v2)


async def export_raw(
    api: httpx.AsyncClient, design_id: str, headers: dict[str, str], kind: str
) -> httpx.Response:
    return await api.post(f"/designs/{design_id}/exports", headers=headers, json={"kind": kind})


async def test_only_the_latest_preflight_counts(
    gated: tuple[httpx.AsyncClient, MadeDesign], tables_url: str
) -> None:
    api, d = gated
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        await asyncio.sleep(0.005)
        session.add(
            PreflightReport(
                design_id=d.design_id, org_id="org-o", design_version_hash=d.v2, overall_pass=False,
                report={"checks": [], "overallPass": False, "generatedAt": "x"},
            )
        )  # fmt: skip
    res = await export(api, d, OWNER, "SVG")
    assert res.json() == shape_a(409, "export locked: latest preflight has failed BLOCKER checks")


async def test_export_needs_credits(gated: tuple[httpx.AsyncClient, MadeDesign], tables_url: str) -> None:
    api, d = gated
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        for i in range(6):  # 30 credits: six exports' worth
            await ledger.spend(session, "org-o", "export", f"elsewhere-{i}")
    res = await export(api, d, OWNER, "SVG")
    assert res.json() == shape_b(402, "insufficient credits: have 0, need 5 for export")


async def test_async_exports_run_inline_without_a_queue(gated: tuple[httpx.AsyncClient, MadeDesign]) -> None:
    api, d = gated
    res = await export(api, d, OWNER, "DXF", **{"async": True})
    assert res.status_code == 201
    assert "ENTITIES" in res.json()["content"]
    assert (await export(api, d, OWNER, "DXF", **{"async": "yes"})).status_code == 400


async def test_an_older_approved_version_can_still_be_exported(
    gated: tuple[httpx.AsyncClient, MadeDesign], tables_url: str
) -> None:
    api, d = gated
    v3 = await add_version(tables_url, d, "u-o", "org-o", d.v2, {"L": 95, "W": 40, "H": 150})
    assert (await export(api, d, OWNER, "DXF")).json()["message"].endswith(v3)  # the head is locked
    old = await export(api, d, OWNER, "DXF", designVersionHash=d.v2)
    assert old.status_code == 201
    assert old.json()["designVersionHash"] == d.v2


async def test_prepress_failures_cost_nothing_and_store_nothing(
    gated: tuple[httpx.AsyncClient, MadeDesign],
    api_factory: ApiFactory,
    engine_bridge_url: str,
    tables_url: str,
) -> None:
    _, d = gated
    with prepress_stub() as stub:
        async with api_factory(engine_bridge_url=engine_bridge_url, prepress_url=stub.url) as api:
            stub.mode = "unmarked"
            res = await export(api, d, OWNER, "PDF_X4")
            assert res.json() == shape_b(
                502, "prepress service returned a PDF without the PDF/X-4 version marker"
            )
            stub.mode = "down"
            res = await export(api, d, OWNER, "PDF_X4")
            assert res.json() == shape_b(503, "prepress conversion failed (HTTP 503): ICC profile missing")
            assert stub.received is not None
            assert f"title=packforge-{d.design_id}-{d.v2}" in stub.received["url"]
            assert 'name="pdf_file"; filename="proof.pdf"' in stub.received["body"]
            assert "Content-Type: application/pdf" in stub.received["body"]
    async with db(tables_url) as session:
        assert (await session.execute(select(Export))).scalars().all() == []
    assert await credits(tables_url, "org-o") == 30
