"""The credit ledger, audit events, and the invalid / transition / must helpers.

The concurrency test is the important one: 20 requests spending from one org
at the same moment must never take its balance below zero, and the ledger
must stay a consistent chain (each row's balance = previous balance - debit +
credit). It also proves it would catch the bug: with the lock switched off,
the same run overdraws.
"""

import asyncio
from collections.abc import AsyncIterator
from typing import Any

import pytest
from sqlalchemy import select, text
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import ledger
from app.audit import audit
from app.auth import RequestCtx
from app.db.engine import create_engine
from app.db.models import AuditEvent, LedgerEntry, Org
from app.db.session import create_sessionmaker
from app.domain.collab import COST_PER_ACTION
from app.domain.shared.errors import DomainError
from app.errors import ApiError, HttpError, PlainHttpError, invalid, must, transition

# --- invalid / transition / must (no database) ---


def fail(error: BaseException) -> Any:
    raise error


def test_invalid_turns_domain_errors_into_422() -> None:
    assert invalid(lambda: 7) == 7
    with pytest.raises(HttpError) as caught:
        invalid(lambda: fail(DomainError("unknown template NOPE")))
    assert caught.value.status == 422
    assert caught.value.body == {
        "message": "unknown template NOPE",
        "error": "Unprocessable Entity",
        "statusCode": 422,
    }


def test_transition_turns_domain_errors_into_409() -> None:
    with pytest.raises(HttpError) as caught:
        transition(lambda: fail(DomainError("cannot ship a draft")))
    assert caught.value.body == {"message": "cannot ship a draft", "error": "Conflict", "statusCode": 409}


def test_http_errors_pass_through_unchanged() -> None:
    original = PlainHttpError(402, "insufficient credits: have 0, need 5 for export")
    for helper in (invalid, transition):
        with pytest.raises(ApiError) as caught:
            helper(lambda: fail(original))
        assert caught.value is original


def test_any_other_exception_is_caught_too() -> None:
    # As in the TS code: not only DomainError. The message is Python's own.
    with pytest.raises(HttpError) as caught:
        invalid(lambda: fail(TypeError("bad operand")))
    assert (caught.value.status, caught.value.body["message"]) == (422, "bad operand")


def test_async_functions_are_refused() -> None:
    async def domain() -> int:
        return 1

    with pytest.raises(TypeError, match="plain function"):
        invalid(domain)  # type: ignore[arg-type]


def test_must() -> None:
    with pytest.raises(HttpError) as caught:
        must(None, "design")
    assert caught.value.body == {"message": "design not found", "error": "Not Found", "statusCode": 404}
    # Only None (null / undefined) is "not found"; other falsy values are real values.
    assert must(0, "count") == 0
    assert must("", "name") == ""
    assert must([], "list") == []


# --- the ledger (database) ---


@pytest.fixture
async def sessions(tables_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    engine = create_engine(tables_url)
    yield create_sessionmaker(engine)
    await engine.dispose()


async def make_org(sessions: async_sessionmaker[AsyncSession], org_id: str, credits: int) -> None:
    async with sessions() as session, session.begin():
        session.add(Org(id=org_id, name=org_id))
        await session.flush()
        if credits:
            await ledger.grant(session, org_id, "subscription_grant", credits)


async def rows(sessions: async_sessionmaker[AsyncSession], org_id: str) -> list[LedgerEntry]:
    async with sessions() as session:
        query = select(LedgerEntry).where(LedgerEntry.org_id == org_id).order_by(LedgerEntry.seq)
        return list((await session.execute(query)).scalars())


def assert_consistent_chain(entries: list[LedgerEntry]) -> None:
    balance = 0
    for row in entries:
        balance = balance - row.debit + row.credit
        assert row.balance_after == balance, [(r.reason, r.debit, r.credit, r.balance_after) for r in entries]
        assert balance >= 0


async def test_spend_grant_and_balance(sessions) -> None:
    await make_org(sessions, "org-l", 0)
    async with sessions() as session, session.begin():
        assert await ledger.balance(session, "org-l") == 0
        with pytest.raises(PlainHttpError) as caught:
            await ledger.spend(session, "org-l", "export", "design-1")
        # 402 is shape B: no "error" field.
        assert caught.value.body == {
            "statusCode": 402,
            "message": "insufficient credits: have 0, need 5 for export",
        }

    async with sessions() as session, session.begin():
        granted = await ledger.grant(session, "org-l", "purchase", 12, "pay_1")
        spent = await ledger.spend(session, "org-l", "render", "job-1")
        assert await ledger.balance(session, "org-l") == 12 - COST_PER_ACTION["render"]
    assert set(granted) == {"id", "orgId", "reason", "debit", "credit", "balanceAfter", "refId"}
    assert granted["id"] != "new" and len(granted["id"]) == 25  # the row's own cuid
    assert (granted["credit"], granted["balanceAfter"], granted["refId"]) == (12, 12, "pay_1")
    assert (spent["debit"], spent["balanceAfter"], spent["refId"]) == (COST_PER_ACTION["render"], 10, "job-1")


async def test_grant_refuses_non_positive_amounts_with_422(sessions) -> None:
    await make_org(sessions, "org-g", 0)
    async with sessions() as session, session.begin():
        with pytest.raises(HttpError) as caught:
            await ledger.grant(session, "org-g", "purchase", 0)
    assert caught.value.body == {
        "message": "grant must be positive",
        "error": "Unprocessable Entity",
        "statusCode": 422,
    }


async def test_entries_leave_out_an_empty_ref_id(sessions) -> None:
    await make_org(sessions, "org-r", 30)
    async with sessions() as session, session.begin():
        no_ref = await ledger.grant(session, "org-r", "purchase", 5)
        empty_ref = await ledger.spend(session, "org-r", "export", "")
    assert "refId" not in no_ref and "refId" not in empty_ref
    stored = await rows(sessions, "org-r")
    # `refId ?? null`: a missing ref id is stored as NULL, an empty one as "".
    assert [row.ref_id for row in stored] == [None, None, ""]


async def test_a_rolled_back_spend_leaves_no_trace(sessions) -> None:
    await make_org(sessions, "org-b", 30)
    with pytest.raises(RuntimeError):
        async with sessions() as session, session.begin():
            await ledger.spend(session, "org-b", "export", "design-1")
            raise RuntimeError("the paid-for work failed")
    async with sessions() as session:
        assert await ledger.balance(session, "org-b") == 30


async def spend_concurrently(sessions: async_sessionmaker[AsyncSession], org_id: str, n: int) -> list[Any]:
    start = asyncio.Event()

    async def one(i: int) -> Any:
        await start.wait()  # all 20 start together
        try:
            async with sessions() as session, session.begin():
                return await ledger.spend(session, org_id, "export", f"design-{i}")
        except PlainHttpError as error:
            return error

    tasks = [asyncio.create_task(one(i)) for i in range(n)]
    await asyncio.sleep(0)
    start.set()
    return await asyncio.gather(*tasks)


@pytest.fixture
def slow_reads(monkeypatch: pytest.MonkeyPatch) -> None:
    """Widen the race: wait a little between reading the balance and writing the new row."""
    read = ledger._latest

    async def slow(session: AsyncSession, org_id: str) -> Any:
        row = await read(session, org_id)
        await asyncio.sleep(0.02)
        return row

    monkeypatch.setattr(ledger, "_latest", slow)


async def test_twenty_concurrent_spends_never_overdraw(sessions, slow_reads) -> None:
    await make_org(sessions, "org-c", 30)
    cost = COST_PER_ACTION["export"]
    results = await spend_concurrently(sessions, "org-c", 20)

    spent = [r for r in results if isinstance(r, dict)]
    refused = [r for r in results if isinstance(r, PlainHttpError)]
    assert len(spent) == 30 // cost == 6
    assert len(refused) == 14
    for error in refused:
        assert error.status == 402
        assert error.body["message"] == f"insufficient credits: have 0, need {cost} for export"
    stored = await rows(sessions, "org-c")
    assert len(stored) == 1 + 6
    assert_consistent_chain(stored)
    assert stored[-1].balance_after == 0
    assert sorted(r["balanceAfter"] for r in spent) == [0, 5, 10, 15, 20, 25]


async def test_without_the_lock_the_same_race_overdraws(sessions, slow_reads, monkeypatch) -> None:
    """Shows the test above would catch a missing lock (so the lock is what makes it pass)."""

    async def no_lock(session: AsyncSession, key: str) -> None:
        return None

    monkeypatch.setattr(ledger, "advisory_xact_lock", no_lock)
    await make_org(sessions, "org-u", 30)
    results = await spend_concurrently(sessions, "org-u", 20)
    assert sum(isinstance(r, dict) for r in results) > 6  # more exports than credits paid for
    with pytest.raises(AssertionError):
        assert_consistent_chain(await rows(sessions, "org-u"))


async def test_orgs_do_not_wait_for_each_other(sessions) -> None:
    """The lock is per org: a transaction holding org A's lock does not block org B."""
    await make_org(sessions, "org-a", 30)
    await make_org(sessions, "org-b2", 30)
    async with sessions() as holder, holder.begin():
        await ledger.spend(holder, "org-a", "export", "x")  # holds org-a's lock until this block ends
        async with sessions() as other, other.begin():
            await asyncio.wait_for(ledger.spend(other, "org-b2", "export", "y"), timeout=5)


# --- audit events ---

CTX = RequestCtx(user_id="u-1", org_id="org-1", role="Owner", is_admin=False)


async def test_audit_events(sessions) -> None:
    async with sessions() as session, session.begin():
        await audit(session, CTX, "design.create", "Design", "d1")
        await audit(session, CTX, "design.null", "Design", "d2", None)
        await audit(
            session, CTX, "design.update", "Design", "d3", {"price": 45.0, "ratio": float("nan"), "n": [1, 2]}
        )
    async with sessions() as session:
        query = select(
            AuditEvent.action,
            AuditEvent.org_id,
            AuditEvent.actor_id,
            AuditEvent.entity_type,
            AuditEvent.entity_id,
            AuditEvent.data,
            text('"data" IS NULL'),
        ).order_by(AuditEvent.seq)
        stored = (await session.execute(query)).all()
    assert [tuple(row) for row in stored] == [
        # No data: SQL NULL. data=None: the JSON value null, as Prisma stores json(null).
        ("design.create", "org-1", "u-1", "Design", "d1", None, True),
        ("design.null", "org-1", "u-1", "Design", "d2", None, False),
        # JSON round trip, as JSON.parse(JSON.stringify(data)): 45.0 -> 45, NaN -> null.
        ("design.update", "org-1", "u-1", "Design", "d3", {"price": 45, "ratio": None, "n": [1, 2]}, False),
    ]
