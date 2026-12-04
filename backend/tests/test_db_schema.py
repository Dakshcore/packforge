"""The models and the Alembic migrations describe exactly Prisma's tables.

Both APIs share one database during the switch-over, so any difference here
would break one of them. Three independent checks:

1. Alembic autogenerate, run against a database built from Prisma's own SQL,
   finds nothing to change (the check the prompt asked for).
2. The tables SQLAlchemy creates from the models are identical, in Postgres's
   own catalog, to the ones Prisma's SQL creates. Stricter than (1): Alembic
   autogenerate cannot see some differences, such as TEXT[] versus TEXT.
3. `alembic upgrade head` on an empty database builds those same tables.
"""

import asyncio

import pytest
from alembic import command
from alembic.script import ScriptDirectory

from app.db.engine import create_engine
from app.db.migrate import PRISMA_MIRRORED, PRISMA_SQL_DIR, alembic_config, prisma_sql_statements
from app.db.models import Base
from tests.dbtools import PRISMA_MIGRATIONS_DIR, differences, fetch, prisma_sql, run_script, snapshot

# --- no database needed ---


@pytest.mark.skipif(not PRISMA_MIGRATIONS_DIR.exists(), reason="needs the full repository (apps/api)")
def test_every_prisma_migration_is_copied_byte_for_byte() -> None:
    prisma = sorted(path.name for path in PRISMA_MIGRATIONS_DIR.iterdir() if path.is_dir())
    assert prisma == PRISMA_MIRRORED, (
        "a Prisma migration was added or renamed: copy it (see PORTING_NOTES.md)"
    )
    for name in prisma:
        original = (PRISMA_MIGRATIONS_DIR / name / "migration.sql").read_bytes()
        assert (PRISMA_SQL_DIR / f"{name}.sql").read_bytes() == original, f"{name}.sql differs from apps/api"


def test_alembic_revisions_mirror_prisma_migrations_in_order() -> None:
    script = ScriptDirectory.from_config(alembic_config())
    oldest_first = [revision.revision for revision in reversed(list(script.walk_revisions()))]
    assert oldest_first[: len(PRISMA_MIRRORED)] == PRISMA_MIRRORED
    assert len(script.get_heads()) == 1


def test_prisma_sql_splits_into_single_statements() -> None:
    init = prisma_sql_statements("20261203092358_init")
    # 17 tables, 22 indexes, 5 foreign keys.
    assert len(init) == 44
    assert sum(s.startswith('-- CreateTable\nCREATE TABLE "') for s in init) == 17
    assert all(";" not in statement for statement in init)
    payments = prisma_sql_statements("20261204120000_payments_storage")
    assert len(payments) == 5  # 2 ALTER TABLE, 1 CREATE TABLE, 2 CREATE UNIQUE INDEX


# --- against Postgres ---


async def build_with_prisma_sql(url: str) -> None:
    for name in PRISMA_MIRRORED:
        await run_script(url, prisma_sql(name))


async def test_autogenerate_finds_no_differences_against_prismas_schema(new_schema) -> None:
    url = await new_schema()
    await build_with_prisma_sql(url)
    assert await differences(url) == []


async def test_models_create_exactly_prismas_tables(new_schema) -> None:
    prisma_url, models_url = await new_schema(), await new_schema()
    await build_with_prisma_sql(prisma_url)
    engine = create_engine(models_url)
    try:
        async with engine.begin() as connection:
            await connection.run_sync(Base.metadata.create_all)
    finally:
        await engine.dispose()

    prisma, models = await snapshot(prisma_url), await snapshot(models_url)
    assert len(prisma["columns"]) == 166 and len(prisma["indexes"]) == 42
    for part in prisma:
        assert models[part] == prisma[part], part


async def test_alembic_upgrade_builds_prismas_tables(new_schema) -> None:
    prisma_url, alembic_url = await new_schema(), await new_schema()
    await build_with_prisma_sql(prisma_url)
    # Alembic's commands start their own event loop, so they run in a thread.
    await asyncio.to_thread(command.upgrade, alembic_config(alembic_url, configure_logging=False), "head")

    assert await snapshot(alembic_url) == await snapshot(prisma_url)
    assert await fetch(alembic_url, "SELECT version_num FROM alembic_version") == [(PRISMA_MIRRORED[-1],)]
    assert await differences(alembic_url) == []


async def test_alembic_downgrade_removes_everything_and_upgrade_rebuilds(new_schema) -> None:
    url = await new_schema()
    config = alembic_config(url, configure_logging=False)
    await asyncio.to_thread(command.upgrade, config, "head")
    before = await snapshot(url)

    await asyncio.to_thread(command.downgrade, config, "base")
    tables = await fetch(url, "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
    assert tables == [("alembic_version",)]

    await asyncio.to_thread(command.upgrade, config, "head")
    assert await snapshot(url) == before
