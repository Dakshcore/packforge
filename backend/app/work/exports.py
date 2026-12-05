"""Building an export file and charging for it (runExport in apps/api/src/work.ts).

POST /designs/:id/exports checks the gates (approved compliance, passing
preflight, enough credits) and then calls `run_export`. Today it runs inline,
inside the request; prompt 10 can hand the same call to an arq worker, which
is why it takes a session factory (a worker has no request session) and a
plain-data job description.

What goes into the file: only the dieline geometry, built from the stored
document's `templateCode` and `params`. Artwork and text are not exported
today (PORTING_NOTES.md, prompt 0, note 5).

The steps and their progress reports (CONTRACT.md route 37):
    loading 5     read the version and the org's plan (watermark or not)
    rendering 20  (converting 20 for PDF_X4) build the file through the engine
    storing 70    upload to S3, only when storage is configured
    saving 90     one transaction: Export row, credit spend, audit event

Errors: every HTTP error raised here (404 org/plan, 402 credits, 501/502/503
from prepress, 502 storage) is turned into shape B by the caller, as the TS
job runner does. Anything else (an engine failure) is a 500.
"""

import base64
import uuid
from typing import Any, Literal, Protocol, TypedDict

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import ledger
from app.audit import audit
from app.auth import RequestCtx
from app.config import Settings
from app.db.models import Export, Org
from app.design_store import load_doc
from app.domain.collab import PLANS
from app.domain.collab._js import js_get
from app.domain.shared import canonical_hash
from app.domain.shared.js import UNDEFINED, js_truthy
from app.engine import EngineClient
from app.errors import PlainHttpError, must
from app.services.prepress import convert_to_pdf_x4
from app.work import ReportProgress, no_progress

EXPORT_KINDS = ("SVG", "DXF", "CF2", "PROOF_PDF", "PDF_X4")
ExportKind = Literal["SVG", "DXF", "CF2", "PROOF_PDF", "PDF_X4"]

# What the TS code inserts into a FREE-plan SVG export, just before </svg>.
WATERMARK = '<text x="4" y="8" font-size="6" fill="#999999">PackForge Free plan</text>'


class ExportJob(TypedDict):
    """The job's input (ExportJob in work.ts). The route has already checked the gates."""

    ctx: RequestCtx
    designId: str
    designVersionHash: str
    kind: ExportKind


# --- where the file is stored (S3 comes in prompt 10) ---


class DownloadLink(TypedDict):
    url: str
    expiresInSeconds: int


class ExportStorage(Protocol):
    """What run_export needs from storage.ts. Prompt 10's S3 client implements this."""

    @property
    def enabled(self) -> bool: ...

    async def put(self, key: str, body: bytes, content_type: str) -> None: ...

    async def url(self, key: str, filename: str) -> DownloadLink: ...


class _NoStorage:
    """S3 not configured (no S3_BUCKET): the file only travels inline in the response."""

    @property
    def enabled(self) -> bool:
        return False

    async def put(self, key: str, body: bytes, content_type: str) -> None:
        raise RuntimeError("S3 storage is not configured (S3_BUCKET)")

    async def url(self, key: str, filename: str) -> DownloadLink:
        raise RuntimeError("S3 storage is not configured (S3_BUCKET)")


NO_STORAGE: ExportStorage = _NoStorage()


async def run_export(
    sessions: async_sessionmaker[AsyncSession],
    engine: EngineClient,
    settings: Settings,
    job: ExportJob,
    progress: ReportProgress = no_progress,
    storage: ExportStorage = NO_STORAGE,
) -> dict[str, Any]:
    """Build the file, store it if storage is on, then record and charge it. Returns the route's response.

    Response keys, in the TS order: id, kind, designVersionHash, filename,
    mimeType, encoding, content, pdfx (PDF_X4 only), watermarkRequired,
    watermarked, creditsRemaining, and storageKey / downloadUrl /
    downloadExpiresInSeconds when the file was stored.
    """
    ctx, design_id, version_hash, kind = job["ctx"], job["designId"], job["designVersionHash"], job["kind"]
    await progress({"stage": "loading", "percent": 5})
    async with sessions() as session:
        doc = await load_doc(session, design_id, version_hash)
        org = must(await session.get(Org, ctx.org_id), "org")
    # PLANS[org.planCode] is a JavaScript object lookup: an unknown code is
    # undefined (404 "plan not found"), and an inherited name such as
    # "constructor" finds a stand-in with no watermarkExports, which leaves
    # watermarkRequired undefined (left out of the response). Only a hand-edited
    # planCode can do that.
    plan = must(js_get(PLANS, org.plan_code), "plan")
    watermark_required: Any = plan.get("watermarkExports", UNDEFINED)
    # TS builds the dieline graph here, once, and passes it to the exporter.
    # Each EngineClient exporter builds it itself from the code and params, so
    # there is no separate instantiate() call. A stored document whose template
    # fails to build is a 500 either way; only the progress stage it fails at
    # differs (PORTING_NOTES.md, prompt 8).
    template_code, params = doc["templateCode"], doc["params"]
    base = "packforge-" + design_id + "-" + version_hash
    await progress({"stage": "converting" if kind == "PDF_X4" else "rendering", "percent": 20})

    watermarked = False
    pdfx: dict[str, Any] | None = None
    if kind == "SVG":
        svg = await engine.to_svg(template_code, params)
        if js_truthy(watermark_required) and "</svg>" in svg:
            svg = svg.replace("</svg>", WATERMARK + "</svg>", 1)  # JS replace(): the first one only
            watermarked = True
        out = {"filename": base + ".svg", "mimeType": "image/svg+xml", "encoding": "utf8", "content": svg}
    elif kind == "DXF":
        dxf = await engine.to_dxf(template_code, params)
        out = {"filename": base + ".dxf", "mimeType": "application/dxf", "encoding": "utf8", "content": dxf}
    elif kind == "CF2":
        cf2 = await engine.to_cf2(template_code, params, base)
        out = {
            "filename": base + ".cf2",
            "mimeType": "application/octet-stream",
            "encoding": "utf8",
            "content": cf2,
        }
    elif kind == "PDF_X4":
        converted = await convert_to_pdf_x4(
            settings, await engine.to_proof_pdf(template_code, params, base), base
        )
        pdfx = {"outputIntent": converted.output_intent, "pressStandard": converted.press_standard}
        out = {
            "filename": base + "-pdfx4.pdf",
            "mimeType": "application/pdf",
            "encoding": "base64",
            "content": base64.b64encode(converted.pdf).decode("ascii"),
        }
    else:  # PROOF_PDF
        proof = await engine.to_proof_pdf(template_code, params, base)
        out = {
            "filename": base + "-proof.pdf",
            "mimeType": "application/pdf",
            "encoding": "base64",
            "content": base64.b64encode(proof).decode("ascii"),
        }

    # Upload before the ledger transaction so a failed upload never leaves a
    # paid export without its file. A refused payment can leave an unreferenced
    # object (PORTING_NOTES.md, prompt 0, note 14).
    storage_key: str | None = None
    if storage.enabled:
        await progress({"stage": "storing", "percent": 70})
        storage_key = "exports/" + ctx.org_id + "/" + str(uuid.uuid4()) + "/" + out["filename"]
        body = base64.b64decode(out["content"]) if out["encoding"] == "base64" else out["content"].encode()
        try:
            await storage.put(storage_key, body, out["mimeType"])
        except Exception as exc:  # TS catches everything here, its own HTTP errors included
            raise PlainHttpError(502, "export storage failed: " + str(exc)) from exc

    await progress({"stage": "saving", "percent": 90})
    async with sessions() as session, session.begin():
        row = Export(
            design_id=design_id,
            org_id=ctx.org_id,
            design_version_hash=version_hash,
            kind=kind,
            watermarked=watermarked,
            content_hash=canonical_hash(out["content"]),
            storage_key=storage_key,
            created_by_id=ctx.user_id,
        )
        session.add(row)
        await session.flush()  # the INSERT, so the row has its id for the ledger and the audit event
        entry = await ledger.spend(session, ctx.org_id, "export", row.id)
        await audit(
            session, ctx, "design.export", "Design", design_id,
            {"kind": kind, "versionHash": version_hash, "exportId": row.id},
        )  # fmt: skip
        export_id, credits = row.id, entry["balanceAfter"]

    download = await storage.url(storage_key, out["filename"]) if storage_key else None
    result: dict[str, Any] = {"id": export_id, "kind": kind, "designVersionHash": version_hash, **out}
    if pdfx is not None:
        result["pdfx"] = pdfx
    if watermark_required is not UNDEFINED:
        result["watermarkRequired"] = watermark_required
    result["watermarked"] = watermarked
    result["creditsRemaining"] = credits
    if download:
        result["storageKey"] = storage_key
        result["downloadUrl"] = download["url"]
        result["downloadExpiresInSeconds"] = download["expiresInSeconds"]
    return result
