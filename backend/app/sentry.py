"""Error reporting to Sentry (apps/api/src/sentry.ts).

Off unless SENTRY_DSN is set; every Sentry call is then a no-op. The API
reports unexpected errors and 5xx responses, never 4xx: app/errors.py calls
`report_server_error` for those, the job worker reports crashed jobs, and the
job socket reports internal errors.

`init_sentry` is called once per process: by create_app for the API ("api")
and by app/worker.py for a standalone worker ("worker"). Every event carries
the tag `service` with that name, as `initialScope.tags` does in TS.
"""

import sentry_sdk
from sentry_sdk.integrations.logging import ignore_logger_for_events

from app.config import Settings


def init_sentry(settings: Settings, service: str) -> bool:
    """Start Sentry when SENTRY_DSN is set and it is not running yet. True when this call started it."""
    dsn = (settings.sentry_dsn or "").strip()
    if not dsn or sentry_sdk.is_initialized():
        return False
    sentry_sdk.init(
        dsn=dsn,
        environment=settings.sentry_environment or settings.node_env or "development",
        release=settings.sentry_release or None,
        traces_sample_rate=settings.sentry_traces_sample_rate,
        # The SDK would otherwise switch on its FastAPI/Starlette integrations,
        # which report 5xx responses by themselves. Our error handlers already
        # report every 5xx once (app/errors.py), so each error would be sent
        # twice. The default integrations (logging, crash hooks) stay on.
        auto_enabling_integrations=False,
    )
    sentry_sdk.get_global_scope().set_tag("service", service)
    # arq logs every crashed job with logger.exception, which Sentry's logging
    # integration would send as a second event: the job already reported the
    # crash itself (app/jobs/queue.py), from another asyncio task, so Sentry's
    # duplicate filter cannot match the two. (In sentry-sdk 3, `ignore_logger`
    # only concerns the Sentry Logs product; this is the one for events.)
    ignore_logger_for_events("arq.worker")
    return True
