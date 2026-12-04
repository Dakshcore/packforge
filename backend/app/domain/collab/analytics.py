"""Funnel analytics (packages/collab/src/analytics.ts, spec 5.12).

`GET /analytics/funnel` returns `{counts, conversion: conversion_rates(counts)}`.
"""

from typing import TypedDict

from app.domain.collab._js import js_number
from app.domain.shared.js import js_math_round


class FunnelCounts(TypedDict):
    projects: int
    designs: int
    exports: int
    rfqs: int
    quotes: int
    orders: int


class StageRate(TypedDict):
    stage: str
    pct: int | float


def _pct(a: float, b: float) -> int | float:
    """a as a percentage of b, one decimal place; 0 when b is 0.

    Math.round rounds halves up (1/16 = 6.25% -> 6.3), where Python's round()
    would give 6.2, hence js_math_round. Same operations in the same order as
    the TS code, so the floats come out identical.
    """
    if b == 0:
        return 0
    return js_number(js_math_round((a / b) * 1000) / 10)


def conversion_rates(f: FunnelCounts) -> list[StageRate]:
    """Each funnel stage as a percentage of the one before it, in the TS order."""
    return [
        {"stage": "project->design", "pct": _pct(f["designs"], f["projects"])},
        {"stage": "design->export", "pct": _pct(f["exports"], f["designs"])},
        {"stage": "export->rfq", "pct": _pct(f["rfqs"], f["exports"])},
        {"stage": "rfq->quote", "pct": _pct(f["quotes"], f["rfqs"])},
        {"stage": "quote->order", "pct": _pct(f["orders"], f["quotes"])},
    ]
