"""The credit ledger in the database (spend / grant / balance in apps/api/src/common.ts).

Credits are prepaid. Each org has an append-only list of LedgerEntry rows; its
balance is the `balanceAfter` of its newest row. The arithmetic and the "not
enough credits" rule live in app/domain/collab/billing.py; this module adds
the database part.

Why the lock: two requests from one org that both read the newest row
before either writes would each compute a balance from the same starting
point, and the second would overwrite the first one's effect (or spend credits
that are already gone). `append` takes a per-org advisory lock first, so for
one org the read-compute-insert steps run one at a time; they wait at the lock,
not in the domain code. The lock is held until the caller's transaction
commits, so the caller must commit (or roll back) promptly.

Use them inside the route's transaction, together with the work being paid
for: if that work fails and the transaction rolls back, the charge goes too.
"""

from collections.abc import Callable
from typing import Literal

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.db.locks import advisory_xact_lock
from app.db.models import LedgerEntry as LedgerRow
from app.domain.collab import COST_PER_ACTION, LedgerEntry, grant_credits, spend_credits
from app.domain.shared.js import js_number_to_string, js_truthy
from app.errors import PlainHttpError, invalid

SpendReason = Literal["generation", "render", "export"]
GrantReason = Literal["subscription_grant", "purchase"]

# The collab functions want an id for the new entry. The TS code passes the
# placeholder "new" and lets the database row get its own id (a cuid); the
# returned entry is read back from the row, so the placeholder is never seen.
_PLACEHOLDER_ID = "new"


def to_entry(row: LedgerRow) -> LedgerEntry:
    """A database row as the collab package's LedgerEntry. `refId` only when it is set and not empty."""
    entry: LedgerEntry = {
        "id": row.id, "orgId": row.org_id, "reason": row.reason,  # type: ignore[typeddict-item]
        "debit": row.debit, "credit": row.credit, "balanceAfter": row.balance_after,
    }  # fmt: skip
    if js_truthy(row.ref_id):
        entry["refId"] = row.ref_id  # type: ignore[typeddict-item]
    return entry


async def _latest(session: AsyncSession, org_id: str) -> LedgerRow | None:
    query = select(LedgerRow).where(LedgerRow.org_id == org_id).order_by(LedgerRow.seq.desc()).limit(1)
    return (await session.execute(query)).scalar_one_or_none()


async def append(
    session: AsyncSession, org_id: str, compute: Callable[[list[LedgerEntry]], list[LedgerEntry]]
) -> LedgerEntry:
    """Lock the org's ledger, let `compute` add an entry after the newest one, and insert it."""
    await advisory_xact_lock(session, org_id)
    last = await _latest(session, org_id)
    new = compute([to_entry(last)] if last else [])[-1]
    row = LedgerRow(
        org_id=org_id,
        reason=new["reason"],
        debit=new["debit"],
        credit=new["credit"],
        balance_after=new["balanceAfter"],
        ref_id=new.get("refId"),  # `next.refId ?? null`: an empty string is stored as ""
    )
    session.add(row)
    await session.flush()  # sends the INSERT now, so the row has its id and seq
    return to_entry(row)


async def spend(session: AsyncSession, org_id: str, reason: SpendReason, ref_id: str) -> LedgerEntry:
    """Charge the action's price (COST_PER_ACTION). Not enough credits: 402 (shape B) with the reason."""

    def compute(history: list[LedgerEntry]) -> list[LedgerEntry]:
        try:
            return spend_credits(history, org_id, reason, ref_id, _PLACEHOLDER_ID)
        except Exception as exc:
            # `catch (e) { throw new HttpException(msg(e), 402) }`: every failure,
            # as shape B (not shape A). In practice the only one is DomainError
            # "insufficient credits: have X, need Y for <reason>".
            raise PlainHttpError(402, str(exc)) from exc

    return await append(session, org_id, compute)


async def grant(
    session: AsyncSession, org_id: str, reason: GrantReason, amount: int, ref_id: str | None = None
) -> LedgerEntry:
    """Add credits. A non-positive amount: 422 "grant must be positive"."""

    def compute(history: list[LedgerEntry]) -> list[LedgerEntry]:
        return invalid(lambda: grant_credits(history, org_id, reason, amount, _PLACEHOLDER_ID, ref_id))

    return await append(session, org_id, compute)


async def balance(session: AsyncSession, org_id: str) -> int:
    """The org's credits now: the newest row's balanceAfter, or 0 with no rows. Takes no lock."""
    last = await _latest(session, org_id)
    return last.balance_after if last else 0


async def can_pay(session: AsyncSession, org_id: str, action: SpendReason) -> None:
    """Refuse paid work up front when the org cannot pay: 402 (shape B), before anything runs.

    canPay in apps/api/src/jobs.controller.ts. It takes no lock, so it can pass
    and the real spend (which re-checks under the lock) can still refuse.
    """
    have, need = await balance(session, org_id), COST_PER_ACTION[action]
    if have < need:
        raise PlainHttpError(
            402,
            "insufficient credits: have "
            + js_number_to_string(have)
            + ", need "
            + js_number_to_string(need)
            + " for "
            + action,
        )
