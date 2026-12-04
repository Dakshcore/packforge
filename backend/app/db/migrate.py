"""Database migrations (Alembic), and the bridge from Prisma's migration history.

Run before starting the API:

    uv run python -m app.db.migrate

It works on three kinds of database:
- Empty: Alembic creates every table.
- Already managed by Prisma (the TS API's `prisma migrate deploy` has run;
  Prisma records what it applied in the `_prisma_migrations` table): Alembic
  records the same point as already applied ("stamping") without touching any
  table, then applies anything newer.
- Already managed by Alembic: applies anything newer.

Anything else (tables but no migration history, a Prisma migration that failed
half-way, or a Prisma migration with no Alembic copy) is refused rather than
guessed at.

The first Alembic revisions are copies of Prisma's migrations: each revision id
is the Prisma migration name, and it runs Prisma's own SQL file (copied into
app/db/migrations/prisma_sql/). So a database built by Alembic is identical to
one built by Prisma.

While both APIs share one database, schema changes should still be made as
Prisma migrations and then copied here (see PORTING_NOTES.md). A database
created by Alembic has no `_prisma_migrations` table, so `prisma migrate deploy`
must not be pointed at it afterwards.
"""

import asyncio
import re
import sys
from pathlib import Path
from typing import Any

from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from sqlalchemy import Connection, inspect, text

from app.db.engine import create_engine
from app.db.models import Base

BACKEND_DIR = Path(__file__).resolve().parents[2]
ALEMBIC_INI = BACKEND_DIR / "alembic.ini"
PRISMA_SQL_DIR = Path(__file__).parent / "migrations" / "prisma_sql"

# Prisma migrations copied as Alembic revisions, oldest first. Revision id = Prisma migration name.
PRISMA_MIRRORED = ["20261203092358_init", "20261204120000_payments_storage"]

# Tables Alembic must neither compare nor drop: Prisma's migration history.
IGNORED_TABLES = {"_prisma_migrations"}


class MigrationError(RuntimeError):
    """The database is in a state the migrator refuses to guess about."""


def include_object(obj: Any, name: str | None, type_: str, reflected: bool, compare_to: Any) -> bool:
    return not (type_ == "table" and name in IGNORED_TABLES)


# Shared by env.py (autogenerate) and the schema tests, so both compare the same things.
COMPARE_OPTIONS: dict[str, Any] = {
    "compare_type": True,
    "compare_server_default": True,
    "include_object": include_object,
}


def schema_differences(connection: Connection) -> list[Any]:
    """What Alembic autogenerate would change to make the database match the models.

    An empty list means the models and the database agree. Runs on a sync
    connection: from async code use `await conn.run_sync(schema_differences)`.
    """
    context = MigrationContext.configure(connection, opts=COMPARE_OPTIONS)
    return compare_metadata(context, Base.metadata)


def prisma_sql_statements(migration_name: str) -> list[str]:
    """Prisma's SQL for one migration, split into single statements.

    The asyncpg driver runs one statement at a time. Prisma's files are plain
    DDL with each statement ending in ";" at the end of a line and no ";" inside
    any text, so splitting there is safe.
    """
    sql = (PRISMA_SQL_DIR / f"{migration_name}.sql").read_text()
    statements = []
    for part in re.split(r";[ \t]*$", sql, flags=re.MULTILINE):
        lines = [
            line for line in part.strip().splitlines() if line.strip() and not line.strip().startswith("--")
        ]
        if lines:
            statements.append(part.strip())
    return statements


def alembic_config(database_url: str | None = None, *, configure_logging: bool = True) -> Config:
    """Alembic settings. Without `database_url`, env.py uses DATABASE_URL."""
    config = Config(str(ALEMBIC_INI))
    if database_url:
        config.attributes["database_url"] = database_url
    config.attributes["configure_logging"] = configure_logging
    return config


async def _read_state(database_url: str) -> tuple[set[str], list[str], list[str]]:
    """(table names, finished Prisma migrations, failed Prisma migrations)."""
    engine = create_engine(database_url)
    try:
        async with engine.connect() as connection:
            tables = set(await connection.run_sync(lambda sync: inspect(sync).get_table_names()))
            finished: list[str] = []
            failed: list[str] = []
            if "_prisma_migrations" in tables:
                rows = await connection.execute(
                    text(
                        'SELECT migration_name, finished_at IS NOT NULL FROM "_prisma_migrations"'
                        " WHERE rolled_back_at IS NULL ORDER BY migration_name"
                    )
                )
                for name, done in rows:
                    (finished if done else failed).append(name)
    finally:
        await engine.dispose()
    return tables, finished, failed


def migrate(database_url: str | None = None, *, configure_logging: bool = True) -> str:
    """Bring the database up to date. Returns a one-line description of what was done."""
    from app.config import get_settings

    url = database_url or get_settings().database_url
    config = alembic_config(url, configure_logging=configure_logging)
    tables, prisma_finished, prisma_failed = asyncio.run(_read_state(url))

    if "alembic_version" in tables:
        command.upgrade(config, "head")
        return "upgraded an Alembic-managed database to head"

    if prisma_failed:
        raise MigrationError(f"Prisma migration {prisma_failed[0]} failed half-way; fix it with Prisma first")
    if prisma_finished:
        unknown = [name for name in prisma_finished if name not in PRISMA_MIRRORED]
        if unknown:
            raise MigrationError(
                f"Prisma migration {unknown[0]} has no Alembic copy; add one (see PORTING_NOTES.md) first"
            )
        if prisma_finished != PRISMA_MIRRORED[: len(prisma_finished)]:
            raise MigrationError(
                f"Prisma applied {prisma_finished}, which is not a prefix of {PRISMA_MIRRORED}"
            )
        reached = prisma_finished[-1]
        command.stamp(config, reached)
        command.upgrade(config, "head")
        return f"stamped a Prisma-managed database at {reached}, then upgraded to head"

    ours = {table.name for table in Base.metadata.sorted_tables}
    if tables & ours:
        raise MigrationError(
            "the database has PackForge tables but no migration history (neither alembic_version"
            " nor _prisma_migrations); refusing to guess which migrations ran"
        )
    command.upgrade(config, "head")
    return "created all tables in an empty database"


def main() -> None:
    try:
        print(migrate(), flush=True)
    except MigrationError as exc:
        print(f"migration refused: {exc}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()
