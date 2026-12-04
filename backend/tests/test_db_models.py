"""Reading and writing rows through the models, on tables built by Prisma's SQL."""

import os
from collections.abc import AsyncIterator
from datetime import UTC, datetime

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.engine import create_engine
from app.db.migrate import PRISMA_MIRRORED
from app.db.models import (
    ApprovalEvent,
    Design,
    DesignVersion,
    Factory,
    LedgerEntry,
    Org,
    Project,
    User,
    WebhookEvent,
)
from app.db.session import create_sessionmaker
from tests.dbtools import prisma_sql, run_script
from tests.test_ids import CUID


@pytest.fixture
async def sessions(new_schema) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """Sessions on a fresh schema with Prisma's tables."""
    url = await new_schema()
    for name in PRISMA_MIRRORED:
        await run_script(url, prisma_sql(name))
    engine = create_engine(url)
    yield create_sessionmaker(engine)
    await engine.dispose()


async def add_design(session: AsyncSession) -> Design:
    """An org, its owner, a project and a design at version 1."""
    session.add_all([Org(id="org_1", name="Acme"), User(id="user_1", org_id="org_1")])
    project = Project(org_id="org_1", name="Chips", brief={"product": "chips"})
    session.add(project)
    await session.flush()
    design = Design(
        project_id=project.id, org_id="org_1", template_code="pouch", head_version=1, head_version_hash="h1"
    )
    session.add(design)
    await session.flush()
    return design


async def test_rows_round_trip_with_prisma_defaults(sessions) -> None:
    async with sessions() as session, session.begin():
        design = await add_design(session)
        session.add(
            DesignVersion(
                design_id=design.id, version=1, version_hash="h1", doc={"layers": []}, created_by_id="user_1"
            )
        )

    async with sessions() as session:
        org = await session.get(Org, "org_1")
        assert org is not None
        assert org.plan_code == "FREE"
        assert org.subscription_provider is None
        loaded = (await session.scalars(select(Design))).one()
        assert CUID.match(loaded.id)
        assert loaded.created_at == loaded.updated_at
        version = (await session.scalars(select(DesignVersion))).one()
        assert version.doc == {"layers": []}
        assert version.parent_version_hash is None


async def test_timestamps_are_utc_whatever_the_database_time_zone(sessions) -> None:
    async with sessions() as session, session.begin():
        # A database outside UTC would make CURRENT_TIMESTAMP local time; the
        # models must not depend on it.
        await session.execute(text("SET LOCAL TIME ZONE 'Asia/Kolkata'"))
        session.add(Org(id="org_1", name="Acme"))

    async with sessions() as session:
        org = await session.get(Org, "org_1")
        assert org is not None
        assert org.created_at.tzinfo is None
        assert org.created_at.microsecond % 1000 == 0
        assert abs((datetime.now(UTC).replace(tzinfo=None) - org.created_at).total_seconds()) < 60


async def test_updated_at_moves_on_update(sessions) -> None:
    long_ago = datetime(2020, 1, 1)
    async with sessions() as session, session.begin():
        design = await add_design(session)
        await session.execute(text('UPDATE "Design" SET "updatedAt" = :t'), {"t": long_ago})

    async with sessions() as session, session.begin():
        loaded = await session.get(Design, design.id)
        assert loaded is not None and loaded.updated_at == long_ago
        loaded.head_version = 2

    async with sessions() as session:
        reloaded = await session.get(Design, design.id)
        assert reloaded is not None
        assert reloaded.updated_at > long_ago
        assert reloaded.created_at == design.created_at


async def test_list_columns_default_to_empty_lists_and_json_none_is_sql_null(sessions) -> None:
    async with sessions() as session, session.begin():
        session.add(
            Factory(
                org_id="org_f",
                legal_name="Box Co",
                gstin="27AAAAA0000A1Z5",
                udyam_reg="U1",
                lat=19.0,
                lng=72.8,
                city="Mumbai",
                state="MH",
                max_sheet_w=1000,
                max_sheet_h=700,
                min_qty=500,
                lead_time_days=10,
                capacity_per_month=10_000,
                onboarding_source="self",
                processes=["offset"],
            )
        )
        session.add(WebhookEvent(provider="stripe", event_id="evt_1", type="checkout", outcome="ignored"))

    async with sessions() as session:
        factory = (await session.scalars(select(Factory))).one()
        assert factory.processes == ["offset"]
        assert factory.substrates == []
        assert factory.status == "pending"
        assert factory.rating == 0.0
        null_detail = await session.scalar(text('SELECT "detail" IS NULL FROM "WebhookEvent"'))
        assert null_detail is True


async def test_serial_seq_columns_count_up(sessions) -> None:
    async with sessions() as session, session.begin():
        for n in range(3):
            session.add(
                LedgerEntry(org_id="org_1", reason="purchase", debit=0, credit=10, balance_after=10 * (n + 1))
            )
        session.add(
            ApprovalEvent(
                design_id="d",
                org_id="org_1",
                decision="approve",
                design_version_hash="h",
                actor_id="u",
                actor_role="Owner",
            )
        )

    async with sessions() as session:
        entries = (await session.scalars(select(LedgerEntry).order_by(LedgerEntry.seq))).all()
        assert [entry.seq for entry in entries] == [1, 2, 3]
        assert all(CUID.match(entry.id) for entry in entries)
        assert (await session.scalars(select(ApprovalEvent))).one().seq == 1


async def test_unique_keys_are_enforced(sessions) -> None:
    async with sessions() as session, session.begin():
        design = await add_design(session)
        session.add(
            DesignVersion(design_id=design.id, version=1, version_hash="h1", doc={}, created_by_id="u")
        )

    async with sessions() as session:
        with pytest.raises(IntegrityError, match="DesignVersion_designId_version_key"):
            async with session.begin():
                session.add(
                    DesignVersion(
                        design_id=design.id, version=1, version_hash="h2", doc={}, created_by_id="u"
                    )
                )


async def test_parent_rows_cannot_be_deleted_while_children_exist(sessions) -> None:
    async with sessions() as session, session.begin():
        await add_design(session)

    async with sessions() as session:
        with pytest.raises(IntegrityError, match="User_orgId_fkey"):
            async with session.begin():
                await session.execute(text("""DELETE FROM "Org" WHERE id = 'org_1'"""))


async def test_to_row_matches_prismas_json(sessions) -> None:
    async with sessions() as session, session.begin():
        org = Org(id="org_1", name="Acme", created_at=datetime(2026, 12, 5, 9, 30, 0, 123000))
        session.add(org)

    # Prisma's field names, in schema.prisma's order, with dates as ISO strings.
    assert org.to_row() == {
        "id": "org_1",
        "name": "Acme",
        "planCode": "FREE",
        "subscriptionProvider": None,
        "subscriptionRef": None,
        "createdAt": "2026-12-05T09:30:00.123Z",
    }


async def test_relationships_must_be_loaded_explicitly(sessions) -> None:
    async with sessions() as session, session.begin():
        await add_design(session)

    async with sessions() as session:
        user = await session.get(User, "user_1")
        assert user is not None
        # A hidden lazy load cannot run in async code; the models refuse instead of failing obscurely.
        with pytest.raises(Exception, match="raise"):
            _ = user.org


async def test_sessions_work_with_pooler_settings(database_url, new_schema) -> None:
    """The settings used behind Supabase's pooler (no statement cache, unique statement
    names) still run parameterised queries and transactions, here on a direct connection."""
    url = await new_schema()
    for name in PRISMA_MIRRORED:
        await run_script(url, prisma_sql(name))
    engine = create_engine(url + "&pgbouncer=true")
    try:
        sessions = create_sessionmaker(engine)
        for n in range(3):
            async with sessions() as session, session.begin():
                session.add(Org(id=f"org_{n}", name=f"Org {n}"))
        async with sessions() as session:
            names = (await session.scalars(select(Org.name).where(Org.id.in_(["org_0", "org_2"])))).all()
            assert sorted(names) == ["Org 0", "Org 2"]
    finally:
        await engine.dispose()


@pytest.mark.skipif(
    not os.environ.get("TEST_POOLER_DATABASE_URL"),
    reason="set TEST_POOLER_DATABASE_URL to a Supabase pooler URL (port 6543) to run",
)
async def test_real_supabase_pooler() -> None:
    """Many statements over few connections through the real pooler. Read-only: it
    touches no tables, so it is safe to point at any database."""
    engine = create_engine(os.environ["TEST_POOLER_DATABASE_URL"], pool_size=2, max_overflow=0)
    try:
        for n in range(50):
            async with engine.begin() as connection:
                assert await connection.scalar(text("SELECT CAST(:n AS integer) + 1"), {"n": n}) == n + 1
                assert await connection.scalar(text("SELECT length(CAST(:s AS text))"), {"s": "x" * n}) == n
    finally:
        await engine.dispose()
