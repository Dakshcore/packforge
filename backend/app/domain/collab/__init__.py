"""Port of packages/collab: plans, credit costs and ledger maths, payments, comments,
approvals, reorder and diff, funnel analytics and the colour feedback loop.

Mirrors packages/collab/src/index.ts, which re-exports every module, so
`from app.domain.collab import PLANS, spend_credits` works. Pure functions: no
database, no HTTP. Where the TS code throws, these raise
app.domain.shared.DomainError with the same message; the caller picks the
status code (PORTING_NOTES.md, prompt 4a, lists which one each route uses).

Values are plain dicts with the TS (camelCase) field names and key order, since
most of them become JSON responses as they are. JavaScript behaviour the port
depends on is in `_js.py` and `app/domain/shared/js.py`; its InheritedValue is exported because checkout_item
can return one (PORTING_NOTES.md, prompt 4a, oddity 1).
"""

from app.domain.collab._js import InheritedValue
from app.domain.collab.analytics import FunnelCounts, StageRate, conversion_rates
from app.domain.collab.billing import (
    COST_PER_ACTION,
    CREDIT_PACKS,
    PLANS,
    BillingEffect,
    CheckoutItem,
    CreditPack,
    CreditPackEvent,
    Grant,
    GrantReason,
    LedgerEntry,
    LedgerReason,
    OrgBilling,
    PackItem,
    PaymentEvent,
    Plan,
    PlanEndedEvent,
    PlanItem,
    PlanPaidEvent,
    SpendReason,
    apply_payment,
    balance_of,
    checkout_item,
    commission_inr,
    grant_credits,
    spend_credits,
)
from app.domain.collab.color import (
    MAX_OFFSET,
    CalibrationOffset,
    ColorFeedback,
    apply_feedback,
    corrected_render,
)
from app.domain.collab.comments import (
    AnchorKind,
    ApprovalDecision,
    ApprovalEvent,
    Comment,
    CommentAnchor,
    CommentStatus,
    NewComment,
    Role,
    extract_mentions,
    latest_decision,
    post_comment,
    record_approval,
    resolve_comment,
)
from app.domain.collab.reorder import (
    DocDiff,
    ReorderRequest,
    TextChange,
    diff_documents,
    reorder_from_snapshot,
)

__all__ = [
    "COST_PER_ACTION",
    "CREDIT_PACKS",
    "MAX_OFFSET",
    "PLANS",
    "AnchorKind",
    "ApprovalDecision",
    "ApprovalEvent",
    "BillingEffect",
    "CalibrationOffset",
    "CheckoutItem",
    "ColorFeedback",
    "Comment",
    "CommentAnchor",
    "CommentStatus",
    "CreditPack",
    "CreditPackEvent",
    "DocDiff",
    "FunnelCounts",
    "Grant",
    "GrantReason",
    "InheritedValue",
    "LedgerEntry",
    "LedgerReason",
    "NewComment",
    "OrgBilling",
    "PackItem",
    "PaymentEvent",
    "Plan",
    "PlanEndedEvent",
    "PlanItem",
    "PlanPaidEvent",
    "ReorderRequest",
    "Role",
    "SpendReason",
    "StageRate",
    "TextChange",
    "apply_feedback",
    "apply_payment",
    "balance_of",
    "checkout_item",
    "commission_inr",
    "conversion_rates",
    "corrected_render",
    "diff_documents",
    "extract_mentions",
    "grant_credits",
    "latest_decision",
    "post_comment",
    "record_approval",
    "reorder_from_snapshot",
    "resolve_comment",
    "spend_credits",
]
