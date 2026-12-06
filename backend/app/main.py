"""The FastAPI application.

Run it with `uv run python -m app` (see app/__main__.py), or under any ASGI
server as the factory `app.main:create_app`.

`create_app` builds a fresh app each time it is called. Tests use that to give
each test its own app and settings.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from sqlalchemy import text

from app.auth import make_token_verifier
from app.config import Settings, get_settings
from app.db.engine import create_engine
from app.db.session import create_sessionmaker
from app.engine import create_engine_client
from app.errors import JsonResponse, install_error_handlers
from app.jobs import Jobs
from app.jobs import socket as job_socket_routes
from app.jobs.socket import JobSocket
from app.middleware import ExpressCompatMiddleware
from app.routers import billing, catalog, designs, jobs, marketplace, payments, production
from app.sentry import init_sentry
from app.services.storage import Storage


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    """Startup checks, then shutdown cleanup. Mirrors apps/api/src/main.ts."""
    settings: Settings = app.state.settings
    # main.ts refuses to start when AI_PROVIDER is misconfigured.
    problem = settings.ai_provider_problem()
    if problem:
        raise RuntimeError(problem)
    # The TS API connects to the database while booting (Prisma $connect in
    # Db.onModuleInit), so it will not start without a reachable database.
    async with app.state.engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
    # main.ts calls initSentry("api") first thing; it does nothing without SENTRY_DSN.
    init_sentry(settings, "api")
    # With REDIS_URL: connect, listen for job events, and start the in-process
    # worker unless QUEUE_WORKER=off. Fails when Redis cannot be reached.
    await app.state.jobs.start()
    print(
        f"PackForge API listening on http://localhost:{settings.port}"
        f" (auth: {settings.auth_mode or 'none'}, ai: {settings.ai_provider},"
        f" queue: {'redis' if settings.redis_url else 'inline'},"
        f" storage: {'s3' if settings.s3_bucket else 'inline'})",
        flush=True,
    )
    yield
    app.state.job_socket.close()
    await app.state.jobs.close()  # lets running jobs finish first
    app.state.storage.close()
    await app.state.engine.dispose()
    await app.state.engine_client.aclose()


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    # Interactive API docs at /docs, outside production only. The TS API has
    # no such pages; they are an addition for development.
    docs = not settings.is_production
    app = FastAPI(
        title="PackForge API",
        lifespan=lifespan,
        default_response_class=JsonResponse,
        # Express serves /health/ as /health instead of redirecting; the
        # middleware strips the slash, so FastAPI's redirect is turned off.
        redirect_slashes=False,
        docs_url="/docs" if docs else None,
        openapi_url="/openapi.json" if docs else None,
        redoc_url=None,
        # FastAPI's built-in OpenTelemetry layer is off: we report errors with
        # Sentry, not OpenTelemetry. It must be off explicitly, because with
        # opentelemetry-api 1.46 FastAPI 0.165 wrongly thinks telemetry is set
        # up and then fails every request with a TypeError (PORTING_NOTES.md).
        telemetry={"tracing": False, "metrics": False, "logs": False},
    )
    app.state.settings = settings
    app.state.engine = create_engine(settings.database_url)
    app.state.sessionmaker = create_sessionmaker(app.state.engine)
    # The packaging engine: dielines in Python (app/engine/dielines), preflight
    # and AI through services/engine-bridge for now. Opens no connection until
    # first used.
    app.state.engine_client = create_engine_client(settings)
    # Checks Clerk session tokens (AUTH_MODE=clerk). Opens no connection until
    # it has to fetch Clerk's public keys.
    app.state.token_verifier = make_token_verifier(settings)
    # Export files on S3 when S3_BUCKET is set (opens no connection until used).
    app.state.storage = Storage(settings)
    # The job queue: runs work inline without REDIS_URL; connects in the lifespan.
    app.state.jobs = Jobs(settings, app.state.sessionmaker, app.state.engine_client, app.state.storage)
    # The /ws socket's clients and its feed of job events.
    app.state.job_socket = JobSocket(app.state.jobs)

    install_error_handlers(app)
    app.add_middleware(ExpressCompatMiddleware, json_limit_bytes=settings.json_body_limit_bytes)

    app.include_router(catalog.router)
    app.include_router(billing.router)
    app.include_router(designs.router)
    app.include_router(production.router)
    app.include_router(marketplace.router)
    app.include_router(payments.router)
    app.include_router(jobs.router)
    app.include_router(job_socket_routes.router)
    return app
