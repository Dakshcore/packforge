"""AI panel artwork: the paid work behind POST /ai/artwork (runRender in apps/api/src/work.ts).

The route checks the caller (Editor+) and the credit balance, then hands this
to the job layer (app/jobs): inline without REDIS_URL, on the queue with it.
Unlike POST /ai/directions, the route does not check the AI provider settings
first, so a misconfigured provider fails here, inside the job, as a 500.
"""

from typing import Any, TypedDict

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import ledger
from app.audit import audit
from app.auth import RequestCtx
from app.domain.shared.js import js_number_to_string
from app.engine import AiProviderError, ArtworkRequest, EngineClient
from app.errors import PlainHttpError
from app.work import ReportProgress, no_progress


class RenderJob(TypedDict):
    """`RenderJob` in work.ts: who asked, and the request body without `async`."""

    ctx: RequestCtx
    request: ArtworkRequest


async def run_render(
    sessions: async_sessionmaker[AsyncSession],
    engine: EngineClient,
    job: RenderJob,
    progress: ReportProgress = no_progress,
) -> dict[str, Any]:
    """Generate the SVG artwork for one panel and charge the org `render` credits (2).

    Returns {provider, panelId, svg, creditsRemaining}; the SVG is not saved.
    Errors:
    - the provider fails → 502 (shape B) "artwork provider <name> failed: <message>";
    - the org can no longer pay (the route's pre-check takes no lock) → 402 (shape B),
      after the artwork was generated; nothing is charged;
    - a misconfigured provider → AiProviderMisconfigured, a 500.
    """
    ctx, request = job["ctx"], job["request"]
    # `providerFromEnv(process.env)` comes first in TS, before any progress.
    provider = await engine.ai_provider_name()
    await progress({"stage": "generating", "percent": 10})
    try:
        artwork = await engine.generate_panel_artwork(request)
    except AiProviderError as exc:
        raise PlainHttpError(502, "artwork provider " + provider + " failed: " + exc.message) from exc
    await progress({"stage": "saving", "percent": 90})
    # Charge and record in one transaction: both are saved, or neither is.
    async with sessions() as session, session.begin():
        # "artwork:front:7": the seed printed as JavaScript prints numbers.
        ref_id = "artwork:" + request["panelId"] + ":" + js_number_to_string(request["direction"]["seed"])
        entry = await ledger.spend(session, ctx.org_id, "render", ref_id)
        await audit(
            session, ctx, "ai.artwork", "Org", ctx.org_id,
            {"provider": provider, "panelId": request["panelId"], "directionId": request["direction"]["id"]},
        )  # fmt: skip
    return {
        "provider": provider,
        "panelId": request["panelId"],
        "svg": artwork.svg,
        "creditsRemaining": entry["balanceAfter"],
    }
