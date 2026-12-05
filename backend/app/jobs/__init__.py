"""Background jobs on Redis with arq: exports, AI artwork and AI directions.

    queue.py   Jobs: run or queue the work, GET /jobs/:id status, job events  (jobs.ts)
    socket.py  the /ws WebSocket that streams job progress                    (jobs.socket.ts)

The routes that start jobs answer with `respond`: the result itself, or 202
with the job id when the work is still queued.
"""

from typing import Annotated, Any

from fastapi import Depends, Request, Response

from app.jobs.queue import JobEvent, JobName, Jobs, RunResult


def get_jobs(request: Request) -> Jobs:
    """FastAPI dependency: the app's job queue client (made in create_app)."""
    return request.app.state.jobs


JobsDep = Annotated[Jobs, Depends(get_jobs)]


def respond(response: Response, result: RunResult) -> Any:
    """`respond` in jobs.controller.ts: the result, or 202 {jobId, state, statusUrl} when still queued.

    Setting the status on FastAPI's `response` parameter overrides the
    route's own status (200 or 201) for this one answer.
    """
    if not result["queued"]:
        return result["value"]
    response.status_code = 202
    return {"jobId": result["jobId"], "state": result["state"], "statusUrl": "/jobs/" + result["jobId"]}


__all__ = ["JobEvent", "JobName", "Jobs", "JobsDep", "RunResult", "get_jobs", "respond"]
