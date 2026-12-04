"""The 18 database tables, as SQLAlchemy models.

Both APIs use one database during the switch-over, so these models describe the
tables exactly as Prisma created them (apps/api/prisma/migrations). A test
(tests/test_db_schema.py) compares them with a database built from Prisma's SQL
and fails on any difference.

Naming: tables and columns keep their Prisma names ("Org", "planCode"). Python
attributes are snake_case and map to those names:

    plan_code: Mapped[str] = mapped_column("planCode", ...)

Things that look odd but are deliberate, because they match the real tables:
- Unique keys are declared as unique *indexes* (Index(..., unique=True)), not
  unique constraints: that is how Prisma creates them.
- List columns (TEXT[]) allow NULL in the database, although Prisma and these
  models always write a list (empty by default).
- `id`, `createdAt` and `updatedAt` are filled in by Python (see app/db/ids.py),
  as Prisma's client does. The database defaults on createdAt stay for parity,
  but Python never relies on them.
- Only five foreign keys exist (the Prisma relations). Other id columns such as
  Comment.designId are plain text with no foreign key.
- Relationships use lazy="raise": loading related rows must be explicit
  (selectinload), because a hidden lazy load cannot run in async code.

`to_row()` turns a model into the JSON the TS API sends when a route returns a
database row as-is ("raw <Table> row" in CONTRACT.md).
"""

from datetime import datetime
from typing import Any

from sqlalchemy import Boolean, ForeignKey, Index, Integer, MetaData, Text, inspect, text
from sqlalchemy.dialects.postgresql import ARRAY, DOUBLE_PRECISION, JSONB, TIMESTAMP
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column, relationship

from app.db.ids import cuid, utc_now_ms
from app.schema import iso_ms

# Prisma's constraint names, so tables created by SQLAlchemy (in tests, or by a
# future migration) get the same names Prisma would have chosen.
NAMING_CONVENTION = {
    "pk": "%(table_name)s_pkey",
    "fk": "%(table_name)s_%(column_0_name)s_fkey",
    "ix": "%(table_name)s_%(column_0_N_name)s_idx",
    "uq": "%(table_name)s_%(column_0_N_name)s_key",
}

TIMESTAMP_MS = TIMESTAMP(precision=3)
# none_as_null: Python None is stored as SQL NULL, as Prisma does for an
# omitted Json? field, instead of the JSON value `null`.
JSON = JSONB(none_as_null=True)


class Base(DeclarativeBase):
    metadata = MetaData(naming_convention=NAMING_CONVENTION)

    def to_row(self) -> dict[str, Any]:
        """The row as the TS API returns it: Prisma field names, dates as "…Z" strings."""
        mapper = inspect(self).mapper
        row: dict[str, Any] = {}
        # Table columns are in schema.prisma's order; the mapper names the
        # Python attribute behind each one ("planCode" -> plan_code).
        for column in self.__table__.columns:
            value = getattr(self, mapper.get_property_by_column(column).key)
            row[column.name] = iso_ms(value) if isinstance(value, datetime) else value
        return row


# --- column helpers for the patterns that repeat across tables ---


def cuid_id_column() -> Mapped[str]:
    """`id String @id @default(cuid())`"""
    return mapped_column("id", Text, primary_key=True, default=cuid)


def now_column(name: str = "createdAt") -> Mapped[datetime]:
    """`createdAt DateTime @default(now())`"""
    return mapped_column(name, TIMESTAMP_MS, default=utc_now_ms, server_default=text("CURRENT_TIMESTAMP"))


def text_list_column(name: str) -> Mapped[list[str]]:
    """`String[]`: nullable in the database, but always written as a list."""
    return mapped_column(name, ARRAY(Text), nullable=True, default=list)


def restrict_fk(target: str, name: str) -> ForeignKey:
    """Prisma's default foreign key: deleting the parent is refused, id changes cascade."""
    return ForeignKey(target, name=name, ondelete="RESTRICT", onupdate="CASCADE")


# --- accounts ---


class Org(Base):
    __tablename__ = "Org"

    # Org ids come from Clerk or the dev headers, never generated here.
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    name: Mapped[str] = mapped_column(Text)
    plan_code: Mapped[str] = mapped_column("planCode", Text, default="FREE", server_default="FREE")
    # The payment gateway subscription that pays for plan_code. Null on FREE.
    subscription_provider: Mapped[str | None] = mapped_column("subscriptionProvider", Text)
    subscription_ref: Mapped[str | None] = mapped_column("subscriptionRef", Text)
    created_at: Mapped[datetime] = now_column()

    users: Mapped[list["User"]] = relationship(back_populates="org", lazy="raise")
    projects: Mapped[list["Project"]] = relationship(back_populates="org", lazy="raise")


class User(Base):
    __tablename__ = "User"
    __table_args__ = (Index("User_orgId_idx", "orgId"),)

    # User ids come from Clerk or the dev headers, never generated here.
    id: Mapped[str] = mapped_column(Text, primary_key=True)
    org_id: Mapped[str] = mapped_column("orgId", Text, restrict_fk("Org.id", "User_orgId_fkey"))
    # Owner | Editor | Viewer
    role: Mapped[str] = mapped_column(Text, default="Owner", server_default="Owner")
    created_at: Mapped[datetime] = now_column()

    org: Mapped[Org] = relationship(back_populates="users", lazy="raise")


# --- projects and designs ---


class Project(Base):
    __tablename__ = "Project"
    __table_args__ = (Index("Project_orgId_idx", "orgId"),)

    id: Mapped[str] = cuid_id_column()
    org_id: Mapped[str] = mapped_column("orgId", Text, restrict_fk("Org.id", "Project_orgId_fkey"))
    name: Mapped[str] = mapped_column(Text)
    brief: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = now_column()

    org: Mapped[Org] = relationship(back_populates="projects", lazy="raise")
    designs: Mapped[list["Design"]] = relationship(back_populates="project", lazy="raise")


class Design(Base):
    __tablename__ = "Design"
    __table_args__ = (Index("Design_orgId_idx", "orgId"), Index("Design_projectId_idx", "projectId"))

    id: Mapped[str] = cuid_id_column()
    project_id: Mapped[str] = mapped_column(
        "projectId", Text, restrict_fk("Project.id", "Design_projectId_fkey")
    )
    org_id: Mapped[str] = mapped_column("orgId", Text)
    template_code: Mapped[str] = mapped_column("templateCode", Text)
    head_version: Mapped[int] = mapped_column("headVersion", Integer)
    head_version_hash: Mapped[str] = mapped_column("headVersionHash", Text)
    created_at: Mapped[datetime] = now_column()
    # Prisma's @updatedAt: set by the application on insert and on every update; no database default.
    updated_at: Mapped[datetime] = mapped_column(
        "updatedAt", TIMESTAMP_MS, default=utc_now_ms, onupdate=utc_now_ms
    )

    project: Mapped[Project] = relationship(back_populates="designs", lazy="raise")
    versions: Mapped[list["DesignVersion"]] = relationship(back_populates="design", lazy="raise")


class DesignVersion(Base):
    """Append-only: rows are inserted, never updated. `doc` is the full DesignDocument."""

    __tablename__ = "DesignVersion"
    __table_args__ = (
        Index("DesignVersion_designId_version_key", "designId", "version", unique=True),
        Index("DesignVersion_designId_versionHash_key", "designId", "versionHash", unique=True),
    )

    id: Mapped[str] = cuid_id_column()
    design_id: Mapped[str] = mapped_column(
        "designId", Text, restrict_fk("Design.id", "DesignVersion_designId_fkey")
    )
    version: Mapped[int] = mapped_column(Integer)
    version_hash: Mapped[str] = mapped_column("versionHash", Text)
    parent_version_hash: Mapped[str | None] = mapped_column("parentVersionHash", Text)
    doc: Mapped[Any] = mapped_column(JSON, nullable=False)
    created_by_id: Mapped[str] = mapped_column("createdById", Text)
    created_at: Mapped[datetime] = now_column()

    design: Mapped[Design] = relationship(back_populates="versions", lazy="raise")


# --- production ---


class ComplianceReport(Base):
    __tablename__ = "ComplianceReport"
    __table_args__ = (
        Index("ComplianceReport_designId_designVersionHash_idx", "designId", "designVersionHash"),
    )

    id: Mapped[str] = cuid_id_column()
    design_id: Mapped[str] = mapped_column("designId", Text)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    design_version_hash: Mapped[str] = mapped_column("designVersionHash", Text)
    ruleset_version: Mapped[str] = mapped_column("rulesetVersion", Text)
    report: Mapped[Any] = mapped_column(JSON, nullable=False)
    approved_by_user_id: Mapped[str | None] = mapped_column("approvedByUserId", Text)
    approved_at: Mapped[datetime | None] = mapped_column("approvedAt", TIMESTAMP_MS)
    created_at: Mapped[datetime] = now_column()


class PreflightReport(Base):
    __tablename__ = "PreflightReport"
    __table_args__ = (
        Index("PreflightReport_designId_designVersionHash_idx", "designId", "designVersionHash"),
    )

    id: Mapped[str] = cuid_id_column()
    design_id: Mapped[str] = mapped_column("designId", Text)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    design_version_hash: Mapped[str] = mapped_column("designVersionHash", Text)
    overall_pass: Mapped[bool] = mapped_column("overallPass", Boolean)
    report: Mapped[Any] = mapped_column(JSON, nullable=False)
    created_at: Mapped[datetime] = now_column()


class Export(Base):
    __tablename__ = "Export"
    __table_args__ = (Index("Export_orgId_idx", "orgId"),)

    id: Mapped[str] = cuid_id_column()
    design_id: Mapped[str] = mapped_column("designId", Text)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    design_version_hash: Mapped[str] = mapped_column("designVersionHash", Text)
    kind: Mapped[str] = mapped_column(Text)
    watermarked: Mapped[bool] = mapped_column(Boolean)
    content_hash: Mapped[str] = mapped_column("contentHash", Text)
    # S3 object key of the file; null when S3 was not configured.
    storage_key: Mapped[str | None] = mapped_column("storageKey", Text)
    created_by_id: Mapped[str] = mapped_column("createdById", Text)
    created_at: Mapped[datetime] = now_column()


# --- marketplace ---


class Factory(Base):
    __tablename__ = "Factory"
    __table_args__ = (Index("Factory_gstin_key", "gstin", unique=True), Index("Factory_status_idx", "status"))

    id: Mapped[str] = cuid_id_column()
    org_id: Mapped[str] = mapped_column("orgId", Text)
    legal_name: Mapped[str] = mapped_column("legalName", Text)
    gstin: Mapped[str] = mapped_column(Text)
    udyam_reg: Mapped[str] = mapped_column("udyamReg", Text)
    lat: Mapped[float] = mapped_column(DOUBLE_PRECISION)
    lng: Mapped[float] = mapped_column(DOUBLE_PRECISION)
    city: Mapped[str] = mapped_column(Text)
    state: Mapped[str] = mapped_column(Text)
    processes: Mapped[list[str]] = text_list_column("processes")
    substrates: Mapped[list[str]] = text_list_column("substrates")
    max_sheet_w: Mapped[float] = mapped_column("maxSheetW", DOUBLE_PRECISION)
    max_sheet_h: Mapped[float] = mapped_column("maxSheetH", DOUBLE_PRECISION)
    min_qty: Mapped[int] = mapped_column("minQty", Integer)
    certifications: Mapped[list[str]] = text_list_column("certifications")
    finishes: Mapped[list[str]] = text_list_column("finishes")
    lead_time_days: Mapped[int] = mapped_column("leadTimeDays", Integer)
    rating: Mapped[float] = mapped_column(DOUBLE_PRECISION, default=0.0, server_default=text("0"))
    capacity_per_month: Mapped[int] = mapped_column("capacityPerMonth", Integer)
    dieline_families: Mapped[list[str]] = text_list_column("dielineFamilies")
    onboarding_source: Mapped[str] = mapped_column("onboardingSource", Text)
    status: Mapped[str] = mapped_column(Text, default="pending", server_default="pending")
    description: Mapped[str | None] = mapped_column(Text)
    registry_lookup: Mapped[Any | None] = mapped_column("registryLookup", JSON, nullable=True)
    verified_by_admin_id: Mapped[str | None] = mapped_column("verifiedByAdminId", Text)
    verified_at: Mapped[datetime | None] = mapped_column("verifiedAt", TIMESTAMP_MS)
    created_at: Mapped[datetime] = now_column()


class Rfq(Base):
    __tablename__ = "Rfq"
    __table_args__ = (Index("Rfq_orgId_idx", "orgId"),)

    id: Mapped[str] = cuid_id_column()
    org_id: Mapped[str] = mapped_column("orgId", Text)
    design_id: Mapped[str] = mapped_column("designId", Text)
    design_version_hash: Mapped[str] = mapped_column("designVersionHash", Text)
    qty: Mapped[int] = mapped_column(Integer)
    target_unit_price_inr: Mapped[float | None] = mapped_column("targetUnitPriceInr", DOUBLE_PRECISION)
    deadline_iso: Mapped[str] = mapped_column("deadlineIso", Text)
    questions: Mapped[list[str]] = text_list_column("questions")
    invited_factory_ids: Mapped[list[str]] = text_list_column("invitedFactoryIds")
    status: Mapped[str] = mapped_column(Text, default="draft", server_default="draft")
    created_at: Mapped[datetime] = now_column()

    quotes: Mapped[list["Quote"]] = relationship(back_populates="rfq", lazy="raise")


class Quote(Base):
    __tablename__ = "Quote"
    __table_args__ = (Index("Quote_rfqId_factoryId_key", "rfqId", "factoryId", unique=True),)

    id: Mapped[str] = cuid_id_column()
    rfq_id: Mapped[str] = mapped_column("rfqId", Text, restrict_fk("Rfq.id", "Quote_rfqId_fkey"))
    factory_id: Mapped[str] = mapped_column("factoryId", Text)
    unit_price_inr: Mapped[float] = mapped_column("unitPriceInr", DOUBLE_PRECISION)
    tooling_cost_inr: Mapped[float] = mapped_column("toolingCostInr", DOUBLE_PRECISION)
    lead_time_days: Mapped[int] = mapped_column("leadTimeDays", Integer)
    sample_cost_inr: Mapped[float] = mapped_column("sampleCostInr", DOUBLE_PRECISION)
    terms: Mapped[str] = mapped_column(Text)
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = now_column()

    rfq: Mapped[Rfq] = relationship(back_populates="quotes", lazy="raise")


class SampleOrder(Base):
    __tablename__ = "SampleOrder"
    __table_args__ = (Index("SampleOrder_quoteId_key", "quoteId", unique=True),)

    id: Mapped[str] = cuid_id_column()
    quote_id: Mapped[str] = mapped_column("quoteId", Text)
    address: Mapped[str] = mapped_column(Text)
    tracking_code: Mapped[str | None] = mapped_column("trackingCode", Text)
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = now_column()


class ProductionOrder(Base):
    __tablename__ = "ProductionOrder"
    __table_args__ = (
        Index("ProductionOrder_quoteId_key", "quoteId", unique=True),
        Index("ProductionOrder_orgId_idx", "orgId"),
        Index("ProductionOrder_factoryId_idx", "factoryId"),
    )

    id: Mapped[str] = cuid_id_column()
    quote_id: Mapped[str] = mapped_column("quoteId", Text)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    factory_id: Mapped[str] = mapped_column("factoryId", Text)
    design_version_hash: Mapped[str] = mapped_column("designVersionHash", Text)
    qty: Mapped[int] = mapped_column(Integer)
    escrow_status: Mapped[str] = mapped_column("escrowStatus", Text)
    milestones_completed: Mapped[list[str]] = text_list_column("milestonesCompleted")
    commission_inr: Mapped[float] = mapped_column("commissionInr", DOUBLE_PRECISION)
    created_at: Mapped[datetime] = now_column()


# --- collaboration ---


class Comment(Base):
    __tablename__ = "Comment"
    __table_args__ = (Index("Comment_designId_idx", "designId"),)

    id: Mapped[str] = cuid_id_column()
    design_id: Mapped[str] = mapped_column("designId", Text)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    design_version_hash: Mapped[str] = mapped_column("designVersionHash", Text)
    author_id: Mapped[str] = mapped_column("authorId", Text)
    body: Mapped[str] = mapped_column(Text)
    mentions: Mapped[list[str]] = text_list_column("mentions")
    anchor: Mapped[Any] = mapped_column(JSON, nullable=False)
    status: Mapped[str] = mapped_column(Text)
    created_at: Mapped[datetime] = now_column()


class ApprovalEvent(Base):
    """Append-only approval trail. `seq` is an auto-increment number (SERIAL)."""

    __tablename__ = "ApprovalEvent"
    __table_args__ = (Index("ApprovalEvent_designId_idx", "designId"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    design_id: Mapped[str] = mapped_column("designId", Text)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    decision: Mapped[str] = mapped_column(Text)
    design_version_hash: Mapped[str] = mapped_column("designVersionHash", Text)
    actor_id: Mapped[str] = mapped_column("actorId", Text)
    actor_role: Mapped[str] = mapped_column("actorRole", Text)
    note: Mapped[str | None] = mapped_column(Text)
    at: Mapped[datetime] = now_column("at")


# --- credits, audit, payments ---


class LedgerEntry(Base):
    """Append-only credit ledger. The balance is the newest row's balance_after."""

    __tablename__ = "LedgerEntry"
    __table_args__ = (
        Index("LedgerEntry_id_key", "id", unique=True),
        Index("LedgerEntry_orgId_seq_idx", "orgId", "seq"),
    )

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    id: Mapped[str] = mapped_column(Text, default=cuid)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    # generation | render | export | subscription_grant | purchase
    reason: Mapped[str] = mapped_column(Text)
    debit: Mapped[int] = mapped_column(Integer)
    credit: Mapped[int] = mapped_column(Integer)
    balance_after: Mapped[int] = mapped_column("balanceAfter", Integer)
    ref_id: Mapped[str | None] = mapped_column("refId", Text)
    created_at: Mapped[datetime] = now_column()


class AuditEvent(Base):
    __tablename__ = "AuditEvent"
    __table_args__ = (Index("AuditEvent_orgId_seq_idx", "orgId", "seq"),)

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    org_id: Mapped[str] = mapped_column("orgId", Text)
    actor_id: Mapped[str] = mapped_column("actorId", Text)
    action: Mapped[str] = mapped_column(Text)
    entity_type: Mapped[str] = mapped_column("entityType", Text)
    entity_id: Mapped[str] = mapped_column("entityId", Text)
    data: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    created_at: Mapped[datetime] = now_column()


class WebhookEvent(Base):
    """Verified payment webhooks. The first unique key drops replays of one event;
    the second stops one payment being applied twice under a new event id."""

    __tablename__ = "WebhookEvent"
    __table_args__ = (
        Index("WebhookEvent_provider_eventId_key", "provider", "eventId", unique=True),
        Index("WebhookEvent_provider_paymentRef_key", "provider", "paymentRef", unique=True),
    )

    seq: Mapped[int] = mapped_column(Integer, primary_key=True, autoincrement=True)
    # stripe | razorpay
    provider: Mapped[str] = mapped_column(Text)
    event_id: Mapped[str] = mapped_column("eventId", Text)
    type: Mapped[str] = mapped_column(Text)
    org_id: Mapped[str | None] = mapped_column("orgId", Text)
    payment_ref: Mapped[str | None] = mapped_column("paymentRef", Text)
    # applied | ignored | rejected
    outcome: Mapped[str] = mapped_column(Text)
    detail: Mapped[Any | None] = mapped_column(JSON, nullable=True)
    received_at: Mapped[datetime] = now_column("receivedAt")
