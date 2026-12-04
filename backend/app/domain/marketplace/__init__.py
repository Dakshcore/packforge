"""Port of packages/marketplace: factory verification, matching, and the RFQ -> quote ->
sample -> production order state machines. Mirrors packages/marketplace/src/index.ts,
which re-exports every module, so `from app.domain.marketplace import match_factories`
works. `commission_inr` comes from packages/collab/src/billing.ts (see commission.py).

Objects are plain dicts with the TS camelCase keys (types.py explains why).
Refused actions raise app.domain.shared.DomainError with the TS message.
"""

from app.domain.marketplace.commission import commission_inr
from app.domain.marketplace.matching import (
    LatLng,
    MatchRequest,
    MatchResult,
    NearPoint,
    explain_match,
    haversine_km,
    match_factories,
)
from app.domain.marketplace.seed import SEED_FACTORIES
from app.domain.marketplace.types import (
    MILESTONE_ORDER,
    EscrowStatus,
    Factory,
    FactoryStatus,
    GeoPoint,
    Milestone,
    OnboardingSource,
    PrintProcess,
    ProductionOrder,
    Quote,
    QuoteDraft,
    QuoteStatus,
    Rfq,
    RfqStatus,
    SampleOrder,
    SampleStatus,
    SheetSize,
)
from app.domain.marketplace.verification import GSTIN_RE, UDYAM_RE, admin_verify, validate_registration
from app.domain.marketplace.workflow import (
    Award,
    advance_milestone,
    award_quote,
    deliver_sample,
    fund_escrow,
    invite_factories,
    release_escrow,
    request_sample,
    ship_sample,
    submit_quote,
)

__all__ = [
    "GSTIN_RE",
    "MILESTONE_ORDER",
    "SEED_FACTORIES",
    "UDYAM_RE",
    "Award",
    "EscrowStatus",
    "Factory",
    "FactoryStatus",
    "GeoPoint",
    "LatLng",
    "MatchRequest",
    "MatchResult",
    "Milestone",
    "NearPoint",
    "OnboardingSource",
    "PrintProcess",
    "ProductionOrder",
    "Quote",
    "QuoteDraft",
    "QuoteStatus",
    "Rfq",
    "RfqStatus",
    "SampleOrder",
    "SampleStatus",
    "SheetSize",
    "admin_verify",
    "advance_milestone",
    "award_quote",
    "commission_inr",
    "deliver_sample",
    "explain_match",
    "fund_escrow",
    "haversine_km",
    "invite_factories",
    "match_factories",
    "release_escrow",
    "request_sample",
    "ship_sample",
    "submit_quote",
    "validate_registration",
]
