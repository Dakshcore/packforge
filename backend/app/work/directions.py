"""AI design directions: the paid work behind POST /ai/directions (runDirections in apps/api/src/work.ts).

The route checks the caller first (Editor+, AI provider configured, enough
credits); this module does the slow part and charges for it. Today the route
runs it inline. Prompt 10 puts it on the arq queue when REDIS_URL is set; for
that, everything it needs comes in as arguments (no request object), and it
opens its own database session.
"""

from typing import Any, TypedDict

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import ledger
from app.audit import audit
from app.auth import RequestCtx
from app.domain.shared.js import js_number_to_string
from app.engine import AiProviderError, DirectionRequest, EngineClient
from app.errors import PlainHttpError
from app.work import ReportProgress, no_progress


class DirectionsJob(TypedDict):
    """`DirectionsJob` in work.ts: who asked, and the request body without `async`."""

    ctx: RequestCtx
    request: DirectionRequest


async def run_directions(
    sessions: async_sessionmaker[AsyncSession],
    engine: EngineClient,
    job: DirectionsJob,
    progress: ReportProgress = no_progress,
) -> dict[str, Any]:
    """Generate a set of design directions and charge the org `generation` credits (10).

    Returns {provider, directions, creditsRemaining}. Errors:
    - the provider fails → 502 (shape B) "direction provider <name> failed: <message>";
    - the org can no longer pay (the route's pre-check takes no lock) → 402 (shape B);
      nothing is saved, the directions are thrown away;
    - a misconfigured provider → AiProviderMisconfigured, a 500 (the route has
      normally refused it already).
    """
    ctx, request = job["ctx"], job["request"]
    # `const provider = providerFromEnv(process.env)` comes first in TS, before
    # any progress is reported, so a misconfigured provider fails before "generating".
    provider = await engine.ai_provider_name()
    await progress({"stage": "generating", "percent": 10})
    try:
        generated = await engine.generate_direction_set(request)
    except AiProviderError as exc:
        raise PlainHttpError(502, "direction provider " + provider + " failed: " + exc.message) from exc
    directions = generated.directions
    await progress({"stage": "saving", "percent": 90})
    # Charge and record in one transaction: both are saved, or neither is.
    async with sessions() as session, session.begin():
        # The seed is printed as JavaScript prints numbers ("directions:1", "directions:1e+21").
        ref_id = "directions:" + js_number_to_string(request["baseSeed"])
        entry = await ledger.spend(session, ctx.org_id, "generation", ref_id)
        await audit(
            session, ctx, "ai.directions", "Org", ctx.org_id, {"provider": provider, "count": len(directions)}
        )
    return {"provider": provider, "directions": directions, "creditsRemaining": entry["balanceAfter"]}
