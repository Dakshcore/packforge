"""Marketplace commission (D42): a share of the awarded order value, invoiced to the FACTORY.

In TypeScript this is `commissionInr` in packages/collab/src/billing.ts, not in
packages/marketplace. The marketplace API is its only caller (award, route
53), so it is ported here with the rest of the marketplace. If the collab port
also brings over billing.ts, keep one copy and import it from the other.
"""

from app.domain.marketplace._js import js_number
from app.domain.shared.errors import DomainError
from app.domain.shared.js import js_math_round


def commission_inr(unit_price_inr: float, qty: float, pct: float = 5) -> float:
    """`pct` percent of unit price × quantity, in rupees, rounded to whole paise.

    Rounding is Math.round (halves go up): a commission of exactly 2.5 paise is
    3 paise, where Python's round() would give 2. The guardrail allows 0-20%;
    a NaN pct passes it (and gives NaN), as in TS. The API always uses 5%.
    """
    if pct < 0 or pct > 20:
        raise DomainError("commission pct outside 0-20 guardrail")
    # Multiply as JavaScript does: each operand is a 64-bit float, and the
    # product is rounded after each step. Python ints would multiply exactly.
    return js_math_round(js_number(unit_price_inr) * js_number(qty) * js_number(pct)) / 100
