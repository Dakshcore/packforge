"""Supplier verification (packages/marketplace/src/verification.ts, spec 5.10).

Format validation is deterministic and offline. Live GSTIN/Udyam lookups are
network calls owned by the API layer (BLOCKERS B8): a factory is only
"verified" after the admin's document check.
"""

import re
from collections.abc import Mapping
from typing import Any

from app.domain.marketplace.types import Factory
from app.domain.shared.errors import DomainError

# Use these with .fullmatch(). The TS patterns are wrapped in ^...$; Python's
# "$" also matches just before a final "\n", JavaScript's does not, so
# "07AAECC1234E1Z5\n" would wrongly pass with re.match("^...$").

# GSTIN: 2-digit state + 10-char PAN + entity code + Z + checksum character.
# The checksum character is only checked for its format, not computed.
GSTIN_RE = re.compile(r"[0-9]{2}[A-Z]{5}[0-9]{4}[A-Z][0-9A-Z]Z[0-9A-Z]")
# Udyam: UDYAM-XX-00-0000000 (state + district + serial).
UDYAM_RE = re.compile(r"UDYAM-[A-Z]{2}-[0-9]{2}-[0-9]{7}")


def validate_registration(f: Mapping[str, Any]) -> list[str]:
    """Format problems with the factory's GSTIN and Udyam number; empty when both look right.

    Takes anything with "gstin" and "udyamReg" keys (the TS type is
    `Pick<Factory, "gstin" | "udyamReg">`); the API passes the request body.
    """
    errs: list[str] = []
    if not GSTIN_RE.fullmatch(f["gstin"]):
        errs.append("GSTIN format invalid (expected 15 chars: 2-digit state + PAN + entity + Z + checksum)")
    if not UDYAM_RE.fullmatch(f["udyamReg"]):
        errs.append("Udyam format invalid (expected UDYAM-XX-00-0000000)")
    return errs


def admin_verify(f: Factory, admin_id: str, docs_checked: bool) -> Factory:
    """The admin console's "verify" action: a copy of the factory with status "verified".

    Refuses while the admin has not checked the documents, or while the
    registrations are malformed. The live-lookup confirmation is recorded
    separately by the API. `admin_id` is not used (as in the TS code); the API
    stores the admin separately.
    """
    if not docs_checked:
        raise DomainError("admin must complete document check first")
    errs = validate_registration(f)
    if len(errs) > 0:
        raise DomainError("cannot verify: " + "; ".join(errs))
    return {**f, "status": "verified"}
