"""Test helpers for the production and marketplace route tests (prompt 8).

`make_design` builds a project, a design and a content version through the
routes, as `makeDesign` in apps/api/test/e2e.test.mjs does. The other helpers
read results through the routes the TS test uses (GET /billing, GET /audit,
GET /analytics/funnel). Creating a design asks the engine for the dieline, so
the client must be an app with the engine bridge (`engine_api`, or
`api_factory(engine_bridge_url=...)`).
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app.db.engine import create_engine
from app.db.session import create_sessionmaker


def T(id: str, role: str, text: str, y: float) -> dict[str, Any]:  # noqa: N802 (the TS test's name)
    """One text element, as `T()` in the TS e2e test."""
    return {
        "id": id, "role": role, "text": text, "x": 10, "y": y,
        "fontSizeMm": 2, "fontFamily": "Inter", "anchor": "start", "color": "#000",
    }  # fmt: skip


# The TS e2e test's content version: everything Legal Metrology and FSSAI ask for.
PANELS: list[dict[str, Any]] = [
    {
        "panelId": "back",
        "graphics": [
            {"id": "bc1", "kind": "barcode", "svg": "", "source": "engine", "digits": "8901234567890"}
        ],
        "texts": [
            T("t1", "net-quantity", "Net Qty: 100 g", 10),
            T("t2", "mrp", "MRP Rs. 299 incl. of all taxes", 20),
            T("t3", "manufacturer", "Mfd by ACME", 30),
            T("t4", "consumer-care", "care@acme.in", 40),
            T("t5", "country-of-origin", "Origin: India", 50),
            T("t6", "fssai-license", "FSSAI Lic. No. 10012345678901", 60),
            T("t7", "veg-mark", "[Veg]", 70),
            T("t8", "ingredients", "Ingredients: ...", 80),
        ],
        "finishes": [{"id": "f1", "kind": "foil", "path": "M0 0 L10 10"}],
    }
]
COMPLIANCE: dict[str, Any] = {
    "category": "food",
    "channel": "retail_shelf",
    "hasNutritionPanel": True,
    "barcode": {"symbology": "EAN13", "value": "8901234567890", "heightMm": 12, "magnification": 1},
}
STE: dict[str, Any] = {
    "templateCode": "STE",
    "params": {"L": 90, "W": 40, "H": 150},
    "substrate": "SBS",
    "gsm": 350,
}


@dataclass(frozen=True)
class MadeDesign:
    project_id: str
    design_id: str
    v1: str  # the empty first version
    v2: str  # the version with PANELS (the head)


@asynccontextmanager
async def sessions_for(database_url: str) -> AsyncIterator[async_sessionmaker[AsyncSession]]:
    """A session factory on the test's database, closed afterwards."""
    engine = create_engine(database_url)
    try:
        yield create_sessionmaker(engine)
    finally:
        await engine.dispose()


def _ok(res: httpx.Response, status: int) -> Any:
    assert res.status_code == status, res.text
    return res.json()


async def make_design(
    api: httpx.AsyncClient, headers: dict[str, str], *, params: dict[str, Any] | None = None
) -> MadeDesign:
    """makeDesign(h) from the TS e2e test: a project, a design (version 1) and a content version (2).

    The caller must be an Owner or Editor (dev headers default to Owner).
    """
    project = _ok(await api.post("/projects", headers=headers, json={"name": "Masala box"}), 201)
    spec = {**STE, "params": dict(params)} if params is not None else STE
    design = _ok(await api.post(f"/projects/{project['id']}/designs", headers=headers, json=spec), 201)
    v1 = design["document"]["versionHash"]
    v2 = await _save(api, headers, design["id"], {"parentVersionHash": v1, "panels": PANELS})
    return MadeDesign(project["id"], design["id"], v1, v2)


async def _save(api: httpx.AsyncClient, headers: dict[str, str], design_id: str, body: dict[str, Any]) -> str:
    """POST /designs/:id/versions; returns the new version's hash."""
    saved = _ok(await api.post(f"/designs/{design_id}/versions", headers=headers, json=body), 201)
    return saved["document"]["versionHash"]


async def add_version(
    api: httpx.AsyncClient, headers: dict[str, str], design: MadeDesign, parent: str, params: dict[str, Any]
) -> str:
    """POST /designs/:id/versions with PANELS and new params, on top of `parent`. Returns the new hash."""
    body = {"parentVersionHash": parent, "panels": PANELS, "params": dict(params)}
    return await _save(api, headers, design.design_id, body)


async def credits(api: httpx.AsyncClient, headers: dict[str, str]) -> int:
    """`credits` from GET /billing."""
    return _ok(await api.get("/billing", headers=headers), 200)["credits"]


async def audit_events(api: httpx.AsyncClient, headers: dict[str, str]) -> list[dict[str, Any]]:
    """GET /audit: the org's audit events, newest first, at most 200, as raw rows (camelCase keys)."""
    return _ok(await api.get("/audit", headers=headers), 200)


async def funnel_counts(api: httpx.AsyncClient, headers: dict[str, str]) -> dict[str, int]:
    """`counts` from GET /analytics/funnel."""
    return _ok(await api.get("/analytics/funnel", headers=headers), 200)["counts"]
