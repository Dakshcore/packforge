"""Postgres advisory locks, used to make "read, then write" steps safe under concurrency.

The TS API runs `SELECT pg_advisory_xact_lock(hashtext(<key>))` at the start
of a transaction step that must not interleave with another one for the same
key (the credit ledger per org, first sight of an org). The lock is released
when the session's transaction commits or rolls back. A SQLAlchemy session is
always inside a transaction (it starts one with its first statement), so the
lock lasts until the caller commits: keep the work it protects in the same
session, before that commit.

`hashtext` squeezes the key into a 32-bit number, so two different keys can
share a lock now and then. That only makes them wait for each other; it is
what the TS API does too.
"""

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession

_LOCK = text("SELECT pg_advisory_xact_lock(hashtext(:key))")


async def advisory_xact_lock(session: AsyncSession, key: str) -> None:
    """Wait for the transaction-scoped lock named `key`; held until the transaction ends."""
    await session.execute(_LOCK, {"key": key})
