"""Compliance review, preflight and gated exports for a design version (production.controller.ts).

    POST /designs/:id/compliance        Editor+  201  run the rule packs, store the report
    GET  /designs/:id/compliance        Member   200  the design's reports, newest first
    POST /compliance/:reportId/approve  Editor+  200  human sign-off (refused while BLOCKERs stand)
    POST /designs/:id/preflight         Editor+  201  run preflight, store the report
    GET  /designs/:id/preflight         Member   200  the design's preflight reports, newest first
    POST /designs/:id/exports           Editor+  201  build a file, once the export gate is open

The export gate: an export of a version needs an approved compliance report
for that exact version and a passing preflight (the newest one) for it. The
declarations a compliance report drafts are only drafts; a human approves
("Law #6"). An approved report is immutable.

Order of checks in every route: authentication (401), body (400), role (403),
then the route's own checks in the order the TS code makes them. CONTRACT.md
section 5.4 lists them; each route's docstring repeats the important ones.
"""

from collections.abc import Awaitable
from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.auth import CurrentCtx, require_editor
from app.db.ids import utc_now_ms
from app.db.models import ComplianceReport, PreflightReport
from app.db.session import get_session
from app.design_store import load_design, load_doc
from app.domain.rules import ComplianceInput, approve_compliance, evaluate_compliance
from app.domain.shared import DomainError
from app.domain.shared.js import js_clone
from app.engine import EngineClient, get_engine_client
from app.errors import ApiError, HttpError, PlainHttpError, invalid, must, transition
from app.ledger import can_pay
from app.schema import ApiModel, iso_ms
from app.services.prepress import prepress_url
from app.work.exports import ExportJob, ExportKind, run_export
from app.zod import ZBool, ZNumber, ZStr, zstr

router = APIRouter()

Session = Annotated[AsyncSession, Depends(get_session)]
Engine = Annotated[EngineClient, Depends(get_engine_client)]
Positive = Annotated[ZNumber, Field(gt=0)]


# --- request bodies (the zod schemas at the top of production.controller.ts) ---


class BarcodeIn(ApiModel):
    symbology: ZStr
    value: ZStr
    height_mm: Positive
    magnification: Positive


class EvaluateIn(ApiModel):
    # "Optional" fields: missing means None; an explicit null is refused, as zod does.
    design_version_hash: ZStr = None  # type: ignore[assignment]
    jurisdiction: ZStr = "IN"
    category: zstr(min_len=1)  # type: ignore[valid-type]
    channel: zstr(min_len=1)  # type: ignore[valid-type]
    net_quantity_g: Positive = None  # type: ignore[assignment]
    fill_volume_ml: Positive = None  # type: ignore[assignment]
    has_nutrition_panel: ZBool = None  # type: ignore[assignment]
    barcode: BarcodeIn = None  # type: ignore[assignment]


class VersionRefIn(ApiModel):
    design_version_hash: ZStr = None  # type: ignore[assignment]


class ExportIn(VersionRefIn):
    kind: ExportKind
    # `async` is a Python keyword, hence the field name. Without a job queue
    # (prompt 10) the work always runs inline and this flag changes nothing,
    # exactly as in the TS API without REDIS_URL.
    run_async: ZBool = Field(default=False, alias="async")


# --- helpers ---


async def engine_invalid[T](call: Awaitable[T]) -> T:
    """`invalid(() => engineCall())` for an async engine call: the engine refusing the input is 422.

    invalid() in app/errors.py takes a plain function, so engine calls (which
    are async) are wrapped here instead. Only DomainError (the engine threw)
    becomes 422. EngineUnavailable (the bridge could not be asked) has no TS
    equivalent and stays a 500.
    """
    try:
        return await call
    except DomainError as exc:
        raise HttpError(422, str(exc)) from exc


def _compliance_input(body: EvaluateIn, doc: dict[str, Any], areas: dict[str, float]) -> ComplianceInput:
    """evaluateCompliance's input, built from the request and the stored document as the TS route does.

    Each text element of each panel becomes {id, role, text, fontSizeMm,
    panelAreaMm2}, where the area is that of the dieline panel with the same
    id: `area.get(pa.panelId) ?? 0` (0 when the dieline has no such panel).
    Optional request fields are passed only when given.
    """
    texts = [
        {
            "id": t["id"],
            "role": t["role"],
            "text": t["text"],
            "fontSizeMm": t["fontSizeMm"],
            "panelAreaMm2": areas.get(panel["panelId"], 0),
        }
        for panel in doc["panels"]
        for t in panel["texts"]
    ]
    data: dict[str, Any] = {
        "jurisdiction": body.jurisdiction,
        "category": body.category,
        "channel": body.channel,
        "texts": texts,
        "substrate": doc["materials"]["substrate"],
    }
    if body.net_quantity_g is not None:
        data["netQuantityG"] = body.net_quantity_g
    if body.fill_volume_ml is not None:
        data["fillVolumeMl"] = body.fill_volume_ml
    if body.has_nutrition_panel is not None:
        data["hasNutritionPanel"] = body.has_nutrition_panel
    if body.barcode is not None:
        data["barcode"] = body.barcode.model_dump(by_alias=True)
    return ComplianceInput.model_validate(data)


async def run_inline(work: Awaitable[dict[str, Any]]) -> dict[str, Any]:
    """Run paid work inside the request, as the TS job runner does without REDIS_URL.

    `Jobs.run` (apps/api/src/jobs.ts) catches an HTTP error raised inside the
    work, keeps only its status and message, and raises them again as shape B
    ({statusCode, message}), whatever shape the error had. So "org not found"
    from inside an export is 404 shape B here, although it is shape A
    elsewhere (CONTRACT.md section 6). Other exceptions are crashes (500).
    Prompt 10 replaces this with the arq queue when REDIS_URL is set.
    """
    try:
        return await work
    except ApiError as exc:
        raise PlainHttpError(exc.status, str(exc)) from exc


# --- routes ---


@router.post("/designs/{design_id}/compliance", status_code=201)
async def evaluate(
    design_id: str, body: EvaluateIn, ctx: CurrentCtx, session: Session, engine: Engine
) -> dict[str, Any]:
    """Run the rule packs on a version (default: the head) and store the report. No audit event.

    Errors: 400, 403, 404 design, 404 design version, then 422 with the
    engine's or the rule packs' message (e.g. "UPC-A must be 12 digits").
    """
    require_editor(ctx)
    design = await load_design(session, ctx, design_id)
    version_hash = design.head_version_hash if body.design_version_hash is None else body.design_version_hash
    doc = await load_doc(session, design_id, version_hash)
    # In TS one invalid() covers building the dieline, collecting the texts and
    # evaluating. The engine call is async, so it gets its own 422 wrapper.
    areas = await engine_invalid(engine.panel_areas_mm2(doc["templateCode"], doc["params"]))
    report = invalid(lambda: evaluate_compliance(_compliance_input(body, doc, areas)))
    row = ComplianceReport(
        design_id=design_id,
        org_id=ctx.org_id,
        design_version_hash=version_hash,
        ruleset_version=report["rulesetVersion"],
        report=js_clone(report),  # json(report) in TS: what is stored is the JSON round trip
    )
    session.add(row)
    await session.commit()
    return {"id": row.id, "designVersionHash": version_hash, "report": report}


@router.get("/designs/{design_id}/compliance")
async def compliance_reports(design_id: str, ctx: CurrentCtx, session: Session) -> list[dict[str, Any]]:
    """The design's raw ComplianceReport rows, newest first. 404 when the design is not the caller's."""
    await load_design(session, ctx, design_id)
    query = (
        select(ComplianceReport)
        .where(ComplianceReport.design_id == design_id)
        .order_by(ComplianceReport.created_at.desc())
    )
    return [row.to_row() for row in (await session.execute(query)).scalars()]


@router.post("/compliance/{report_id}/approve", status_code=200)
async def approve(report_id: str, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """Human sign-off on a compliance report. Immutable once set.

    Errors: 403; 404 "compliance report not found" (missing or another org's);
    409 "cannot approve: <n> BLOCKER finding(s) unresolved"; 409 "compliance
    report already approved (immutable)", either from the domain check or
    because another request approved it between our read and our write.
    """
    require_editor(ctx)
    query = select(ComplianceReport).where(
        ComplianceReport.id == report_id, ComplianceReport.org_id == ctx.org_id
    )
    row = must((await session.execute(query)).scalars().first(), "compliance report")
    stored: dict[str, Any] = row.report
    # The approval columns are the truth; the stored JSON gets them copied in
    # (approvedAt first, then approvedByUserId, as the TS spread does).
    current = (
        {**stored, "approvedAt": iso_ms(row.approved_at), "approvedByUserId": row.approved_by_user_id or ""}
        if row.approved_at
        else {**stored}
    )
    now = utc_now_ms()
    approved = transition(lambda: approve_compliance(current, ctx.user_id, iso_ms(now)))
    # The read above opened a transaction (SQLAlchemy does so implicitly); end
    # it so the write below runs in its own, like Prisma's $transaction.
    await session.commit()
    async with session.begin():
        # Only where approvedAt is still null: if a concurrent request approved
        # first, nothing is updated and this one answers 409.
        done = await session.execute(
            update(ComplianceReport)
            .where(ComplianceReport.id == report_id, ComplianceReport.approved_at.is_(None))
            .values(
                {
                    ComplianceReport.approved_at: now,
                    ComplianceReport.approved_by_user_id: ctx.user_id,
                    ComplianceReport.report: js_clone(approved),
                }
            )
            .execution_options(synchronize_session=False)
        )
        if done.rowcount != 1:  # type: ignore[attr-defined]
            raise HttpError(409, "compliance report already approved (immutable)")
        await audit(
            session, ctx, "compliance.approve", "ComplianceReport", report_id,
            {"versionHash": row.design_version_hash},
        )  # fmt: skip
    return {"id": report_id, "designVersionHash": row.design_version_hash, "report": approved}


@router.post("/designs/{design_id}/preflight", status_code=201)
async def preflight(
    design_id: str, body: VersionRefIn, ctx: CurrentCtx, session: Session, engine: Engine
) -> dict[str, Any]:
    """Run preflight on a version (default: the head) and store the report.

    Raster and PDF checks come back NOT_RUN (no prepress checks yet, D32).
    Errors: 400, 403, 404 design, 404 design version, 422 when the engine
    refuses the document.
    """
    require_editor(ctx)
    design = await load_design(session, ctx, design_id)
    version_hash = design.head_version_hash if body.design_version_hash is None else body.design_version_hash
    doc = await load_doc(session, design_id, version_hash)
    report: dict[str, Any] = await engine_invalid(engine.run_preflight(doc))  # type: ignore[arg-type]
    row = PreflightReport(
        design_id=design_id,
        org_id=ctx.org_id,
        design_version_hash=version_hash,
        overall_pass=report["overallPass"],
        report=js_clone(report),
    )
    session.add(row)
    await session.commit()
    return {"id": row.id, "designVersionHash": version_hash, "report": report}


@router.get("/designs/{design_id}/preflight")
async def preflight_reports(design_id: str, ctx: CurrentCtx, session: Session) -> list[dict[str, Any]]:
    """The design's raw PreflightReport rows, newest first. 404 when the design is not the caller's."""
    await load_design(session, ctx, design_id)
    query = (
        select(PreflightReport)
        .where(PreflightReport.design_id == design_id)
        .order_by(PreflightReport.created_at.desc())
    )
    return [row.to_row() for row in (await session.execute(query)).scalars()]


@router.post("/designs/{design_id}/exports", status_code=201)
async def export(
    design_id: str, body: ExportIn, ctx: CurrentCtx, session: Session, engine: Engine, request: Request
) -> dict[str, Any]:
    """Export a version (default: the head) as SVG, DXF, CF2, PROOF_PDF or PDF_X4, once the gate is open.

    Errors, in this order:
      400, 403;
      501 for PDF_X4 when PREPRESS_URL is not set (before anything else is read);
      404 design, 404 design version;
      409 "export locked: no approved compliance report for version <hash>";
      409 "export locked: preflight has not been run for version <hash>";
      409 "export locked: latest preflight has failed BLOCKER checks";
      402 not enough credits (checked again, under the ledger lock, when spending);
      then whatever the export itself raises, always in shape B (see run_inline).
    """
    require_editor(ctx)
    settings = request.app.state.settings
    if body.kind == "PDF_X4" and not prepress_url(settings):
        raise PlainHttpError(
            501,
            "PDF/X-4 export is unavailable: the prepress service is not configured (PREPRESS_URL)."
            " No metadata-only PDF/X is ever produced.",
        )
    design = await load_design(session, ctx, design_id)
    version_hash = design.head_version_hash if body.design_version_hash is None else body.design_version_hash
    await load_doc(session, design_id, version_hash)
    approved = (
        await session.execute(
            select(ComplianceReport.id)
            .where(
                ComplianceReport.design_id == design_id,
                ComplianceReport.design_version_hash == version_hash,
                ComplianceReport.approved_at.is_not(None),
            )
            .limit(1)
        )
    ).first()
    if approved is None:
        raise HttpError(409, "export locked: no approved compliance report for version " + version_hash)
    latest = (
        await session.execute(
            select(PreflightReport)
            .where(
                PreflightReport.design_id == design_id, PreflightReport.design_version_hash == version_hash
            )
            .order_by(PreflightReport.created_at.desc())
            .limit(1)
        )
    ).scalar_one_or_none()
    if latest is None:
        raise HttpError(409, "export locked: preflight has not been run for version " + version_hash)
    if not latest.overall_pass:
        raise HttpError(409, "export locked: latest preflight has failed BLOCKER checks")
    await can_pay(session, ctx.org_id, "export")
    # The export opens its own sessions (a queued job will have no request),
    # so the reads above are finished here.
    await session.commit()
    job: ExportJob = {"ctx": ctx, "designId": design_id, "designVersionHash": version_hash, "kind": body.kind}
    # Prompt 10: with REDIS_URL set this goes on the queue and answers 202
    # {jobId, state, statusUrl} when body.run_async is true or the job is slow.
    return await run_inline(run_export(request.app.state.sessionmaker, engine, settings, job))
