"""Test helpers for the production and marketplace route tests (prompt 8).

`make_design` builds a project, a design and a content version, the way
`makeDesign` in apps/api/test/e2e.test.mjs does through the API. The project
and design routes (prompt 7) were written at the same time as these tests, so
the helper writes the same rows those routes write, with the same domain
functions, straight into the database. Every spot that reads the database
instead of calling a prompt 7 route is marked

    # AFTER-MERGE(prompt 7): use the real route

so it can be switched to the route once both are merged.
"""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from dataclasses import dataclass
from typing import Any

import httpx
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import ledger
from app.audit import audit
from app.auth import RequestCtx
from app.db.engine import create_engine
from app.db.locks import advisory_xact_lock
from app.db.models import AuditEvent, Design, DesignVersion, Export, Org, Project, Quote, Rfq
from app.db.models import ProductionOrder as OrderRow
from app.db.session import create_sessionmaker
from app.domain.collab import PLANS
from app.domain.cost.materials import lookup_substrate
from app.domain.shared import bump_version, create_design_document
from app.domain.shared.js import js_clone
from app.engine import HttpEngineClient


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


async def _append_version(
    session: AsyncSession, ctx: RequestCtx, design_id: str, expected_head: str, doc: dict[str, Any]
) -> None:
    """appendVersion in designs.controller.ts: move the head only if it is still `expected_head`."""
    moved = await session.execute(
        update(Design)
        .where(Design.id == design_id, Design.org_id == ctx.org_id, Design.head_version_hash == expected_head)
        .values({Design.head_version: doc["version"], Design.head_version_hash: doc["versionHash"]})
        .execution_options(synchronize_session=False)
    )
    assert moved.rowcount == 1, "design head moved"  # type: ignore[attr-defined]
    session.add(
        DesignVersion(
            design_id=design_id,
            version=doc["version"],
            version_hash=doc["versionHash"],
            parent_version_hash=doc.get("parentVersionHash"),
            doc=js_clone(doc),
            created_by_id=ctx.user_id,
        )
    )
    await session.flush()


async def make_design(
    api: httpx.AsyncClient,
    headers: dict[str, str],
    database_url: str,
    engine_bridge_url: str,
    *,
    params: dict[str, Any] | None = None,
) -> MadeDesign:
    """makeDesign(h) from the TS e2e test: a project, a design (version 1) and a content version (2).

    The caller must be an Owner or Editor (dev headers default to Owner).
    """
    # The first authenticated request creates the org (30 free credits) and the user.
    me = await api.get("/rfqs", headers=headers)
    assert me.status_code == 200, me.text
    ctx = RequestCtx(user_id=headers["x-user-id"], org_id=headers["x-org-id"], role="Owner", is_admin=False)
    template, design_params = STE["templateCode"], dict(params or STE["params"])
    engine = HttpEngineClient(engine_bridge_url)
    try:
        async with sessions_for(database_url) as sessions:
            # AFTER-MERGE(prompt 7): use the real route (POST /projects)
            async with sessions() as session, session.begin():
                org = await session.get(Org, ctx.org_id)
                assert org is not None
                plan = PLANS[org.plan_code]
                await advisory_xact_lock(session, "projects:" + ctx.org_id)
                count = await session.scalar(select(func.count()).where(Project.org_id == ctx.org_id))
                assert (count or 0) < plan["maxProjects"], "project limit reached"
                project = Project(org_id=ctx.org_id, name="Masala box")
                session.add(project)
                await session.flush()
                await audit(session, ctx, "project.create", "Project", project.id)
            # AFTER-MERGE(prompt 7): use the real route (POST /projects/:id/designs)
            assert lookup_substrate(STE["substrate"]) is not None
            inst = await engine.instantiate(template, design_params)
            assert not [i for i in inst.issues if i["severity"] == "error"], inst.issues
            async with sessions() as session, session.begin():
                design = Design(
                    project_id=project.id,
                    org_id=ctx.org_id,
                    template_code=template,
                    head_version=0,
                    head_version_hash="",
                )
                session.add(design)
                await session.flush()
                v1 = create_design_document(
                    design.id, project.id, template, design_params, STE["substrate"], STE["gsm"]
                )
                await _append_version(session, ctx, design.id, "", v1)
                await audit(
                    session, ctx, "design.create", "Design", design.id, {"versionHash": v1["versionHash"]}
                )

            # AFTER-MERGE(prompt 7): use the real route (POST /designs/:id/versions with PANELS)
            def put_panels(doc: dict[str, Any]) -> None:
                doc["panels"] = js_clone(PANELS)

            # The route reads the head back from the database (keys in jsonb's order).
            async with sessions() as session:
                head = await session.scalar(
                    select(DesignVersion.doc).where(
                        DesignVersion.design_id == design.id, DesignVersion.version_hash == v1["versionHash"]
                    )
                )
            v2 = bump_version(head, put_panels)
            assert lookup_substrate(v2["materials"]["substrate"]) is not None
            inst = await engine.instantiate(v2["templateCode"], v2["params"])
            assert not [i for i in inst.issues if i["severity"] == "error"], inst.issues
            known = {panel["id"] for panel in inst.graph["panels"]}
            assert all(p["panelId"] in known for p in v2["panels"])
            async with sessions() as session, session.begin():
                await _append_version(session, ctx, design.id, v1["versionHash"], v2)
                await audit(
                    session, ctx, "design.version", "Design", design.id,
                    {"versionHash": v2["versionHash"], "parent": v2["parentVersionHash"]},
                )  # fmt: skip
    finally:
        await engine.aclose()
    return MadeDesign(project.id, design.id, v1["versionHash"], v2["versionHash"])


async def add_version(
    database_url: str, design: MadeDesign, user_id: str, org_id: str, parent: str, params: dict[str, Any]
) -> str:
    """POST /designs/:id/versions with PANELS and new params, on top of `parent`. Returns the new hash."""
    ctx = RequestCtx(user_id=user_id, org_id=org_id, role="Owner", is_admin=False)
    # AFTER-MERGE(prompt 7): use the real route (POST /designs/:id/versions)
    async with sessions_for(database_url) as sessions, sessions() as session, session.begin():
        head = await session.scalar(
            select(DesignVersion.doc).where(
                DesignVersion.design_id == design.design_id, DesignVersion.version_hash == parent
            )
        )
        assert head is not None

        def change(doc: dict[str, Any]) -> None:
            doc["panels"] = js_clone(PANELS)
            doc["params"] = dict(params)

        nxt = bump_version(head, change)
        await _append_version(session, ctx, design.design_id, parent, nxt)
        await audit(
            session, ctx, "design.version", "Design", design.design_id,
            {"versionHash": nxt["versionHash"], "parent": nxt["parentVersionHash"]},
        )  # fmt: skip
    return nxt["versionHash"]


async def credits(database_url: str, org_id: str) -> int:
    """The org's credit balance: what GET /billing reports as `credits`."""
    # AFTER-MERGE(prompt 7): use the real route (GET /billing -> credits)
    async with sessions_for(database_url) as sessions, sessions() as session:
        return await ledger.balance(session, org_id)


async def audit_events(database_url: str, org_id: str) -> list[AuditEvent]:
    """The org's audit events, newest first, at most 200: what GET /audit returns."""
    # AFTER-MERGE(prompt 7): use the real route (GET /audit)
    async with sessions_for(database_url) as sessions, sessions() as session:
        query = (
            select(AuditEvent).where(AuditEvent.org_id == org_id).order_by(AuditEvent.seq.desc()).limit(200)
        )
        return list((await session.execute(query)).scalars())


async def funnel_counts(database_url: str, org_id: str) -> dict[str, int]:
    """`counts` from GET /analytics/funnel."""
    # AFTER-MERGE(prompt 7): use the real route (GET /analytics/funnel -> counts)
    async with sessions_for(database_url) as sessions, sessions() as session:

        async def count(query: Any) -> int:
            return int(await session.scalar(query) or 0)

        return {
            "projects": await count(select(func.count()).where(Project.org_id == org_id)),
            "designs": await count(select(func.count()).where(Design.org_id == org_id)),
            "exports": await count(select(func.count()).where(Export.org_id == org_id)),
            "rfqs": await count(select(func.count()).where(Rfq.org_id == org_id)),
            "quotes": await count(
                select(func.count()).select_from(Quote).join(Rfq).where(Rfq.org_id == org_id)
            ),
            "orders": await count(select(func.count()).where(OrderRow.org_id == org_id)),
        }
