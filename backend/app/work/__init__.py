"""The slow parts of paid work (apps/api/src/work.ts): exports, AI artwork renders, AI direction sets.

For now they run inline, inside the request. Prompt 10 puts them on the arq
queue when REDIS_URL is set; their inputs are plain JSON so they can travel
through Redis, and each step reports progress so the job socket can forward it.

    directions.py  run_directions (POST /ai/directions)          prompt 7
    exports.py     run_export, EXPORT_KINDS (POST /designs/:id/exports)  prompt 8
    render.py      run_render (POST /ai/artwork)                  prompt 10
"""

from collections.abc import Awaitable, Callable
from typing import TypedDict


class Progress(TypedDict):
    """One milestone: stages are milestones, not estimates; percent only moves when a step finishes."""

    stage: str
    percent: int


ReportProgress = Callable[[Progress], Awaitable[None]]


async def no_progress(progress: Progress) -> None:
    """The progress reporter for inline runs: nobody is listening."""
