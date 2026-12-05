"""`python -m app.db.migrate` on empty, Prisma-managed and Alembic-managed databases."""

import asyncio
import uuid

import pytest

from app.db.migrate import PRISMA_MIRRORED, MigrationError, migrate
from tests.dbtools import PRISMA_MIGRATIONS_TABLE_SQL, fetch, prisma_sql, run_script, snapshot


async def run_migrate(url: str) -> str:
    # migrate() runs its own event loop (as it does from the command line), so it runs in a thread.
    return await asyncio.to_thread(migrate, url, configure_logging=False)


async def build_like_prisma_deploy(url: str, applied: list[str], *, unfinished: str | None = None) -> None:
    """What `prisma migrate deploy` leaves behind: the tables, plus its history rows."""
    await run_script(url, PRISMA_MIGRATIONS_TABLE_SQL)
    for name in applied:
        await run_script(url, prisma_sql(name))
    names = [(name, True) for name in applied] + ([(unfinished, False)] if unfinished else [])
    for name, finished in names:
        await fetch(
            url,
            'INSERT INTO "_prisma_migrations"'
            " (id, checksum, migration_name, finished_at, applied_steps_count)"
            " VALUES (:id, :checksum, :name, CASE WHEN :finished THEN now() END, 1) RETURNING 1",
            id=str(uuid.uuid4()),
            checksum="0" * 64,
            name=name,
            finished=finished,
        )


async def version(url: str) -> list[tuple[str]]:
    return await fetch(url, "SELECT version_num FROM alembic_version")  # type: ignore[return-value]


async def test_empty_database_gets_every_table(new_schema) -> None:
    url = await new_schema()
    assert await run_migrate(url) == "created all tables in an empty database"
    assert await version(url) == [(PRISMA_MIRRORED[-1],)]


async def test_running_twice_changes_nothing(new_schema) -> None:
    url = await new_schema()
    await run_migrate(url)
    before = await snapshot(url)
    assert await run_migrate(url) == "upgraded an Alembic-managed database to head"
    assert await snapshot(url) == before


async def test_prisma_managed_database_is_stamped_without_touching_tables(new_schema) -> None:
    url = await new_schema()
    await build_like_prisma_deploy(url, PRISMA_MIRRORED)
    await fetch(url, """INSERT INTO "Org" (id, name) VALUES ('org_1', 'Acme') RETURNING 1""")
    before = await snapshot(url)

    message = await run_migrate(url)

    assert message == f"stamped a Prisma-managed database at {PRISMA_MIRRORED[-1]}, then upgraded to head"
    assert await version(url) == [(PRISMA_MIRRORED[-1],)]
    assert await snapshot(url) == before
    assert await fetch(url, 'SELECT name FROM "Org"') == [("Acme",)]
    # Prisma's history is left alone, so the TS API's `prisma migrate deploy` keeps working.
    assert len(await fetch(url, 'SELECT 1 FROM "_prisma_migrations"')) == len(PRISMA_MIRRORED)


async def test_prisma_database_one_migration_behind_is_stamped_then_upgraded(new_schema) -> None:
    behind, current = await new_schema(), await new_schema()
    await build_like_prisma_deploy(behind, PRISMA_MIRRORED[:1])
    await build_like_prisma_deploy(current, PRISMA_MIRRORED)

    assert (
        await run_migrate(behind)
        == f"stamped a Prisma-managed database at {PRISMA_MIRRORED[0]}, then upgraded to head"
    )
    assert await version(behind) == [(PRISMA_MIRRORED[-1],)]
    # Same tables as a database Prisma brought fully up to date.
    assert await snapshot(behind) == await snapshot(current)


async def test_half_finished_prisma_migration_is_refused(new_schema) -> None:
    url = await new_schema()
    await build_like_prisma_deploy(url, PRISMA_MIRRORED[:1], unfinished=PRISMA_MIRRORED[1])
    with pytest.raises(MigrationError, match="failed half-way"):
        await run_migrate(url)
    # Only this test's schema: other schemas in the test database (test_e2e.py leaves
    # api_test_py behind on purpose) may well have an alembic_version table.
    tables = await fetch(url, "SELECT tablename FROM pg_tables WHERE schemaname = current_schema()")
    assert "alembic_version" not in {row[0] for row in tables}


async def test_prisma_migration_without_an_alembic_copy_is_refused(new_schema) -> None:
    url = await new_schema()
    await build_like_prisma_deploy(url, PRISMA_MIRRORED)
    await fetch(
        url,
        """INSERT INTO "_prisma_migrations" (id, checksum, migration_name, finished_at)
           VALUES ('x', 'x', '20270101000000_new_thing', now()) RETURNING 1""",
    )
    with pytest.raises(MigrationError, match="20270101000000_new_thing has no Alembic copy"):
        await run_migrate(url)


async def test_tables_without_any_migration_history_are_refused(new_schema) -> None:
    url = await new_schema()
    await run_script(url, prisma_sql(PRISMA_MIRRORED[0]))  # tables, but no _prisma_migrations
    with pytest.raises(MigrationError, match="no migration history"):
        await run_migrate(url)
