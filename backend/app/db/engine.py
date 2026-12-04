"""The database connection pool.

DATABASE_URL is shared with the TS API, so it is written for Prisma (the TS
database library), for example
    postgresql://user:pass@host:5432/packforge?schema=public&pgbouncer=true
SQLAlchemy with the asyncpg driver needs a different scheme and does not
understand Prisma's extra options, so `asyncpg_url` translates them.

Supabase's transaction pooler (port 6543, or any URL with Prisma's
`pgbouncer=true`) hands each transaction to whichever database connection is
free. Prepared statements live on one database connection, so they break under
it. For those URLs, statement caching is turned off and every prepared
statement gets a unique name (the setup SQLAlchemy's documentation gives for
pgbouncer). Avoid `?schema=` on a pooler URL: it becomes a `search_path`
startup setting, which PgBouncer refuses unless configured to ignore it.
"""

from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit
from uuid import uuid4

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

# Prisma's default connect timeout. asyncpg's own default is 60 seconds, which
# would make /health hang for a minute when the database is unreachable.
DEFAULT_CONNECT_TIMEOUT_SECONDS = 5.0

# Prisma connection-pool options. SQLAlchemy has its own pool, so these are dropped.
_PRISMA_POOL_OPTIONS = {"connection_limit", "pool_timeout", "socket_timeout"}

# Supabase's transaction-mode pooler listens on this port.
SUPABASE_TRANSACTION_POOLER_PORT = 6543


def unique_statement_name() -> str:
    return f"__asyncpg_{uuid4()}__"


def asyncpg_url(database_url: str) -> tuple[str, dict[str, Any]]:
    """Translate a Prisma-style DATABASE_URL into (SQLAlchemy URL, asyncpg connect arguments)."""
    parts = urlsplit(database_url)
    if parts.scheme not in ("postgresql", "postgres"):
        raise ValueError("DATABASE_URL must start with postgresql:// or postgres://")

    connect_args: dict[str, Any] = {"timeout": DEFAULT_CONNECT_TIMEOUT_SECONDS}
    server_settings: dict[str, str] = {}
    kept: list[tuple[str, str]] = []
    behind_pooler = parts.port == SUPABASE_TRANSACTION_POOLER_PORT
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
            behind_pooler = behind_pooler or value == "true"
        elif key in _PRISMA_POOL_OPTIONS:
            continue
        else:
            kept.append((key, value))
    if server_settings:
        connect_args["server_settings"] = server_settings
    if behind_pooler:
        connect_args["statement_cache_size"] = 0  # asyncpg's own cache
        connect_args["prepared_statement_name_func"] = unique_statement_name
        kept.append(("prepared_statement_cache_size", "0"))  # SQLAlchemy's cache

    url = urlunsplit(("postgresql+asyncpg", parts.netloc, parts.path, urlencode(kept), parts.fragment))
    return url, connect_args


def create_engine(database_url: str, **engine_options: Any) -> AsyncEngine:
    """Create the pool. No connection is opened until the first query."""
    url, connect_args = asyncpg_url(database_url)
    return create_async_engine(url, connect_args=connect_args, **engine_options)


def get_engine(request: Request) -> AsyncEngine:
    """FastAPI dependency: the app's engine (created in app.main.create_app)."""
    return request.app.state.engine
