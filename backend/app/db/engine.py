"""The database connection pool.

DATABASE_URL is shared with the TS API, so it is written for Prisma (the TS
database library), for example
    postgresql://user:pass@host:5432/packforge?schema=public&pgbouncer=true
SQLAlchemy with the asyncpg driver needs a different scheme and does not
understand Prisma's extra options, so `asyncpg_url` translates them.

Prompt 2 adds the table models and Alembic, and must check the pooler settings
against a real Supabase pooler.
"""

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

# Prisma's default connect timeout. asyncpg's own default is 60 seconds, which
# would make /health hang for a minute when the database is unreachable.
DEFAULT_CONNECT_TIMEOUT_SECONDS = 5.0

# Prisma connection-pool options. SQLAlchemy has its own pool, so these are dropped.
_PRISMA_POOL_OPTIONS = {"connection_limit", "pool_timeout", "socket_timeout"}


def asyncpg_url(database_url: str) -> tuple[str, dict[str, Any]]:
    """Translate a Prisma-style DATABASE_URL into (SQLAlchemy URL, asyncpg connect arguments)."""
    parts = urlsplit(database_url)
    if parts.scheme not in ("postgresql", "postgres"):
        raise ValueError("DATABASE_URL must start with postgresql:// or postgres://")

    connect_args: dict[str, Any] = {"timeout": DEFAULT_CONNECT_TIMEOUT_SECONDS}
    server_settings: dict[str, str] = {}
    kept: list[tuple[str, str]] = []
    for key, value in parse_qsl(parts.query, keep_blank_values=True):
        if key == "schema":
            # Prisma's ?schema=x means "use tables in schema x".
            server_settings["search_path"] = value
        elif key == "connect_timeout":
            # Prisma: seconds, and 0 means wait forever.
            connect_args["timeout"] = float(value) or None
        elif key == "sslmode":
            # asyncpg takes the same mode names (require, verify-full, ...) as `ssl`.
            connect_args["ssl"] = value
        elif key == "pgbouncer":
            if value == "true":
                # A transaction-mode pooler (Supabase's port 6543) breaks
                # prepared-statement caches; Prisma's pgbouncer=true turns
                # them off, so do the same for asyncpg and SQLAlchemy.
                connect_args["statement_cache_size"] = 0
                kept.append(("prepared_statement_cache_size", "0"))
        elif key in _PRISMA_POOL_OPTIONS:
            continue
        else:
            kept.append((key, value))
    if server_settings:
        connect_args["server_settings"] = server_settings

    url = urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(kept), parts.fragment))
    return url, connect_args


def create_engine(database_url: str) -> AsyncEngine:
    """Create the pool. No connection is opened until the first query."""
    url, connect_args = asyncpg_url(database_url)
    return create_async_engine(url, connect_args=connect_args)


def get_engine(request: Request) -> AsyncEngine:
    """FastAPI dependency: the app's engine (created in app.main.create_app)."""
    return request.app.state.engine
