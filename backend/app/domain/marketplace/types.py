"""Factory marketplace types (packages/marketplace/src/types.ts, spec 5.10-5.11).

Supplier data is EARNED: self-onboarded, CSV, or partner-API with permission,
never scraped.

Why TypedDicts and not Pydantic models: a TypeScript `interface` only exists
for the type checker; at runtime the objects are plain JavaScript objects. A
TypedDict is the same idea in Python: the type checker knows the fields, and
at runtime the value is a plain dict. That keeps three JavaScript behaviours
the API's output depends on:

- **Key order.** `{...rfq, status: "awarded"}` keeps rfq's keys where they were.
  `{**rfq, "status": "awarded"}` does the same, and the API returns that object
  as JSON. A Pydantic model would put its fields back in declaration order.
- **No validation.** TypeScript never checks these at runtime (the API's zod
  schemas check request bodies before the domain code runs). A model would
  reject, or quietly convert, values the TS code passes straight through.
- **Shallow copies.** A spread copies the top level only; so does `{**d}`.

Keys are the camelCase names the TS code and the JSON use.
"""

from typing import Literal, NotRequired, TypedDict

PrintProcess = Literal["offset", "digital", "flexo", "gravure", "screen", "corrugation"]
FactoryStatus = Literal["pending", "verified", "suspended"]
OnboardingSource = Literal["self", "csv_import", "partner_api"]


class GeoPoint(TypedDict):
    lat: float
    lng: float
    city: str
    state: str


class SheetSize(TypedDict):
    """`maxSheetSizeMm`: the largest sheet the press takes, in mm."""

    w: float
    h: float


class Factory(TypedDict):
    id: str
    legalName: str
    gstin: str
    udyamReg: str
    location: GeoPoint
    processes: list[PrintProcess]
    substrates: list[str]
    maxSheetSizeMm: SheetSize
    minQty: int
    certifications: list[str]
    finishes: list[str]
    leadTimeDays: int
    rating: float
    capacityPerMonth: int
    dielineFamilies: list[str]
    onboardingSource: OnboardingSource
    status: FactoryStatus
    description: NotRequired[str]


RfqStatus = Literal["draft", "invited", "quoting", "awarded", "closed"]


class Rfq(TypedDict):
    id: str
    designVersionHash: str  # Law #7: frozen version pin
    qty: int
    targetUnitPriceInr: NotRequired[float]
    deadlineIso: str
    questions: list[str]
    invitedFactoryIds: list[str]
    status: RfqStatus


QuoteStatus = Literal["submitted", "accepted", "rejected", "withdrawn"]


class QuoteDraft(TypedDict):
    """`Omit<Quote, "status">`: what a factory sends; submit_quote adds the status."""

    id: str
    rfqId: str
    factoryId: str
    unitPriceInr: float
    toolingCostInr: float
    leadTimeDays: int
    sampleCostInr: float
    terms: str


class Quote(QuoteDraft):
    status: QuoteStatus


SampleStatus = Literal["requested", "shipped", "delivered", "reviewed"]


class SampleOrder(TypedDict):
    id: str
    quoteId: str
    address: str
    trackingCode: NotRequired[str]
    status: SampleStatus


# Production milestones, in the only order they may be completed.
MILESTONE_ORDER: tuple[str, ...] = (
    "artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched",
)  # fmt: skip
Milestone = Literal["artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched"]
EscrowStatus = Literal["none", "funded", "released", "refunded"]


class ProductionOrder(TypedDict):
    id: str
    quoteId: str
    designVersionHash: str
    qty: int
    escrowStatus: EscrowStatus
    milestonesCompleted: list[Milestone]
