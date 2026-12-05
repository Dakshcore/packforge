"""The print marketplace (marketplace.controller.ts): factories, matching, and RFQ -> quote ->
sample -> production order -> escrow.

    POST /factories                     Editor+  201  a factory signs itself up ("pending")
    GET  /factories                     Member   200  verified factories + the caller's own (admins: all)
    POST /admin/factories/:id/verify    Admin    200  registry lookup confirmed AND documents checked
    POST /match                         Member   200  score every verified factory against a job
    POST /rfqs                          Editor+  201  a request for quotes, pinned to a design version
    GET  /rfqs                          Member   200  the caller's RFQs, newest first
    GET  /rfqs/:id                      Member   200  buyer, or an org owning an invited factory
    POST /rfqs/:id/invite               Editor+  200  buyer invites verified factories
    POST /rfqs/:id/quotes               Editor+  201  an invited factory's org quotes
    POST /quotes/:id/award              Editor+  201  buyer awards; creates the production order
    POST /quotes/:id/sample             Editor+  201  buyer asks for a physical sample
    POST /samples/:id/ship              Editor+  200  factory ships the sample
    POST /samples/:id/deliver           Editor+  200  buyer confirms delivery
    GET  /orders/:id                    Member   200  buyer or factory org
    POST /orders/:id/escrow/fund        Editor+  200  buyer
    POST /orders/:id/milestones         Editor+  200  factory
    POST /orders/:id/escrow/release     Editor+  200  buyer

The state rules live in app/domain/marketplace; an illegal step comes back as
409 with the domain's message (`transition`). Escrow is only a status field:
no money moves.

Who may touch what. Every check of the TS code is kept, in its order:
- "Owns factory": the factory exists (404 "factory not found") and belongs to
  the caller's org (403 "this factory belongs to another org").
- A buyer route on someone else's RFQ, quote, sample or order answers 404, so
  other orgs cannot even learn that the id exists. Some of these 404s are
  shape A and some shape B with the same message (CONTRACT.md 5.7 says which).

Concurrency. Steps that read a row, decide, then write it take a Postgres
advisory lock first, as the TS code does: "rfq:<id>" (invite, quote, award),
"sample:<id>" (ship, deliver), "order:<id>" (escrow and milestones). Two
requests on the same entity then run one after the other, so for example an
RFQ can only be awarded once. Sample requests and factory sign-ups take no
lock in TS either; two at the same moment can hit a unique key, which is a
500 (PORTING_NOTES.md, prompt 0, note 7).

Responses are built by the to_* functions below in the TS key order (the
frontend does not care, but the bodies then match the TS API byte for byte).
"""

from collections.abc import Callable
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Request
from pydantic import Field
from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.auth import CurrentCtx, RequestCtx, require_admin, require_editor
from app.db.ids import utc_now_ms
from app.db.locks import advisory_xact_lock
from app.db.models import Factory as FactoryRow
from app.db.models import ProductionOrder as OrderRow
from app.db.models import Quote as QuoteRow
from app.db.models import Rfq as RfqRow
from app.db.models import SampleOrder as SampleRow
from app.db.session import get_session
from app.design_store import load_design, load_doc
from app.domain.collab import commission_inr
from app.domain.marketplace import (
    Award,
    Factory,
    ProductionOrder,
    Quote,
    QuoteDraft,
    Rfq,
    SampleOrder,
    admin_verify,
    advance_milestone,
    award_quote,
    deliver_sample,
    explain_match,
    fund_escrow,
    invite_factories,
    match_factories,
    release_escrow,
    request_sample,
    ship_sample,
    submit_quote,
    validate_registration,
)
from app.domain.marketplace.matching import MatchRequest
from app.domain.shared import DomainError
from app.domain.shared.js import js_clone, js_truthy
from app.errors import BodyHttpError, HttpError, PlainHttpError, must, transition
from app.schema import ApiModel
from app.services.registry import registry_lookup
from app.zod import ZBool, ZInt, ZNumber, ZStr, zstr

router = APIRouter()

Session = Annotated[AsyncSession, Depends(get_session)]

Process = Literal["offset", "digital", "flexo", "gravure", "screen", "corrugation"]
MilestoneName = Literal["artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched"]
NonEmpty = zstr(min_len=1)
Positive = Annotated[ZNumber, Field(gt=0)]
NonNegative = Annotated[ZNumber, Field(ge=0)]
PositiveInt = Annotated[ZInt, Field(gt=0)]


# --- request bodies (the zod schemas at the top of marketplace.controller.ts) ---
# Optional fields: missing means None, an explicit null is refused (zod's .optional()).


class LocationIn(ApiModel):
    lat: Annotated[ZNumber, Field(ge=-90, le=90)]
    lng: Annotated[ZNumber, Field(ge=-180, le=180)]
    city: NonEmpty  # type: ignore[valid-type]
    state: NonEmpty  # type: ignore[valid-type]


class SheetIn(ApiModel):
    w: Positive
    h: Positive


class OnboardIn(ApiModel):
    legal_name: NonEmpty  # type: ignore[valid-type]
    gstin: ZStr
    udyam_reg: ZStr
    location: LocationIn
    processes: Annotated[list[Process], Field(min_length=1)]
    substrates: Annotated[list[ZStr], Field(min_length=1)]
    max_sheet_size_mm: SheetIn
    min_qty: PositiveInt
    certifications: list[ZStr] = Field(default_factory=list)
    finishes: list[ZStr] = Field(default_factory=list)
    lead_time_days: PositiveInt
    capacity_per_month: PositiveInt
    dieline_families: Annotated[list[ZStr], Field(min_length=1)]
    description: ZStr = None  # type: ignore[assignment]


class VerifyIn(ApiModel):
    docs_checked: ZBool


class NearIn(ApiModel):
    lat: ZNumber
    lng: ZNumber
    radius_km: Positive


class MatchIn(ApiModel):
    process: Process
    substrate: NonEmpty  # type: ignore[valid-type]
    sheet_w: Positive
    sheet_h: Positive
    qty: PositiveInt
    finishes: list[ZStr] = Field(default_factory=list)
    certifications_required: list[ZStr] = Field(default_factory=list)
    dieline_family: NonEmpty  # type: ignore[valid-type]
    near: NearIn = None  # type: ignore[assignment]


class RfqIn(ApiModel):
    design_id: NonEmpty  # type: ignore[valid-type]
    design_version_hash: ZStr = None  # type: ignore[assignment]
    qty: PositiveInt
    target_unit_price_inr: Positive = None  # type: ignore[assignment]
    deadline_iso: NonEmpty  # type: ignore[valid-type]
    questions: list[ZStr] = Field(default_factory=list)


class InviteIn(ApiModel):
    # The list itself may be empty; the domain then refuses it (409).
    factory_ids: list[NonEmpty]  # type: ignore[valid-type]


class QuoteIn(ApiModel):
    factory_id: NonEmpty  # type: ignore[valid-type]
    unit_price_inr: ZNumber  # only the domain checks it (> 0)
    tooling_cost_inr: NonNegative
    lead_time_days: PositiveInt
    sample_cost_inr: NonNegative
    terms: ZStr = ""


class SampleIn(ApiModel):
    address: ZStr


class ShipIn(ApiModel):
    tracking_code: NonEmpty  # type: ignore[valid-type]


class MilestoneIn(ApiModel):
    milestone: MilestoneName


# --- database rows -> the domain objects the API returns (toFactory, toRfq, ... in TS) ---


def to_factory(r: FactoryRow) -> Factory:
    """The Factory object: location and sheet size nested; orgId and verification columns left out.

    `description` only when it is a non-empty string (`...(r.description ? {...} : {})`).
    """
    f: dict[str, Any] = {
        "id": r.id,
        "legalName": r.legal_name,
        "gstin": r.gstin,
        "udyamReg": r.udyam_reg,
        "location": {"lat": r.lat, "lng": r.lng, "city": r.city, "state": r.state},
        "processes": r.processes,
        "substrates": r.substrates,
        "maxSheetSizeMm": {"w": r.max_sheet_w, "h": r.max_sheet_h},
        "minQty": r.min_qty,
        "certifications": r.certifications,
        "finishes": r.finishes,
        "leadTimeDays": r.lead_time_days,
        "rating": r.rating,
        "capacityPerMonth": r.capacity_per_month,
        "dielineFamilies": r.dieline_families,
        "onboardingSource": r.onboarding_source,
        "status": r.status,
    }
    if js_truthy(r.description):
        f["description"] = r.description
    return f  # type: ignore[return-value]


def to_rfq(r: RfqRow) -> Rfq:
    """The Rfq object. `targetUnitPriceInr` comes last, and only when it is not null."""
    rfq: dict[str, Any] = {
        "id": r.id,
        "designVersionHash": r.design_version_hash,
        "qty": r.qty,
        "deadlineIso": r.deadline_iso,
        "questions": r.questions,
        "invitedFactoryIds": r.invited_factory_ids,
        "status": r.status,
    }
    if r.target_unit_price_inr is not None:
        rfq["targetUnitPriceInr"] = r.target_unit_price_inr
    return rfq  # type: ignore[return-value]


def to_quote(r: QuoteRow) -> Quote:
    return {
        "id": r.id,
        "rfqId": r.rfq_id,
        "factoryId": r.factory_id,
        "unitPriceInr": r.unit_price_inr,
        "toolingCostInr": r.tooling_cost_inr,
        "leadTimeDays": r.lead_time_days,
        "sampleCostInr": r.sample_cost_inr,
        "terms": r.terms,
        "status": r.status,  # type: ignore[typeddict-item]
    }


def to_order(r: OrderRow) -> ProductionOrder:
    """The Order object. No factoryId or commissionInr: GET /orders/:id and the award add those."""
    return {
        "id": r.id,
        "quoteId": r.quote_id,
        "designVersionHash": r.design_version_hash,
        "qty": r.qty,
        "escrowStatus": r.escrow_status,  # type: ignore[typeddict-item]
        "milestonesCompleted": r.milestones_completed,  # type: ignore[typeddict-item]
    }


def to_sample(r: SampleRow) -> SampleOrder:
    """The Sample object. `trackingCode` comes last, and only when it is a non-empty string."""
    s: dict[str, Any] = {"id": r.id, "quoteId": r.quote_id, "address": r.address, "status": r.status}
    if js_truthy(r.tracking_code):
        s["trackingCode"] = r.tracking_code
    return s  # type: ignore[return-value]


# --- small database helpers ---


async def _first[M](session: AsyncSession, model: type[M], *where: Any) -> M | None:
    """The first row matching `where`, or None (Prisma's findFirst / findUnique)."""
    return (await session.execute(select(model).where(*where).limit(1))).scalars().first()


async def _update[M](session: AsyncSession, model: type[M], row_id: str, values: dict[Any, Any]) -> M:
    """Prisma's `update({where: {id}, data})`: change one row and return it as it now is.

    A row that no longer exists is an error (500), as in Prisma.
    """
    statement = (
        update(model)
        .where(model.id == row_id)  # type: ignore[attr-defined]
        .values(values)
        .returning(model)
        .execution_options(populate_existing=True)
    )
    return (await session.execute(statement)).scalars().one()


async def owns_factory(session: AsyncSession, ctx: RequestCtx, factory_id: str) -> FactoryRow:
    """The factory, if the caller's org owns it. Missing: 404 (shape A). Another org's: 403."""
    factory = must(await session.get(FactoryRow, factory_id), "factory")
    if factory.org_id != ctx.org_id:
        raise HttpError(403, "this factory belongs to another org")
    return factory


# --- factories ---


@router.post("/factories", status_code=201)
async def onboard(body: OnboardIn, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """A factory signs itself up. Format checks only; it stays "pending" until an admin verifies it.

    Errors: 400; 403; 422 {"message": "registration format invalid", "issues": [...]};
    409 (shape B) "a factory with this GSTIN is already registered".
    """
    require_editor(ctx)
    errs = validate_registration({"gstin": body.gstin, "udyamReg": body.udyam_reg})
    if len(errs) > 0:
        raise BodyHttpError(422, {"message": "registration format invalid", "issues": errs})
    if await _first(session, FactoryRow, FactoryRow.gstin == body.gstin) is not None:
        raise PlainHttpError(409, "a factory with this GSTIN is already registered")
    row = FactoryRow(
        org_id=ctx.org_id,
        legal_name=body.legal_name,
        gstin=body.gstin,
        udyam_reg=body.udyam_reg,
        lat=body.location.lat,
        lng=body.location.lng,
        city=body.location.city,
        state=body.location.state,
        processes=body.processes,
        substrates=body.substrates,
        max_sheet_w=body.max_sheet_size_mm.w,
        max_sheet_h=body.max_sheet_size_mm.h,
        min_qty=body.min_qty,
        certifications=body.certifications,
        finishes=body.finishes,
        lead_time_days=body.lead_time_days,
        capacity_per_month=body.capacity_per_month,
        dieline_families=body.dieline_families,
        onboarding_source="self",
        description=body.description,
    )
    session.add(row)
    await session.commit()
    return to_factory(row)  # type: ignore[return-value]


@router.get("/factories")
async def list_factories(ctx: CurrentCtx, session: Session) -> list[dict[str, Any]]:
    """Oldest first. Admins see every factory; others see verified ones plus their own org's."""
    query = select(FactoryRow).order_by(FactoryRow.created_at.asc())
    if not ctx.is_admin:
        query = query.where((FactoryRow.status == "verified") | (FactoryRow.org_id == ctx.org_id))
    return [to_factory(row) for row in (await session.execute(query)).scalars()]  # type: ignore[misc]


@router.post("/admin/factories/{factory_id}/verify", status_code=200)
async def verify(
    factory_id: str, body: VerifyIn, ctx: CurrentCtx, session: Session, request: Request
) -> dict[str, Any]:
    """Platform admin action. BOTH gates must hold (B8): a confirmed registry lookup and the document check.

    Errors: 400; 403 "platform admin only"; 404 "factory not found";
    503 {"message": "cannot verify: <detail>", "registryLookup": ...} when no
    lookup ran (the default: no live lookup exists yet); 409 {..."registry
    mismatch"...}; 409 "admin must complete document check first" or
    "cannot verify: <format errors>".
    The audit row goes to the admin's org, not the factory's (PORTING_NOTES.md, prompt 0, note 4).
    """
    require_admin(ctx)
    row = must(await session.get(FactoryRow, factory_id), "factory")
    result = await registry_lookup(request.app.state.settings).lookup(row)
    if result["state"] == "NOT_RUN":
        raise BodyHttpError(503, {"message": "cannot verify: " + result["detail"], "registryLookup": result})
    if result["state"] == "MISMATCH":
        raise BodyHttpError(409, {"message": "cannot verify: registry mismatch", "registryLookup": result})
    verified = transition(lambda: admin_verify(to_factory(row), ctx.user_id, body.docs_checked))
    # The reads above opened a transaction implicitly (SQLAlchemy always does);
    # end it so the writes below get their own, like Prisma's $transaction.
    await session.commit()
    async with session.begin():
        saved = await _update(
            session, FactoryRow, factory_id,
            {
                FactoryRow.status: verified["status"],
                FactoryRow.registry_lookup: js_clone(result),
                FactoryRow.verified_by_admin_id: ctx.user_id,
                FactoryRow.verified_at: utc_now_ms(),
            },
        )  # fmt: skip
        await audit(session, ctx, "factory.verify", "Factory", factory_id, {"registryLookup": result})
    return {"factory": to_factory(saved), "registryLookup": result}


@router.post("/match", status_code=200)
async def match(body: MatchIn, ctx: CurrentCtx, session: Session) -> list[dict[str, Any]]:
    """Score every verified factory against the job, best first, each with a one-line explanation.

    Any signed-in member may ask, and every verified factory is considered,
    whatever org it belongs to (no org scoping, as in TS). Ineligible factories
    are returned too (`eligible: false`); the web page filters them. A NaN
    score (only from Infinity coordinates) is written as null.
    """
    # findMany without orderBy: the database's own order, as in TS.
    rows = (await session.execute(select(FactoryRow).where(FactoryRow.status == "verified"))).scalars()
    request: MatchRequest = {
        "process": body.process,
        "substrate": body.substrate,
        "sheetW": body.sheet_w,
        "sheetH": body.sheet_h,
        "qty": body.qty,
        "finishes": body.finishes,
        "certificationsRequired": body.certifications_required,
        "dielineFamily": body.dieline_family,
    }
    if body.near is not None:
        request["near"] = {"lat": body.near.lat, "lng": body.near.lng, "radiusKm": body.near.radius_km}
    results = match_factories(request, [to_factory(row) for row in rows])
    return [{**m, "explanation": explain_match(m)} for m in results]


# --- RFQs and quotes ---


@router.post("/rfqs", status_code=201)
async def create_rfq(body: RfqIn, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """An RFQ for one of the caller's designs, pinned to a version (default: the head, "Law #7").

    Errors: 400; 403; 404 "design not found" (missing or another org's); 404 "design version not found".
    """
    require_editor(ctx)
    design = await load_design(session, ctx, body.design_id)
    version_hash = design.head_version_hash if body.design_version_hash is None else body.design_version_hash
    await load_doc(session, design.id, version_hash)
    row = RfqRow(
        org_id=ctx.org_id,
        design_id=design.id,
        design_version_hash=version_hash,
        qty=body.qty,
        target_unit_price_inr=body.target_unit_price_inr,
        deadline_iso=body.deadline_iso,
        questions=body.questions,
    )
    session.add(row)
    await session.commit()
    return to_rfq(row)  # type: ignore[return-value]


@router.get("/rfqs")
async def list_rfqs(ctx: CurrentCtx, session: Session) -> list[dict[str, Any]]:
    """The caller org's RFQs, newest first."""
    query = select(RfqRow).where(RfqRow.org_id == ctx.org_id).order_by(RfqRow.created_at.desc())
    return [to_rfq(row) for row in (await session.execute(query)).scalars()]  # type: ignore[misc]


@router.get("/rfqs/{rfq_id}")
async def get_rfq(rfq_id: str, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The RFQ with its quotes. The buyer sees every quote; a factory org sees only its own factories'.

    Missing: 404 shape A "rfq not found". Exists but the caller is neither the
    buyer nor the owner of an invited factory: 404 shape B, same message.
    """
    row = must(await session.get(RfqRow, rfq_id), "rfq")
    # include: {quotes: true} without an order: the database's own order, as in TS.
    quotes = (await session.execute(select(QuoteRow).where(QuoteRow.rfq_id == rfq_id))).scalars().all()
    mine = (
        await session.execute(
            select(FactoryRow.id).where(
                FactoryRow.org_id == ctx.org_id, FactoryRow.id.in_(row.invited_factory_ids or [])
            )
        )
    ).scalars().all()  # fmt: skip
    if row.org_id != ctx.org_id and len(mine) == 0:
        raise PlainHttpError(404, "rfq not found")
    own = set(mine)
    visible = [to_quote(q) for q in quotes if row.org_id == ctx.org_id or q.factory_id in own]
    return {**to_rfq(row), "quotes": visible}


@router.post("/rfqs/{rfq_id}/invite", status_code=200)
async def invite(rfq_id: str, body: InviteIn, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The buyer invites verified factories. Under the lock "rfq:<id>".

    Errors: 400; 403; 404 "rfq not found" (missing or another org's);
    422 (shape B) "not verified factories: <ids>"; 409 "invite at least one
    factory" / "cannot invite from status <status>".
    """
    require_editor(ctx)
    async with session.begin():
        await advisory_xact_lock(session, "rfq:" + rfq_id)
        row = must(await _first(session, RfqRow, RfqRow.id == rfq_id, RfqRow.org_id == ctx.org_id), "rfq")
        found = set(
            (
                await session.execute(
                    select(FactoryRow.id).where(
                        FactoryRow.id.in_(body.factory_ids), FactoryRow.status == "verified"
                    )
                )
            ).scalars()
        )
        # Every id in the request that is not a verified factory, repeats included.
        missing = [f for f in body.factory_ids if f not in found]
        if len(missing) > 0:
            raise PlainHttpError(422, "not verified factories: " + ", ".join(missing))
        nxt = transition(lambda: invite_factories(to_rfq(row), body.factory_ids))
        saved = await _update(
            session, RfqRow, rfq_id,
            {RfqRow.invited_factory_ids: nxt["invitedFactoryIds"], RfqRow.status: nxt["status"]},
        )  # fmt: skip
        return to_rfq(saved)  # type: ignore[return-value]


@router.post("/rfqs/{rfq_id}/quotes", status_code=201)
async def submit(rfq_id: str, body: QuoteIn, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """A quote from the org that owns an invited factory. Under the lock "rfq:<id>".

    Errors: 400; 403; 404 "rfq not found" (any org's RFQ can be found here);
    404 "factory not found" / 403 "this factory belongs to another org";
    409 (shape B) "this factory already quoted on the rfq"; 409 "rfq not open
    for quotes" / "factory was not invited" / "unit price must be positive".
    """
    require_editor(ctx)
    async with session.begin():
        await advisory_xact_lock(session, "rfq:" + rfq_id)
        row = must(await session.get(RfqRow, rfq_id), "rfq")
        await owns_factory(session, ctx, body.factory_id)
        existing = await _first(
            session, QuoteRow, QuoteRow.rfq_id == rfq_id, QuoteRow.factory_id == body.factory_id
        )
        if existing is not None:
            raise PlainHttpError(409, "this factory already quoted on the rfq")
        draft: QuoteDraft = {
            "id": "new",
            "rfqId": rfq_id,
            "factoryId": body.factory_id,
            "unitPriceInr": body.unit_price_inr,
            "toolingCostInr": body.tooling_cost_inr,
            "leadTimeDays": body.lead_time_days,
            "sampleCostInr": body.sample_cost_inr,
            "terms": body.terms,
        }
        q = transition(lambda: submit_quote(to_rfq(row), draft))
        saved = QuoteRow(
            rfq_id=rfq_id,
            factory_id=q["factoryId"],
            unit_price_inr=q["unitPriceInr"],
            tooling_cost_inr=q["toolingCostInr"],
            lead_time_days=q["leadTimeDays"],
            sample_cost_inr=q["sampleCostInr"],
            terms=q["terms"],
            status=q["status"],
        )
        session.add(saved)
        await session.flush()
        await session.execute(
            update(RfqRow).where(RfqRow.id == rfq_id).values({RfqRow.status: "quoting"})
            .execution_options(synchronize_session=False)
        )  # fmt: skip
        return to_quote(saved)  # type: ignore[return-value]


@router.post("/quotes/{quote_id}/award", status_code=201)
async def award(quote_id: str, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The buyer awards a quote: the RFQ becomes "awarded" and a production order is created.

    The order pins the RFQ's design version. The other submitted quotes are
    rejected. The commission (5% of unit price x quantity, rounded to the
    paisa) is recorded on the order and owed by the factory.

    Errors, in one transaction: 403; 404 "quote not found"; then the lock
    "rfq:<rfqId>"; 404 "quote not found" when the RFQ is not the caller's;
    409 "rfq already <status>" (awarded or closed); 409 "only submitted quotes
    can be awarded" / "quote from uninvited factory".
    """
    require_editor(ctx)
    async with session.begin():
        q0 = must(await session.get(QuoteRow, quote_id), "quote")
        await advisory_xact_lock(session, "rfq:" + q0.rfq_id)
        rfq_row = must(
            await _first(session, RfqRow, RfqRow.id == q0.rfq_id, RfqRow.org_id == ctx.org_id), "quote"
        )
        # Read again under the lock: another award may have changed it meanwhile.
        # populate_existing: refresh the copy the session already holds from q0.
        quote_row = must(await session.get(QuoteRow, quote_id, populate_existing=True), "quote")

        def decide() -> Award:
            # The domain's award_quote does not look at the RFQ's status, so the
            # route does, with a message of its own (PORTING_NOTES.md, 4b oddity 10).
            if rfq_row.status in ("awarded", "closed"):
                raise DomainError("rfq already " + rfq_row.status)
            return award_quote(to_rfq(rfq_row), to_quote(quote_row))

        decided = transition(decide)
        rfq, order = decided["rfq"], decided["order"]
        await session.execute(
            update(RfqRow).where(RfqRow.id == rfq_row.id).values({RfqRow.status: rfq["status"]})
            .execution_options(synchronize_session=False)
        )  # fmt: skip
        await session.execute(
            update(QuoteRow)
            .where(QuoteRow.rfq_id == rfq_row.id, QuoteRow.status == "submitted", QuoteRow.id != quote_id)
            .values({QuoteRow.status: "rejected"})
            .execution_options(synchronize_session=False)
        )
        await session.execute(
            update(QuoteRow).where(QuoteRow.id == quote_id).values({QuoteRow.status: "accepted"})
            .execution_options(synchronize_session=False)
        )  # fmt: skip
        commission = commission_inr(quote_row.unit_price_inr, order["qty"])
        saved = OrderRow(
            quote_id=quote_id,
            org_id=ctx.org_id,
            factory_id=quote_row.factory_id,
            design_version_hash=order["designVersionHash"],
            qty=order["qty"],
            escrow_status=order["escrowStatus"],
            milestones_completed=[],
            commission_inr=commission,
        )
        session.add(saved)
        await session.flush()
        award_data = {
            "quoteId": quote_id,
            "designVersionHash": order["designVersionHash"],
            "commissionInr": commission,
        }
        await audit(session, ctx, "quote.award", "ProductionOrder", saved.id, award_data)
        return {
            "rfq": {**rfq, "id": rfq_row.id},
            "order": {**to_order(saved), "commissionInr": commission},
        }


@router.post("/quotes/{quote_id}/sample", status_code=201)
async def sample(quote_id: str, body: SampleIn, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The buyer asks the quoting factory for a physical sample. No lock, no transaction (as in TS).

    Errors: 400; 403; 404 shape A "quote not found" (missing); 404 shape B
    "quote not found" (the RFQ is another org's); 409 (shape B) "sample
    already requested for this quote"; 409 "samples only against submitted
    quotes" / "delivery address required".
    """
    require_editor(ctx)
    q = must(await session.get(QuoteRow, quote_id), "quote")
    # include: {rfq: true}. The foreign key Quote -> Rfq guarantees the RFQ exists.
    rfq = await session.get(RfqRow, q.rfq_id)
    if rfq is None or rfq.org_id != ctx.org_id:
        raise PlainHttpError(404, "quote not found")
    if await _first(session, SampleRow, SampleRow.quote_id == quote_id) is not None:
        raise PlainHttpError(409, "sample already requested for this quote")
    s = transition(lambda: request_sample(to_quote(q), body.address))
    row = SampleRow(quote_id=quote_id, address=s["address"], status=s["status"])
    session.add(row)
    await session.commit()
    return to_sample(row)  # type: ignore[return-value]


@router.post("/samples/{sample_id}/ship", status_code=200)
async def ship(sample_id: str, body: ShipIn, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The factory marks the sample shipped. Under the lock "sample:<id>".

    Errors: 400; 403; 404 "sample not found"; 404 "quote not found";
    404 "factory not found" / 403 "this factory belongs to another org";
    409 "sample not awaiting shipment".
    """
    require_editor(ctx)
    async with session.begin():
        await advisory_xact_lock(session, "sample:" + sample_id)
        row = must(await session.get(SampleRow, sample_id), "sample")
        q = must(await session.get(QuoteRow, row.quote_id), "quote")
        await owns_factory(session, ctx, q.factory_id)
        nxt = transition(lambda: ship_sample(to_sample(row), body.tracking_code))
        saved = await _update(
            session, SampleRow, sample_id,
            {SampleRow.status: nxt["status"], SampleRow.tracking_code: body.tracking_code},
        )  # fmt: skip
        return to_sample(saved)  # type: ignore[return-value]


@router.post("/samples/{sample_id}/deliver", status_code=200)
async def deliver(sample_id: str, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The buyer confirms the sample arrived. Under the lock "sample:<id>".

    Errors: 403; 404 "sample not found"; 404 "quote not found"; 404 shape B
    "sample not found" (the RFQ is another org's); 409 "sample not in transit".
    """
    require_editor(ctx)
    async with session.begin():
        await advisory_xact_lock(session, "sample:" + sample_id)
        row = must(await session.get(SampleRow, sample_id), "sample")
        q = must(await session.get(QuoteRow, row.quote_id), "quote")
        rfq = await session.get(RfqRow, q.rfq_id)
        if rfq is None or rfq.org_id != ctx.org_id:
            raise PlainHttpError(404, "sample not found")
        nxt = transition(lambda: deliver_sample(to_sample(row)))
        saved = await _update(session, SampleRow, sample_id, {SampleRow.status: nxt["status"]})
        return to_sample(saved)  # type: ignore[return-value]


# --- production orders ---


@router.get("/orders/{order_id}")
async def get_order(order_id: str, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The order, plus factoryId and commissionInr. Visible to the buyer org and the factory's org.

    Missing: 404 shape A "order not found"; neither org: 404 shape B, same message.
    """
    row = must(await session.get(OrderRow, order_id), "order")
    factory = await session.get(FactoryRow, row.factory_id)
    if row.org_id != ctx.org_id and (factory is None or factory.org_id != ctx.org_id):
        raise PlainHttpError(404, "order not found")
    return {**to_order(row), "factoryId": row.factory_id, "commissionInr": row.commission_inr}


async def _change(
    ctx: RequestCtx,
    session: AsyncSession,
    order_id: str,
    side: Literal["buyer", "factory"],
    action: str,
    step: Callable[[ProductionOrder], ProductionOrder],
) -> dict[str, Any]:
    """Apply one escrow or milestone step to an order, under the lock "order:<id>".

    The lock makes concurrent requests queue, so none can skip a state.
    `side` says who may do it: "buyer" (the order's org; others get 404 shape
    B "order not found") or "factory" (owns the order's factory).
    Audited as `action` with {escrowStatus, milestones}.
    """
    require_editor(ctx)
    async with session.begin():
        await advisory_xact_lock(session, "order:" + order_id)
        row = must(await session.get(OrderRow, order_id), "order")
        if side == "buyer":
            if row.org_id != ctx.org_id:
                raise PlainHttpError(404, "order not found")
        else:
            await owns_factory(session, ctx, row.factory_id)
        nxt = transition(lambda: step(to_order(row)))
        changes = {
            OrderRow.escrow_status: nxt["escrowStatus"],
            OrderRow.milestones_completed: nxt["milestonesCompleted"],
        }
        saved = await _update(session, OrderRow, order_id, changes)
        await audit(
            session, ctx, action, "ProductionOrder", order_id,
            {"escrowStatus": nxt["escrowStatus"], "milestones": nxt["milestonesCompleted"]},
        )  # fmt: skip
        return to_order(saved)  # type: ignore[return-value]


@router.post("/orders/{order_id}/escrow/fund", status_code=200)
async def fund(order_id: str, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The buyer marks escrow funded (a status only: no payment gateway). 409 "escrow already <status>"."""
    return await _change(ctx, session, order_id, "buyer", "order.escrow.fund", fund_escrow)


@router.post("/orders/{order_id}/milestones", status_code=200)
async def milestone(order_id: str, body: MilestoneIn, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The factory completes the next milestone, in order. Escrow is not checked (4b oddity 11).

    409 "milestone already completed" / "milestones must follow order; next is <milestone>".
    """
    return await _change(
        ctx, session, order_id, "factory", "order.milestone", lambda o: advance_milestone(o, body.milestone)
    )


@router.post("/orders/{order_id}/escrow/release", status_code=200)
async def release(order_id: str, ctx: CurrentCtx, session: Session) -> dict[str, Any]:
    """The buyer releases escrow after dispatch. 409 "escrow not funded" / "release only after dispatch"."""
    return await _change(ctx, session, order_id, "buyer", "order.escrow.release", release_escrow)
