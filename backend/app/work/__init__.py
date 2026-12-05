"""The slow parts of paid work (apps/api/src/work.ts): exports, AI artwork renders, AI direction sets.

For now they run inline, inside the request. Prompt 10 puts them on the arq
queue when REDIS_URL is set; their inputs are plain JSON so they can travel
through Redis, and each step reports progress so the job socket can forward it.

    directions.py  run_directions (POST /ai/directions)          prompt 7
    exports.py     run_export, EXPORT_KINDS (POST /designs/:id/exports)  prompt 8
    render.py      run_render (POST /ai/artwork)                  prompt 10
"""

from collections.abc import Awaitable, Callable
from typing import Any, TypedDict

from app.errors import ApiError, PlainHttpError


class Progress(TypedDict):
    """One milestone: stages are milestones, not estimates; percent only moves when a step finishes."""

    stage: str
    percent: int


ReportProgress = Callable[[Progress], Awaitable[None]]


async def no_progress(progress: Progress) -> None:
    """The progress reporter for inline runs: nobody is listening."""
    return None


async def run_inline(work: Awaitable[Any]) -> Any:
    """Run paid work inside the request, as the TS job runner does without REDIS_URL.

    `Jobs.run` (apps/api/src/jobs.ts) catches an HTTP error raised inside the
    work, keeps only its status and message, and raises them again as
    `new HttpException(message, status)`: shape B ({statusCode, message}),
    whatever shape the error had. So "org not found" from inside an export is
    404 shape B, although it is shape A elsewhere (CONTRACT.md section 6).
    Any other exception is a crash (500). Prompt 10 sends the work to the arq
    queue instead when REDIS_URL is set.
    """
    try:
        return await work
    except ApiError as exc:
        raise PlainHttpError(exc.status, str(exc)) from exc
