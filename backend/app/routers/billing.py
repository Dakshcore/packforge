"""Billing routes (apps/api/src/billing.controller.ts): who am I, credits, the ledger,
admin credit grants, the funnel and the audit log, all for the caller's org.

CONTRACT.md section 5.2 lists each route; the numbers below are its numbers.
Payments themselves (checkout, Stripe and Razorpay webhooks) are in
payments.controller.ts, ported separately.
"""

from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends
from pydantic import Field
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app import ledger
from app.audit import audit
from app.auth import CurrentCtx, RequestCtx, require_admin
from app.db.models import AuditEvent, Design, Export, LedgerEntry, Org, ProductionOrder, Project, Quote, Rfq
from app.db.session import get_session
from app.domain.collab import COST_PER_ACTION, CREDIT_PACKS, PLANS, conversion_rates
from app.errors import must
from app.routers.support import transaction
from app.schema import ApiModel, iso_ms
from app.zod import ZInt

router = APIRouter()

Session = Annotated[AsyncSession, Depends(get_session)]


class GrantIn(ApiModel):
    """`grantReq`: an integer amount from 1 to 1,000,000 and a reason (default "purchase")."""

    amount: Annotated[ZInt, Field(gt=0, le=1_000_000)]
    reason: Literal["subscription_grant", "purchase"] = "purchase"


@router.get("/me")
async def me(ctx: CurrentCtx) -> RequestCtx:
    """11. The caller as the API sees them: {userId, orgId, role, isAdmin}. The web app reads the role."""
    return ctx


@router.get("/billing")
async def summary(ctx: CurrentCtx, session: Session) -> Any:
    """12. The org's plan, credit balance, credit prices and the credit packs on sale."""
    org = must(await session.get(Org, ctx.org_id), "org")
    return {
        "orgId": org.id,
        "planCode": org.plan_code,
        # `PLANS[org.planCode] ?? null`. Plan codes only ever come from PLANS
        # itself, so the JavaScript inherited-name case (PORTING_NOTES.md,
        # prompt 4a, oddity 1) cannot reach this lookup; see prompt 7's notes.
        "plan": PLANS.get(org.plan_code),
        "subscriptionProvider": org.subscription_provider,
        "credits": await ledger.balance(session, ctx.org_id),
        "creditCostPerAction": COST_PER_ACTION,
        "creditPacks": list(CREDIT_PACKS.values()),
    }


@router.get("/billing/ledger")
async def ledger_entries(ctx: CurrentCtx, session: Session) -> Any:
    """13. The org's ledger, oldest first. `refId` is null when there is none."""
    query = select(LedgerEntry).where(LedgerEntry.org_id == ctx.org_id).order_by(LedgerEntry.seq.asc())
    rows = (await session.execute(query)).scalars().all()
    return [
        {
            "id": row.id,
            "reason": row.reason,
            "debit": row.debit,
            "credit": row.credit,
            "balanceAfter": row.balance_after,
            "refId": row.ref_id,
            "createdAt": iso_ms(row.created_at),
        }
        for row in rows
    ]


@router.post("/admin/orgs/{org_id}/credits", status_code=200)
async def grant(ctx: CurrentCtx, org_id: str, body: GrantIn, session: Session) -> Any:
    """14. Platform admins only: add credits to any org. Returns {orgId, credits} (the new balance).

    The audit row is written under the **admin's** org (ctx), not the target's,
    so the target org never sees the grant in GET /audit. Kept as in TS
    (PORTING_NOTES.md, prompt 0, note 4).
    """
    require_admin(ctx)
    # The org check runs before the transaction, as in TS.
    must(await session.get(Org, org_id), "org")
    async with transaction(session):
        entry = await ledger.grant(session, org_id, body.reason, body.amount)
        await audit(
            session, ctx, "credits.grant", "Org", org_id, {"amount": body.amount, "reason": body.reason}
        )
    return {"orgId": org_id, "credits": entry["balanceAfter"]}


@router.get("/analytics/funnel")
async def funnel(ctx: CurrentCtx, session: Session) -> Any:
    """15. How many projects, designs, exports, RFQs, quotes and orders the org has, and the conversion
    from each stage to the next (a percentage with one decimal, 0 when the stage before is empty)."""

    async def count(model: type, *where: Any) -> int:
        return (await session.execute(select(func.count()).select_from(model).where(*where))).scalar_one()

    counts = {
        "projects": await count(Project, Project.org_id == ctx.org_id),
        "designs": await count(Design, Design.org_id == ctx.org_id),
        "exports": await count(Export, Export.org_id == ctx.org_id),
        "rfqs": await count(Rfq, Rfq.org_id == ctx.org_id),
        # Quotes have no orgId: count the quotes on the org's RFQs (not those its factories made).
        "quotes": await count(
            Quote.__table__.join(Rfq.__table__, Quote.rfq_id == Rfq.id), Rfq.org_id == ctx.org_id
        ),
        "orders": await count(ProductionOrder, ProductionOrder.org_id == ctx.org_id),
    }
    return {"counts": counts, "conversion": conversion_rates(counts)}  # type: ignore[arg-type]


@router.get("/audit")
async def audit_log(ctx: CurrentCtx, session: Session) -> Any:
    """16. The org's newest 200 audit events, newest first, as raw rows."""
    query = (
        select(AuditEvent).where(AuditEvent.org_id == ctx.org_id).order_by(AuditEvent.seq.desc()).limit(200)
    )
    return [row.to_row() for row in (await session.execute(query)).scalars().all()]
