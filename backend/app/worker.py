"""Standalone job worker: `uv run python -m app.worker` (apps/api/src/worker.ts).

Runs exports, artwork renders and direction sets from the queue, with the
same environment as the API. REDIS_URL is required. Run the API instances
with QUEUE_WORKER=off to keep this work off the request-serving processes;
without that, each API process also runs a worker of its own.

Stops on SIGTERM or Ctrl-C after the jobs it is running have finished.
"""

import asyncio
import signal

from sqlalchemy import text

from app.config import Settings, get_settings
from app.db.engine import create_engine
from app.db.session import create_sessionmaker
from app.engine import HttpEngineClient
from app.jobs.queue import QUEUE, Jobs
from app.sentry import init_sentry
from app.services.storage import Storage


def check_settings(settings: Settings) -> None:
    """Refuse to start without a queue to work on, or when told not to work (the TS messages).

    The values are compared as worker.ts compares them, without trimming: an
    empty REDIS_URL is unset (Settings drops empty values), and only exactly
    "off" turns the worker off, as it does for the API's in-process worker.
    """
    if not settings.redis_url:
        raise SystemExit("the worker needs REDIS_URL")
    if settings.queue_worker == "off":
        raise SystemExit("QUEUE_WORKER=off disables the worker; unset it for this process")


async def run(settings: Settings, stop: asyncio.Event) -> None:
    """Work until `stop` is set, then let the running jobs finish and disconnect."""
    init_sentry(settings, "worker")
    engine = create_engine(settings.database_url)
    engine_client = HttpEngineClient.from_settings(settings)
    storage = Storage(settings)
    jobs = Jobs(settings, create_sessionmaker(engine), engine_client, storage)
    try:
        # The TS worker boots the whole app module, which connects to the database.
        async with engine.connect() as connection:
            await connection.execute(text("SELECT 1"))
        await jobs.start()
        print(f"PackForge worker consuming {QUEUE} (concurrency {settings.queue_concurrency})", flush=True)
        await stop.wait()
    finally:
        await jobs.close()
        storage.close()
        await engine.dispose()
        await engine_client.aclose()


async def _main() -> None:
    settings = get_settings()
    check_settings(settings)
    stop = asyncio.Event()
    loop = asyncio.get_running_loop()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stop.set)
    await run(settings, stop)


def main() -> None:
    asyncio.run(_main())


if __name__ == "__main__":
    main()
