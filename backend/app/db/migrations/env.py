"""Alembic's entry point: how to connect, and what to compare against.

Use `uv run python -m app.db.migrate` for normal upgrades. Plain `alembic`
commands also work from the backend folder, for example
`uv run alembic revision --autogenerate -m "add column"`.
"""

import asyncio
from logging.config import fileConfig

from alembic import context
from sqlalchemy import Connection, pool

from app.config import get_settings
from app.db.engine import create_engine
from app.db.migrate import COMPARE_OPTIONS
from app.db.models import Base

config = context.config

if config.config_file_name is not None and config.attributes.get("configure_logging", True):
    # disable_existing_loggers=False keeps the API's own loggers working.
    fileConfig(config.config_file_name, disable_existing_loggers=False)


def database_url() -> str:
    return config.attributes.get("database_url") or get_settings().database_url


def run_migrations_offline() -> None:
    """`alembic upgrade head --sql`: print the SQL instead of running it."""
    context.configure(
        url="postgresql://",
        target_metadata=Base.metadata,
        literal_binds=True,
        dialect_opts={"paramstyle": "named"},
        **COMPARE_OPTIONS,
    )
    with context.begin_transaction():
        context.run_migrations()


def run_sync_migrations(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata, **COMPARE_OPTIONS)
    with context.begin_transaction():
        context.run_migrations()


async def run_async_migrations() -> None:
    # NullPool: a migration run is one short-lived connection.
    engine = create_engine(database_url(), poolclass=pool.NullPool)
    try:
        async with engine.connect() as connection:
            await connection.run_sync(run_sync_migrations)
    finally:
        await engine.dispose()


if context.is_offline_mode():
    run_migrations_offline()
else:
    asyncio.run(run_async_migrations())
