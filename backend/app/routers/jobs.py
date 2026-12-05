"""Artwork renders, job status and export downloads (apps/api/src/jobs.controller.ts).

Routes 38-40 in CONTRACT.md. Renders (like exports and direction sets) go
through app/jobs, which uses the arq queue when REDIS_URL is set.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request, Response
from pydantic import Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app import ledger
from app.auth import CurrentCtx, require_editor
from app.db.models import Export
from app.db.session import get_session
from app.errors import HttpError, PlainHttpError, must
from app.jobs import JobsDep, respond
from app.schema import ApiIn
from app.work.render import RenderJob
from app.zod import ZBool, ZInt, ZNumber, ZStr, zstr

router = APIRouter()

Session = Annotated[AsyncSession, Depends(get_session)]
NonEmptyStr = zstr(min_len=1)


class DirectionIn(ApiIn):
    """One design direction, as POST /ai/directions returned it. Fields in the zod schema's order."""

    id: NonEmptyStr  # type: ignore[valid-type]
    name: NonEmptyStr  # type: ignore[valid-type]
    rationale: ZStr
    minimalism: Annotated[ZNumber, Field(ge=0, le=100)]
    seed: ZInt
    palette: Annotated[list[ZStr], Field(min_length=1)]
    motif: Literal["typographic", "geometric", "organic", "stripe", "frame"]


class ArtworkIn(ApiIn):
    """Fields in the zod schema's order: the engine receives them in this order."""

    direction: DirectionIn
    panel_id: NonEmptyStr  # type: ignore[valid-type]
    role: NonEmptyStr  # type: ignore[valid-type]
    # z.number().positive(): Infinity passes, as in zod (app/zod.py).
    width_mm: Annotated[ZNumber, Field(gt=0)]
    height_mm: Annotated[ZNumber, Field(gt=0)]
    product_name: zstr(min_len=1, max_len=120)  # type: ignore[valid-type]
    # `async` is a Python keyword, so the field has another name and an explicit alias.
    run_async: ZBool = Field(default=False, alias="async")


# --- 38: AI panel artwork (paid) ---


@router.post("/ai/artwork", status_code=201)
async def artwork(
    ctx: CurrentCtx, body: ArtworkIn, request: Request, response: Response, jobs: JobsDep
) -> Any:
    """38. Editor+. SVG artwork for one panel from the AI provider; costs `render` credits (2).

    Checks, in the TS order: body (400), role (403), whether the org can pay
    (402, shape B). Unlike /ai/directions the AI provider settings are not
    checked first: a misconfigured provider fails inside the job (500).
    201 with {provider, panelId, svg, creditsRemaining}, or 202
    {jobId, state, statusUrl} when queued (async: true, or still running
    after QUEUE_WAIT_MS). Without REDIS_URL `async` changes nothing.
    """
    require_editor(ctx)
    # A short session of its own: none is held while the AI provider works.
    async with request.app.state.sessionmaker() as session:
        await ledger.can_pay(session, ctx.org_id, "render")
    job: RenderJob = {"ctx": ctx, "request": body.model_dump(by_alias=True, exclude={"run_async"})}  # type: ignore[typeddict-item]
    return respond(response, await jobs.run("render", job, not body.run_async))


# --- 39: job status ---


@router.get("/jobs/{job_id}")
async def job_status(job_id: str, ctx: CurrentCtx, jobs: JobsDep) -> dict[str, Any]:
    """39. Any role. A job's state, for the org that queued it; others get 404 "job not found".

    Without REDIS_URL: 404 "job queue is not configured (REDIS_URL); work runs inline".
    """
    return await jobs.status(job_id, ctx.org_id)


# --- 40: export download link ---


@router.get("/exports/{export_id}/download")
async def download(export_id: str, ctx: CurrentCtx, session: Session, request: Request) -> dict[str, Any]:
    """40. Any role. A fresh short-lived link to a stored export: {id, url, expiresInSeconds}.

    404 (shape A) when the export is not this org's, or was made while S3 was
    not configured; 503 (shape B) when S3 is not configured now.
    """
    query = select(Export).where(Export.id == export_id, Export.org_id == ctx.org_id).limit(1)
    row = must((await session.execute(query)).scalar_one_or_none(), "export")
    if not row.storage_key:
        raise HttpError(404, "export " + export_id + " was not stored (S3 was not configured when it ran)")
    storage = request.app.state.storage
    if not storage.enabled:
        raise PlainHttpError(503, "S3 storage is not configured (S3_BUCKET)")
    # The file name is the key's last part: exports/<org>/<id>.<ext> → <id>.<ext>.
    link = await storage.url(row.storage_key, row.storage_key.split("/")[-1])
    return {"id": export_id, **link}
