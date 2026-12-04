"""Demo suppliers (packages/marketplace/src/seed.ts, spec 8 seed data).

Status "pending" until an admin verifies them. The API never loads these; the
TS tests and the CLI demo do. Treat them as read-only: the dicts are shared.
"""

from app.domain.marketplace.types import Factory

SEED_FACTORIES: list[Factory] = [
    {
        "id": "fac-delhi-offset",
        "legalName": "Capital Cartons Pvt Ltd",
        "gstin": "07AAECC1234E1Z5",
        "udyamReg": "UDYAM-DL-09-0012345",
        "location": {"lat": 28.61, "lng": 77.21, "city": "New Delhi", "state": "Delhi"},
        "processes": ["offset", "digital"],
        "substrates": ["SBS", "KRAFT", "RECYCLED_BOARD"],
        "maxSheetSizeMm": {"w": 720, "h": 1020},
        "minQty": 500,
        "certifications": ["FSSAI-grade", "ISO-9001"],
        "finishes": ["foil", "spot-uv", "emboss"],
        "leadTimeDays": 12,
        "rating": 4.6,
        "capacityPerMonth": 400000,
        "dielineFamilies": ["tuck-end", "auto-bottom", "two-piece", "sleeve"],
        "onboardingSource": "self",
        "status": "pending",
        "description": "6-colour Heidelberg offset, in-house foil + die-making.",
    },
    {
        "id": "fac-ahmedabad-flexo",
        "legalName": "Sabarmati Flexo Works",
        "gstin": "24AACCS5678F1Z2",
        "udyamReg": "UDYAM-GJ-01-0076543",
        "location": {"lat": 23.02, "lng": 72.57, "city": "Ahmedabad", "state": "Gujarat"},
        "processes": ["flexo", "corrugation"],
        "substrates": ["CORRUGATED", "KRAFT"],
        "maxSheetSizeMm": {"w": 1050, "h": 1400},
        "minQty": 1000,
        "certifications": ["ISO-9001", "BRC"],
        "finishes": ["spot-uv"],
        "leadTimeDays": 9,
        "rating": 4.2,
        "capacityPerMonth": 1200000,
        "dielineFamilies": ["shipper", "tray", "mailer"],
        "onboardingSource": "csv_import",
        "status": "pending",
        "description": "High-volume corrugation, BRC-certified food-grade line.",
    },
]
