"""Catalog routes (apps/api/src/catalog.controller.ts): the stateless endpoints.

Health, the template catalogue, substrates, plans, dieline instantiation and
preview, costing, sustainability, material swaps, and AI design directions.
CONTRACT.md section 5.1 lists each route; the numbers below are its numbers.

The dieline engine and the AI code are reached through the EngineClient
(app/engine). Its calls are async, so where the TS code wraps an engine call
in `invalid()` this file uses `invalid_async` (routers/support.py).
"""

from typing import Annotated, Any

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app import ledger
from app.auth import CurrentCtx, require_editor
from app.db.engine import get_engine
from app.domain.collab import COST_PER_ACTION, PLANS
from app.domain.cost import (
    CostInput,
    SwapBaseline,
    estimate_cost,
    lookup_substrate,
    material_swap,
    substrates_json,
    sustainability_score,
)
from app.domain.shared import DomainError
from app.engine import EngineClient, get_engine_client
from app.errors import ApiError, PlainHttpError, invalid
from app.routers.support import FiniteRecord, invalid_async
from app.schema import ApiModel
from app.work.directions import DirectionsJob, run_directions
from app.zod import ZBool, ZInt, ZNumber, ZStr, zstr

router = APIRouter()

Engine = Annotated[EngineClient, Depends(get_engine_client)]

# --- request bodies (the zod schemas at the top of catalog.controller.ts) ---

NonEmptyStr = zstr(min_len=1)


class DielineIn(ApiModel):
    """`dieline`: z.object({ templateCode: z.string().min(1), params })."""

    template_code: NonEmptyStr  # type: ignore[valid-type]
    params: FiniteRecord


class CostEstimateIn(DielineIn):
    """`cost` = dieline.extend({...})."""

    substrate: NonEmptyStr  # type: ignore[valid-type]
    gsm: Annotated[ZNumber, Field(gt=0)]
    colors: Annotated[ZInt, Field(ge=0, le=12)]
    finishes: list[ZStr] = Field(default_factory=list)
    qty_tiers: Annotated[list[Annotated[ZInt, Field(gt=0)]], Field(min_length=1)]
    # .optional(): may be missing (None here), but an explicit null is refused.
    target_unit_cost_inr: Annotated[ZNumber, Field(gt=0)] = None  # type: ignore[assignment]
    waste_pct: Annotated[ZNumber, Field(ge=0, le=100)] = None  # type: ignore[assignment]
    freight_per_kg_inr: Annotated[ZNumber, Field(ge=0)] = None  # type: ignore[assignment]
    margin_pct: Annotated[ZNumber, Field(ge=0, le=100)] = None  # type: ignore[assignment]


class SustainabilityIn(ApiModel):
    substrate: NonEmptyStr  # type: ignore[valid-type]
    colors: Annotated[ZInt, Field(ge=0, le=12)]


class MaterialSwapIn(SustainabilityIn):
    unit_price_inr: Annotated[ZNumber, Field(gt=0)]
    candidate: NonEmptyStr  # type: ignore[valid-type]


class DirectionsIn(ApiModel):
    """Fields in the zod schema's order: the engine receives them in this order."""

    product_name: zstr(min_len=1, max_len=120)  # type: ignore[valid-type]
    category: NonEmptyStr  # type: ignore[valid-type]
    brand_palette: list[ZStr] = Field(default_factory=list)
    tone_words: list[ZStr] = Field(default_factory=list)
    minimalism: Annotated[ZNumber, Field(ge=0, le=100)]
    count: Annotated[ZInt, Field(ge=6, le=10)] = 6
    base_seed: ZInt = 1
    # `async` is a Python keyword, so the field has another name and an explicit alias.
    run_async: ZBool = Field(default=False, alias="async")


# --- 1-4: public catalogue ---


@router.get("/health")
async def health(engine: Annotated[AsyncEngine, Depends(get_engine)]) -> dict[str, str]:
    """1. Public. 200 {"status": "ok", "db": "ok"} when Postgres answers.

    If the database is unreachable, the query raises and the general error
    handler answers 500 {"statusCode": 500, "message": "Internal server error"},
    which is what the TS API does.
    """
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}


@router.get("/templates")
async def templates(engine: Engine) -> Any:
    """2. Public. The ten dieline templates as [{code, family, name, required}], in registry order.

    Asks the engine every time (about a millisecond over loopback), so a
    redeployed engine is never shown stale.
    """
    return await engine.templates()


@router.get("/substrates")
async def substrates() -> Any:
    """3. Public. The substrate table, keyed by code."""
    return substrates_json()


@router.get("/plans")
async def plans() -> Any:
    """4. Public. The plans and what each paid action costs in credits."""
    return {"plans": PLANS, "creditCostPerAction": COST_PER_ACTION}


# --- 5-6: dielines ---


@router.post("/dielines/instantiate", status_code=200)
async def instantiate(ctx: CurrentCtx, body: DielineIn, engine: Engine) -> Any:
    """5. Build the dieline: {graph, issues, graphHash}. Unknown template or bad params → 422."""
    inst = await invalid_async(engine.instantiate(body.template_code, body.params))
    return {"graph": inst.graph, "issues": inst.issues, "graphHash": inst.graph_hash}


@router.post("/dielines/preview-svg", status_code=200)
async def preview_svg(ctx: CurrentCtx, body: DielineIn, engine: Engine) -> Any:
    """6. Structure-only SVG preview: {svg, issues}.

    Factory files (DXF/CF2/PDF) go through the gated design export instead.
    As in TS, only the instantiate step is "bad input" (422); the SVG is drawn
    outside invalid(), so a failure there would be a 500. The engine builds
    the dieline twice for this (once per call), which costs microseconds.
    """
    inst = await invalid_async(engine.instantiate(body.template_code, body.params))
    return {"svg": await engine.to_svg(body.template_code, body.params), "issues": inst.issues}


# --- 7-9: costing and sustainability ---


@router.post("/cost/estimate", status_code=200)
async def estimate(ctx: CurrentCtx, body: CostEstimateIn, engine: Engine) -> Any:
    """7. One price per quantity tier: {"currency": "INR", "tiers": [...]}.

    Unknown substrate, unknown template or bad params → 422. The printed area
    comes from the engine.
    """
    cost_input = CostInput(**body.model_dump())
    return {"currency": "INR", "tiers": await invalid_async(estimate_cost(cost_input, engine))}


@router.post("/cost/sustainability", status_code=200)
async def sustainability(ctx: CurrentCtx, body: SustainabilityIn) -> Any:
    """8. The sustainability score of a substrate at a number of colours. Unknown substrate → 422."""
    return invalid(lambda: sustainability_score(body.substrate, body.colors))


@router.post("/cost/material-swap", status_code=200)
async def swap(ctx: CurrentCtx, body: MaterialSwapIn) -> Any:
    """9. What switching to `candidate` would do to price and score.

    The route checks both codes itself, with the short message "unknown
    substrate" (no code), before material_swap could say which one.
    """

    def run() -> Any:
        if lookup_substrate(body.substrate) is None or lookup_substrate(body.candidate) is None:
            raise DomainError("unknown substrate")
        baseline = SwapBaseline(
            substrate=body.substrate, unit_price_inr=body.unit_price_inr, colors=body.colors
        )
        return material_swap(baseline, body.candidate)

    return invalid(run)


# --- 10: AI directions (paid) ---


@router.post("/ai/directions", status_code=200)
async def directions(ctx: CurrentCtx, body: DirectionsIn, request: Request, engine: Engine) -> Any:
    """10. Editor+. A set of 6-10 design directions; costs `generation` credits (10).

    Checks, in the TS order: body (400), role (403), AI provider settings
    (500 when misconfigured; the TS code throws a plain Error), then whether
    the org can pay (402, shape B).

    Without a job queue (REDIS_URL unset) the work runs inside the request and
    the answer is its result with status 200; `async: true` is ignored, as in
    TS (`Jobs.run` without a queue). Prompt 10 adds the queue and the 202 answer.
    """
    require_editor(ctx)
    await engine.ai_provider_name()  # a misconfigured provider fails before anything is queued
    sessions = request.app.state.sessionmaker
    # A short session of its own: it must not hold a database connection while
    # the AI provider works (a remote one can take minutes).
    async with sessions() as session:
        await ledger.can_pay(session, ctx.org_id, "generation")
    job: DirectionsJob = {"ctx": ctx, "request": body.model_dump(by_alias=True, exclude={"run_async"})}  # type: ignore[typeddict-item]
    return await _run_inline(run_directions(sessions, engine, job))


async def _run_inline(work: Any) -> Any:
    """`Jobs.run` when no queue is configured: run the work now and return its result.

    `Jobs.process` catches an HTTP error raised inside the work and `unwrap`
    raises it again as `new HttpException(message, status)`, which is shape B
    ({statusCode, message}) whatever shape it had. So errors from inside the
    work always come back in shape B (CONTRACT.md section 6). Any other
    exception is a crash: 500.
    """
    try:
        return await work
    except ApiError as exc:
        raise PlainHttpError(exc.status, str(exc)) from exc
