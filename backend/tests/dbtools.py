"""Helpers for the database tests.

Each test works in its own new Postgres *schema* (a namespace inside the test
database) instead of a new database, so the tests need no permission to create
databases. A URL with `?schema=name` points everything (app, Alembic, raw SQL)
at that schema, through the same translation the app uses for DATABASE_URL.
"""

from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import text

from app.db.engine import create_engine
from app.db.migrate import PRISMA_SQL_DIR, schema_differences

REPO_ROOT = Path(__file__).resolve().parents[2]
# The TS API's migrations. Present in a full checkout (and in CI); the copies
# inside backend/ are used when backend/ is on its own.
PRISMA_MIGRATIONS_DIR = REPO_ROOT / "apps" / "api" / "prisma" / "migrations"

# The table Prisma keeps its own migration history in.
PRISMA_MIGRATIONS_TABLE_SQL = """
CREATE TABLE "_prisma_migrations" (
    "id" VARCHAR(36) PRIMARY KEY NOT NULL,
    "checksum" VARCHAR(64) NOT NULL,
    "finished_at" TIMESTAMPTZ,
    "migration_name" VARCHAR(255) NOT NULL,
    "logs" TEXT,
    "rolled_back_at" TIMESTAMPTZ,
    "started_at" TIMESTAMPTZ NOT NULL DEFAULT now(),
    "applied_steps_count" INTEGER NOT NULL DEFAULT 0
)
"""


def with_schema(database_url: str, schema: str) -> str:
    parts = urlsplit(database_url)
    query = [(k, v) for k, v in parse_qsl(parts.query) if k != "schema"] + [("schema", schema)]
    return urlunsplit((parts.scheme, parts.netloc, parts.path, urlencode(query), parts.fragment))


def prisma_sql(migration_name: str) -> str:
    """Prisma's SQL for a migration, from apps/api when available."""
    original = PRISMA_MIGRATIONS_DIR / migration_name / "migration.sql"
    return (
        original.read_text() if original.exists() else (PRISMA_SQL_DIR / f"{migration_name}.sql").read_text()
    )


async def run_script(database_url: str, sql: str) -> None:
    """Run SQL that may hold several statements, as `psql` would."""
    engine = create_engine(database_url)
    try:
        async with engine.connect() as connection:
            raw = await connection.get_raw_connection()
            # asyncpg's own execute() runs a multi-statement script when given no parameters.
            await raw.driver_connection.execute(sql)  # type: ignore[union-attr]
    finally:
        await engine.dispose()


async def fetch(database_url: str, sql: str, **params: Any) -> list[tuple[Any, ...]]:
    """Run one statement and return its rows. Changes are committed."""
    engine = create_engine(database_url)
    try:
        async with engine.begin() as connection:
            result = await connection.execute(text(sql), params)
            return [tuple(row) for row in result]
    finally:
        await engine.dispose()


async def differences(database_url: str) -> list[Any]:
    """Alembic autogenerate's list of changes between the models and this schema."""
    engine = create_engine(database_url)
    try:
        async with engine.connect() as connection:
            return await connection.run_sync(schema_differences)
    finally:
        await engine.dispose()


async def snapshot(database_url: str) -> dict[str, list[tuple[Any, ...]]]:
    """Everything that defines the schema's tables, read from Postgres's own catalog.

    Two schemas with equal snapshots have the same tables, columns (type,
    nullability, default), constraints (with names and definitions), indexes and
    sequences. Alembic's own bookkeeping table is left out.

    Column *positions* are not compared. Prisma's second migration appended
    Org.subscriptionProvider/subscriptionRef and Export.storageKey after
    createdAt, while the models list them in schema.prisma's order (which is
    also the key order of Prisma's JSON). Position never matters to queries.
    """
    columns = await fetch(
        database_url,
        """
        SELECT c.relname, a.attname, format_type(a.atttypid, a.atttypmod),
               a.attnotnull, pg_get_expr(d.adbin, d.adrelid)
        FROM pg_attribute a
        JOIN pg_class c ON c.oid = a.attrelid
        JOIN pg_namespace n ON n.oid = c.relnamespace
        LEFT JOIN pg_attrdef d ON d.adrelid = a.attrelid AND d.adnum = a.attnum
        WHERE n.nspname = current_schema() AND c.relkind = 'r' AND a.attnum > 0
          AND NOT a.attisdropped AND c.relname <> 'alembic_version'
        ORDER BY 1, 2
        """,
    )
    constraints = await fetch(
        database_url,
        """
        SELECT conrelid::regclass::text, conname, contype, pg_get_constraintdef(oid)
        FROM pg_constraint
        WHERE connamespace = current_schema()::regnamespace AND conrelid::regclass::text <> 'alembic_version'
        ORDER BY 1, 2
        """,
    )
    indexes = await fetch(
        database_url,
        """
        SELECT tablename, indexname, replace(indexdef, current_schema() || '.', '')
        FROM pg_indexes
        WHERE schemaname = current_schema() AND tablename <> 'alembic_version'
        ORDER BY 1, 2
        """,
    )
    sequences = await fetch(
        database_url,
        """
        SELECT sequencename, data_type::text, start_value, increment_by, max_value
        FROM pg_sequences WHERE schemaname = current_schema() ORDER BY 1
        """,
    )
    return {"columns": columns, "constraints": constraints, "indexes": indexes, "sequences": sequences}
