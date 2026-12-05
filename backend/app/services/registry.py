"""Live GSTIN / Udyam confirmation for factory verification (apps/api/src/registry.ts, BLOCKERS B8).

The real government lookups are not built yet, so the default lookup answers
NOT_RUN and POST /admin/factories/:id/verify refuses (503).
REGISTRY_LOOKUP=stub answers CONFIRMED, for local development and tests only:
it is ignored when NODE_ENV=production.

A real lookup plugs in by adding a class with the same `lookup` method and
returning it from `registry_lookup()`. "MISMATCH" is a possible answer that
nothing produces yet; the verify route already refuses it (409).
"""

from datetime import UTC, datetime
from typing import Literal, Protocol, TypedDict

from app.config import Settings
from app.schema import iso_ms


class RegistryResult(TypedDict):
    # Key order is the TS literal's: the result is returned and stored as JSON.
    state: Literal["CONFIRMED", "MISMATCH", "NOT_RUN"]
    source: str
    detail: str
    checkedAtIso: str


class Registration(Protocol):
    """What a lookup needs from a factory: the Factory database row has these attributes."""

    gstin: str
    udyam_reg: str
    legal_name: str


class RegistryLookup(Protocol):
    async def lookup(self, registration: Registration) -> RegistryResult: ...


def _now_iso() -> str:
    """new Date().toISOString()"""
    return iso_ms(datetime.now(UTC))


class StubRegistryLookup:
    """REGISTRY_LOOKUP=stub outside production: confirms everything without asking anyone."""

    async def lookup(self, registration: Registration) -> RegistryResult:
        return {
            "state": "CONFIRMED",
            "source": "stub",
            "detail": "development stub - no government registry was contacted",
            "checkedAtIso": _now_iso(),
        }


class NoRegistryLookup:
    """The default: no live lookup exists, so the answer is always NOT_RUN."""

    async def lookup(self, registration: Registration) -> RegistryResult:
        return {
            "state": "NOT_RUN",
            "source": "none",
            "detail": "live GSTIN/Udyam lookup is not implemented",
            "checkedAtIso": _now_iso(),
        }


def registry_lookup(settings: Settings) -> RegistryLookup:
    """The lookup REGISTRY_LOOKUP selects. Settings are read at startup, not per call as in TS."""
    if settings.registry_lookup == "stub" and not settings.is_production:
        return StubRegistryLookup()
    return NoRegistryLookup()
