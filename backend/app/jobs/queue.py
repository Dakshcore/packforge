"""The job queue for exports, artwork renders and AI direction sets (apps/api/src/jobs.ts).

Off unless REDIS_URL is set: then `Jobs.run` simply runs the work inside the
request. With REDIS_URL the work goes on an arq queue in Redis and is done by
a worker: one inside the API process unless QUEUE_WORKER=off, and/or
standalone workers (`python -m app.worker`). The caller either waits for the
result (the same response as without a queue) or gets 202 with a job id, to
poll at GET /jobs/:id or follow on the job:<id> socket channel (app/jobs/socket.py).

How the TypeScript version (BullMQ) maps onto arq:

    BullMQ                                  here
    queue "packforge-jobs", prefix          arq queue "<QUEUE_PREFIX>:packforge-jobs:queue"
    attempts: 1                             max_tries=1, retry_jobs=False
    removeOnComplete 24 h, removeOnFail 7 d keep_result 24 h; a crashed job's result
                                            is then given 7 days (_job_ended)
    job.updateProgress(p)                   a Redis key per job + a pub/sub message
    QueueEvents (Redis stream)              a Redis pub/sub channel; every API process
                                            listens, whichever process ran the job
    job.waitUntilFinished(events, ms)       a future resolved by that listener
    job ids "1", "2", ...                   uuid4 hex (CONTRACT.md section 6 allows it)
    job.getState()                          `_state`: arq's status, in BullMQ's words

Everything that goes through Redis is JSON written by js_stringify and read by
js_json_parse, so a value survives the queue exactly as it survives BullMQ
(JSON.stringify/JSON.parse): Infinity arrives as null, 45.0 as 45. arq's
default is pickle, which would run code from Redis when reading it back.
"""

import asyncio
import contextlib
import logging
from collections import defaultdict
from collections.abc import Callable, Coroutine
from datetime import timedelta
from typing import Any, Literal, NotRequired, TypedDict, cast
from uuid import uuid4

from arq.connections import ArqRedis, RedisSettings, create_pool
from arq.constants import result_key_prefix
from arq.jobs import Job, JobDef, JobResult, JobStatus
from arq.worker import Worker, func
from redis.asyncio.client import PubSub
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.auth import RequestCtx
from app.config import Settings
from app.domain.shared.js import js_json_parse, js_stringify
from app.engine import EngineClient
from app.errors import ApiError, HttpError, PlainHttpError, report_server_error
from app.work import Progress, ReportProgress, no_progress, run_inline
from app.work.directions import DirectionsJob, run_directions
from app.work.exports import NO_STORAGE, ExportJob, ExportStorage, run_export
from app.work.render import RenderJob, run_render

logger = logging.getLogger(__name__)

QUEUE = "packforge-jobs"
JobName = Literal["export", "render", "directions"]
JOB_NAMES: tuple[JobName, ...] = ("export", "render", "directions")
JobData = ExportJob | RenderJob | DirectionsJob

KEEP_COMPLETED = timedelta(hours=24)
KEEP_FAILED = timedelta(days=7)
# arq has no lock that a running job keeps renewing (BullMQ does). Instead a
# job is marked "in progress" for its timeout plus 10 s, so the timeout must be
# longer than any real job: a job still running after it is cancelled and fails.
JOB_TIMEOUT = timedelta(hours=1)
# arq polls the queue (BullMQ blocks on Redis until a job arrives). 0.1 s keeps
# the delay before a job starts small for a waiting request.
POLL_DELAY_S = 0.1


class Outcome(TypedDict):
    """What a job returns. HTTP errors are results, not job failures: they are final and keep their status.

    {"ok": True, "value": {...}} or {"ok": False, "status": 402, "message": "..."}.
    """

    ok: bool
    value: NotRequired[dict[str, Any]]
    status: NotRequired[int]
    message: NotRequired[str]


class JobEvent(TypedDict):
    """What the socket forwards. Terminal events carry no payload: listeners read the
    org-scoped status, so a result never reaches a subscriber from another org."""

    jobId: str
    kind: Literal["progress", "completed", "failed"]
    progress: NotRequired[Progress]


class RunResult(TypedDict):
    """{"queued": False, "value": {...}} or {"queued": True, "jobId": "...", "state": "waiting"}."""

    queued: bool
    value: NotRequired[dict[str, Any]]
    jobId: NotRequired[str]
    state: NotRequired[str]


def _unwrap(outcome: Outcome) -> dict[str, Any]:
    """The value, or the job's HTTP error raised again: shape B, whatever shape it had."""
    if not outcome["ok"]:
        raise PlainHttpError(outcome["status"], outcome["message"])
    return outcome["value"]


def is_progress(value: Any) -> bool:
    """`isProgress` in jobs.ts: an object with a string `stage` and a number `percent`."""
    return (
        isinstance(value, dict)
        and isinstance(value.get("stage"), str)
        and isinstance(value.get("percent"), int | float)
        and not isinstance(value.get("percent"), bool)
    )


def failed_reason(exc: BaseException) -> str:
    """BullMQ's `failedReason` is the error's message; Python's equivalent is str(exception)."""
    return str(exc)


def _serialize(data: dict[str, Any]) -> bytes:
    """arq's record of a job (or of its result) as JSON.

    A crashed job's "result" is the exception itself; only its message is
    kept, as BullMQ keeps only `failedReason`.
    """
    if isinstance(data.get("r"), BaseException):
        data = {**data, "r": failed_reason(data["r"])}
    return js_stringify(data).encode()


def _deserialize(raw: bytes) -> Any:
    return js_json_parse(raw.decode())


def _to_queue(data: JobData) -> dict[str, Any]:
    """The job's input as JSON-ready data: the caller's context becomes a plain dict."""
    ctx = cast(RequestCtx, data["ctx"])
    return {**data, "ctx": ctx.model_dump(by_alias=True)}


def _from_queue(data: dict[str, Any]) -> Any:
    return {**data, "ctx": RequestCtx.model_validate(data["ctx"])}


# arq's job states, in BullMQ's words. A finished job is "completed" when its
# function returned (an HTTP-error outcome included) and "failed" when it crashed.
_STATES = {
    JobStatus.queued: "waiting",
    JobStatus.deferred: "delayed",
    JobStatus.in_progress: "active",
    JobStatus.not_found: "unknown",
}

EventListener = Callable[[JobEvent], None]


class _Worker(Worker):
    """arq's worker, telling the queue when a job ends without running.

    arq calls `after_job_end` only for jobs whose function ran. A job can also
    end without that: when it was claimed again after its worker died (with
    max_tries=1 it then fails with "max 1 retries exceeded"), or expired before
    a worker took it. Those go through finish_failed_job, so the socket still
    gets its "failed" event.
    """

    def __init__(self, jobs: "Jobs", **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._jobs = jobs

    async def finish_failed_job(self, job_id: str, result_data: bytes | None) -> None:
        await super().finish_failed_job(job_id, result_data)
        await self._jobs._job_ended(job_id, crashed=True)


class Jobs:
    """The queue client: runs or queues work, reports job status, and relays job events.

    Without REDIS_URL, `enabled` is False and `run` runs the work at once.
    Call `start()` before use and `close()` at the end when REDIS_URL is set
    (the app's lifespan and app/worker.py do).
    """

    def __init__(
        self,
        settings: Settings,
        sessions: async_sessionmaker[AsyncSession],
        engine: EngineClient,
        storage: ExportStorage = NO_STORAGE,
    ) -> None:
        self.settings = settings
        self.sessions = sessions
        self.engine = engine
        self.storage = storage
        self.url = (settings.redis_url or "").strip()
        # QUEUE_PREFIX keeps separate stacks (tests, staging) apart on one Redis.
        # arq's own keys ("arq:job:<id>", "arq:result:<id>") have a fixed prefix,
        # but job ids are random, so stacks still never see each other's jobs.
        base = (settings.queue_prefix or "").strip() or "bull"
        base += ":" + QUEUE
        self.queue_name = base + ":queue"
        self._channel = base + ":job-events"
        self._progress_prefix = base + ":progress:"
        self._redis: ArqRedis | None = None
        self._pubsub: PubSub | None = None
        self._listener: asyncio.Task[None] | None = None
        self._worker: _Worker | None = None
        self._worker_task: asyncio.Task[None] | None = None
        self._listeners: list[EventListener] = []
        self._waiters: defaultdict[str, list[asyncio.Future[str]]] = defaultdict(list)

    @property
    def enabled(self) -> bool:
        return self._redis is not None

    # --- lifecycle ---

    async def start(self) -> None:
        """Connect to Redis, listen for job events, and start a worker unless QUEUE_WORKER=off.

        Does nothing without REDIS_URL. Fails when Redis cannot be reached
        (arq tries 5 times, 1 s apart); BullMQ would keep retrying instead.
        """
        if not self.url or self._redis is not None:
            return
        redis_settings = RedisSettings.from_dsn(self.url)
        self._redis = await create_pool(
            redis_settings,
            job_serializer=_serialize,
            job_deserializer=_deserialize,
            default_queue_name=self.queue_name,
        )
        self._pubsub = self._redis.pubsub()
        await self._pubsub.subscribe(self._channel)
        # SUBSCRIBE is only sent above. Wait for Redis to confirm it, so an event
        # published right after start() returns is not missed.
        for _ in range(50):
            message = await self._pubsub.get_message(timeout=0.2)
            if message is not None and message["type"] == "subscribe":
                break
        else:
            raise RuntimeError("Redis did not confirm the job events subscription")
        self._listener = asyncio.create_task(self._listen(), name="job-events")
        if (self.settings.queue_worker or "").strip() != "off":
            self._worker = _Worker(
                self,
                functions=[func(self._job_function(name), name=name) for name in JOB_NAMES],
                queue_name=self.queue_name,
                redis_settings=redis_settings,
                max_jobs=self.settings.queue_concurrency,
                max_tries=1,
                retry_jobs=False,
                keep_result=KEEP_COMPLETED,
                job_timeout=JOB_TIMEOUT,
                poll_delay=POLL_DELAY_S,
                # The API's server (uvicorn) or app/worker.py handles signals.
                handle_signals=False,
                # Results may hold whole files (base64 PDFs); keep them out of the log.
                log_results=False,
                after_job_end=self._after_job_end,
                job_serializer=_serialize,
                job_deserializer=_deserialize,
            )
            self._worker_task = asyncio.create_task(self._worker.async_run(), name="job-worker")

    async def close(self) -> None:
        """Stop taking jobs, let running ones finish (BullMQ's worker.close() waits too), then disconnect."""
        if self._worker is not None:
            worker = self._worker
            worker.allow_pick_jobs = False
            while running := [task for task in worker.tasks.values() if not task.done()]:
                await asyncio.wait(running)
            await worker.close()  # cancels its polling loop and closes its own connection
            if self._worker_task is not None:
                with contextlib.suppress(asyncio.CancelledError):
                    await self._worker_task
            self._worker = self._worker_task = None
        if self._listener is not None:
            self._listener.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._listener
            self._listener = None
        if self._pubsub is not None:
            await self._pubsub.aclose()
            self._pubsub = None
        if self._redis is not None:
            await self._redis.aclose()
            self._redis = None

    # --- events ---

    def on_event(self, listener: EventListener) -> Callable[[], None]:
        """Call `listener` for every job event, from any worker. Returns the function that stops it."""
        self._listeners.append(listener)
        return lambda: self._listeners.remove(listener) if listener in self._listeners else None

    async def _listen(self) -> None:
        assert self._pubsub is not None
        while True:
            try:
                message = await self._pubsub.get_message(ignore_subscribe_messages=True, timeout=None)
            except asyncio.CancelledError:
                raise
            except Exception:
                # A dropped connection: redis-py reconnects and subscribes again
                # on the next read. Wait a moment instead of spinning.
                logger.warning("job events: lost the Redis connection, retrying", exc_info=True)
                await asyncio.sleep(1)
                continue
            if message is None or message["type"] != "message":
                continue
            try:
                event = js_json_parse(message["data"].decode())
            except ValueError:
                continue
            # Anything else on the channel (another program publishing there) is ignored.
            if (
                isinstance(event, dict)
                and isinstance(event.get("jobId"), str)
                and event.get("kind") in ("progress", "completed", "failed")
            ):
                self._emit(cast(JobEvent, event))

    def _emit(self, event: JobEvent) -> None:
        if event["kind"] != "progress":
            for waiter in self._waiters.get(event["jobId"], []):
                if not waiter.done():
                    waiter.set_result(event["kind"])
        elif not is_progress(event.get("progress")):
            return
        for listener in list(self._listeners):
            try:
                listener(event)
            except Exception:
                logger.exception("job event listener failed")

    async def _publish(self, event: JobEvent) -> None:
        assert self._redis is not None
        await self._redis.publish(self._channel, js_stringify(event))

    # --- running work ---

    def _work(
        self, name: JobName, data: Any, progress: ReportProgress = no_progress
    ) -> Coroutine[Any, Any, dict[str, Any]]:
        """`process` in jobs.ts, without the error handling: the work itself."""
        if name == "export":
            return run_export(self.sessions, self.engine, self.settings, data, progress, self.storage)
        if name == "render":
            return run_render(self.sessions, self.engine, data, progress)
        return run_directions(self.sessions, self.engine, data, progress)

    async def _process(self, name: JobName, data: Any, progress: ReportProgress = no_progress) -> Outcome:
        """Do the work in a worker.

        An HTTP error becomes the outcome; anything else is a crash and propagates.
        """
        try:
            value = await self._work(name, data, progress)
        except ApiError as exc:
            return {"ok": False, "status": exc.status, "message": str(exc)}
        return {"ok": True, "value": value}

    async def run(self, name: JobName, data: JobData, wait: bool) -> RunResult:
        """Run `name` now (no queue), or queue it.

        wait=True keeps the inline contract: the answer carries the result, or
        the job's HTTP error. If the job is still running after QUEUE_WAIT_MS
        the caller gets the job id instead, as with wait=False.
        """
        if self._redis is None:
            return {"queued": False, "value": await run_inline(self._work(name, data))}
        job_id = uuid4().hex
        if not wait:
            await self._enqueue(name, data, job_id)
            return {"queued": True, "jobId": job_id, "state": await self._state(job_id)}
        # Listen before queueing, so a job that finishes at once is not missed.
        finished: asyncio.Future[str] = asyncio.get_running_loop().create_future()
        self._waiters[job_id].append(finished)
        try:
            await self._enqueue(name, data, job_id)
            # asyncio.wait, not wait_for: wait_for would cancel the future on timeout.
            await asyncio.wait([finished], timeout=self.settings.queue_wait_ms / 1000)
        finally:
            del self._waiters[job_id]
        if finished.done():
            result = await self._job(job_id).result_info()
            if result is not None and result.success:
                return {"queued": False, "value": _unwrap(result.result)}
            # A crash (not an HTTP error): 500 shape B with the error's message.
            raise PlainHttpError(500, name + " job failed: " + ("" if result is None else str(result.result)))
        return {"queued": True, "jobId": job_id, "state": await self._state(job_id)}

    async def _enqueue(self, name: JobName, data: JobData, job_id: str) -> None:
        assert self._redis is not None
        await self._redis.enqueue_job(name, _to_queue(data), _job_id=job_id, _queue_name=self.queue_name)

    def _job(self, job_id: str) -> Job:
        assert self._redis is not None
        return Job(job_id, self._redis, _queue_name=self.queue_name, _deserializer=_deserialize)

    async def _state(self, job_id: str) -> str:
        job = self._job(job_id)
        status = await job.status()
        if status != JobStatus.complete:
            return _STATES[status]
        result = await job.result_info()
        return "completed" if result is not None and result.success else "failed"

    # --- the worker's side ---

    def _job_function(self, name: JobName) -> Callable[..., Coroutine[Any, Any, Outcome]]:
        async def job(ctx: dict[str, Any], data: dict[str, Any]) -> Outcome:
            job_id: str = ctx["job_id"]

            async def progress(value: Progress) -> None:
                assert self._redis is not None
                # Kept until the job's result goes (see _job_ended), so a late
                # GET /jobs/:id still shows the last stage.
                await self._redis.set(self._progress_prefix + job_id, js_stringify(value), ex=KEEP_FAILED)
                await self._publish({"jobId": job_id, "kind": "progress", "progress": value})

            try:
                outcome = await self._process(name, _from_queue(data), progress)
            except Exception as exc:
                # worker.on("failed") → Sentry in jobs.ts. arq records the failure.
                report_server_error(exc)
                raise
            ctx["packforge_returned"] = True
            return outcome

        job.__qualname__ = job.__name__ = name
        return job

    async def _after_job_end(self, ctx: dict[str, Any]) -> None:
        """arq calls this once the job's result is saved, so a listener that reads it finds it."""
        await self._job_ended(ctx["job_id"], crashed=not ctx.get("packforge_returned"))

    async def _job_ended(self, job_id: str, *, crashed: bool) -> None:
        assert self._redis is not None
        keep = KEEP_FAILED if crashed else KEEP_COMPLETED
        async with self._redis.pipeline(transaction=False) as pipe:
            if crashed:  # BullMQ keeps failed jobs 7 days, completed ones 24 hours
                pipe.expire(result_key_prefix + job_id, keep)
            pipe.expire(self._progress_prefix + job_id, keep)
            await pipe.execute()
        await self._publish({"jobId": job_id, "kind": "failed" if crashed else "completed"})

    # --- status ---

    async def status(self, job_id: str, org_id: str) -> dict[str, Any]:
        """GET /jobs/:id: the job's state, progress, and result or error, for the org that queued it.

        Body: {id, name, state, progress?} plus `result` when it completed, or
        `error: {status, message}` when it failed. A job whose outcome was an
        HTTP error reads as "failed" with that status; a crash as "failed" with 500.
        """
        if self._redis is None:
            raise HttpError(404, "job queue is not configured (REDIS_URL); work runs inline")
        job = self._job(job_id)
        info = await job.info()
        if info is not None and not isinstance(info, JobResult) and info.score is None:
            # No longer in the queue: it finished between arq's two reads (or it
            # belongs to another stack's queue, which _ours then refuses).
            info = await job.result_info()
        if info is None or not self._ours(info) or _org_of(info) != org_id:
            raise HttpError(404, "job not found")
        if isinstance(info, JobResult):
            state = "completed" if info.success else "failed"
        else:
            status = await job.status()
            if status == JobStatus.complete:  # it finished between the two reads
                result = await job.result_info()
                if result is None:
                    raise HttpError(404, "job not found")
                info, state = result, "completed" if result.success else "failed"
            else:
                state = _STATES[status]
        base: dict[str, Any] = {"id": job_id, "name": info.function, "state": state}
        progress = await self._redis.get(self._progress_prefix + job_id)
        if progress is not None:
            value = js_json_parse(progress.decode())
            if is_progress(value):
                base["progress"] = value
        if not isinstance(info, JobResult):
            return base
        if not info.success:
            return {**base, "error": {"status": 500, "message": str(info.result)}}
        outcome = info.result
        if outcome["ok"]:
            return {**base, "result": outcome["value"]}
        error = {"status": outcome["status"], "message": outcome["message"]}
        return {**base, "state": "failed", "error": error}

    def _ours(self, info: JobDef) -> bool:
        """Whether the job belongs to this queue (QUEUE_PREFIX), not to another stack on the same Redis."""
        if isinstance(info, JobResult):
            return info.queue_name == self.queue_name
        return info.score is not None


def _org_of(info: JobDef) -> Any:
    """The org that queued the job: its data is the first argument, with `ctx` inside."""
    try:
        return info.args[0]["ctx"]["orgId"]
    except (IndexError, KeyError, TypeError):
        return None
