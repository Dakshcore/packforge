"""The marketplace routes (app/routers/marketplace.py) over HTTP, against a real Postgres.

The first test is "marketplace: verify needs both gates, then RFQ -> quote ->
sample -> order -> escrow" from apps/api/test/e2e.test.mjs, step for step.
The others cover what it does not: every error path and response shape in
CONTRACT.md section 5.7, the org-ownership checks, the per-entity locks under
concurrent requests, and the TS oddities kept on purpose (each test says
which PORTING_NOTES.md entry it pins).

Where the TS test sets REGISTRY_LOOKUP=stub in the middle of the run, this
one builds a second client with `api_factory(registry_lookup="stub")` on the
same database: settings are read once, at startup.
"""

import asyncio
import re
from collections.abc import AsyncIterator
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx
import pytest
from sqlalchemy import select

from app.db.models import AuditEvent, Factory, Quote, Rfq, SampleOrder
from app.db.models import ProductionOrder as OrderRow
from app.routers import marketplace
from app.services.registry import registry_lookup
from tests.conftest import ApiFactory
from tests.design_setup import MadeDesign, add_version, audit_events, funnel_counts, make_design, sessions_for
from tests.helpers import make_settings, who

FACTORY: dict[str, Any] = {
    "legalName": "Capital Cartons Pvt Ltd",
    "gstin": "07AAECC1234E1Z5",
    "udyamReg": "UDYAM-DL-09-0012345",
    "location": {"lat": 28.61, "lng": 77.21, "city": "New Delhi", "state": "Delhi"},
    "processes": ["offset", "digital"],
    "substrates": ["SBS", "KRAFT"],
    "maxSheetSizeMm": {"w": 720, "h": 1020},
    "minQty": 500,
    "certifications": ["ISO-9001"],
    "finishes": ["foil", "spot-uv"],
    "leadTimeDays": 12,
    "capacityPerMonth": 400000,
    "dielineFamilies": ["tuck-end"],
}
MATCH: dict[str, Any] = {
    "process": "offset",
    "substrate": "SBS",
    "sheetW": 500,
    "sheetH": 700,
    "qty": 1000,
    "dielineFamily": "tuck-end",
}
QUOTE: dict[str, Any] = {
    "unitPriceInr": 12.5,
    "toolingCostInr": 4000,
    "leadTimeDays": 14,
    "sampleCostInr": 500,
    "terms": "50% advance",
}
DEADLINE = "2027-01-31T00:00:00.000Z"
MILESTONES = ["artwork-approved", "plates-made", "printing", "finishing", "qc", "dispatched"]

BUYER = who("u-b", "org-b")
FAC = who("u-f", "org-f")
FAC2 = who("u-g", "org-g")
ADMIN = who("admin1", "org-platform")
OTHER = who("u-z", "org-z")

FACTORY_KEYS = [
    "id", "legalName", "gstin", "udyamReg", "location", "processes", "substrates", "maxSheetSizeMm",
    "minQty", "certifications", "finishes", "leadTimeDays", "rating", "capacityPerMonth",
    "dielineFamilies", "onboardingSource", "status",
]  # fmt: skip
RFQ_KEYS = ["id", "designVersionHash", "qty", "deadlineIso", "questions", "invitedFactoryIds", "status"]
QUOTE_KEYS = [
    "id", "rfqId", "factoryId", "unitPriceInr", "toolingCostInr", "leadTimeDays", "sampleCostInr",
    "terms", "status",
]  # fmt: skip
ORDER_KEYS = ["id", "quoteId", "designVersionHash", "qty", "escrowStatus", "milestonesCompleted"]


def shape_a(status: int, message: str) -> dict[str, Any]:
    reasons = {
        400: "Bad Request",
        403: "Forbidden",
        404: "Not Found",
        409: "Conflict",
        422: "Unprocessable Entity",
    }
    return {"message": message, "error": reasons[status], "statusCode": status}


def shape_b(status: int, message: str) -> dict[str, Any]:
    return {"statusCode": status, "message": message}


def factory_body(n: int = 0, **changes: Any) -> dict[str, Any]:
    """FACTORY with its own GSTIN and Udyam number (n = 0 is FACTORY's own)."""
    return {
        **FACTORY,
        "gstin": f"07AAECC{1234 + n}E1Z5",
        "udyamReg": f"UDYAM-DL-09-{12345 + n:07d}",
        **changes,
    }


async def onboard(api: httpx.AsyncClient, headers: dict[str, str], n: int = 0, verify: bool = True) -> str:
    """Sign a factory up (and verify it, which needs the registry stub). Returns its id."""
    res = await api.post("/factories", headers=headers, json=factory_body(n))
    assert res.status_code == 201, res.text
    if verify:
        ver = await api.post(
            f"/admin/factories/{res.json()['id']}/verify", headers=ADMIN, json={"docsChecked": True}
        )
        assert ver.status_code == 200, ver.text
    await asyncio.sleep(0.002)  # createdAt has millisecond precision: keep "oldest first" unambiguous
    return res.json()["id"]


@pytest.fixture
async def market(api_factory: ApiFactory, engine_bridge_url: str) -> AsyncIterator[httpx.AsyncClient]:
    """The app with the registry stub (factories can be verified) and the engine bridge (designs)."""
    async with api_factory(engine_bridge_url=engine_bridge_url, registry_lookup="stub") as client:
        yield client


@pytest.fixture
async def stub_api(api_factory: ApiFactory) -> AsyncIterator[httpx.AsyncClient]:
    """The app with the registry stub and no engine."""
    async with api_factory(registry_lookup="stub") as client:
        yield client


@dataclass(frozen=True)
class Deal:
    design: MadeDesign
    factory_id: str  # owned by FAC's org, verified
    rfq_id: str  # BUYER's, factory invited
    quote_id: str  # the factory's submitted quote


async def make_deal(api: httpx.AsyncClient, tables_url: str, engine_bridge_url: str) -> Deal:
    fid = await onboard(api, FAC)
    d = await make_design(api, BUYER, tables_url, engine_bridge_url)
    rfq = await api.post(
        "/rfqs", headers=BUYER, json={"designId": d.design_id, "qty": 2000, "deadlineIso": DEADLINE}
    )
    assert rfq.status_code == 201, rfq.text
    rid = rfq.json()["id"]
    assert (
        await api.post(f"/rfqs/{rid}/invite", headers=BUYER, json={"factoryIds": [fid]})
    ).status_code == 200
    q = await api.post(f"/rfqs/{rid}/quotes", headers=FAC, json={"factoryId": fid, **QUOTE})
    assert q.status_code == 201, q.text
    return Deal(d, fid, rid, q.json()["id"])


@pytest.fixture
async def deal(market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str) -> Deal:
    return await make_deal(market, tables_url, engine_bridge_url)


async def awarded(api: httpx.AsyncClient, deal: Deal) -> str:
    """Award the deal's quote; returns the production order's id."""
    aw = await api.post(f"/quotes/{deal.quote_id}/award", headers=BUYER)
    assert aw.status_code == 201, aw.text
    return aw.json()["order"]["id"]


async def rows[M](tables_url: str, model: type[M], *where: Any) -> list[M]:
    async with sessions_for(tables_url) as sessions, sessions() as session:
        return list((await session.execute(select(model).where(*where))).scalars())


# --- the TS e2e test, ported ---


async def test_marketplace_verify_rfq_quote_sample_order_escrow(
    api_factory: ApiFactory, engine_bridge_url: str, tables_url: str
) -> None:
    buyer, fac, admin, other = BUYER, FAC, ADMIN, OTHER
    async with api_factory(engine_bridge_url=engine_bridge_url) as api:
        assert (
            await api.post("/factories", headers=fac, json={**FACTORY, "gstin": "BAD"})
        ).status_code == 422
        f = await api.post("/factories", headers=fac, json=FACTORY)
        assert f.status_code == 201, f.text
        assert f.json()["status"] == "pending"
        assert (await api.post("/factories", headers=other, json=FACTORY)).status_code == 409
        fid = f.json()["id"]

        # B8: with no live registry lookup the factory cannot be verified.
        verify_url = f"/admin/factories/{fid}/verify"
        assert (await api.post(verify_url, headers=fac, json={"docsChecked": True})).status_code == 403
        refused = await api.post(verify_url, headers=admin, json={"docsChecked": True})
        assert refused.status_code == 503
        assert refused.json()["registryLookup"]["state"] == "NOT_RUN"
        assert (await api.post("/match", headers=buyer, json=MATCH)).json() == []
        assert len((await api.get("/factories", headers=buyer)).json()) == 0

    # The stub is ignored in production...
    reg = SimpleNamespace(
        gstin=FACTORY["gstin"], udyam_reg=FACTORY["udyamReg"], legal_name=FACTORY["legalName"]
    )
    production = registry_lookup(make_settings(registry_lookup="stub", node_env="production"))
    assert (await production.lookup(reg))["state"] == "NOT_RUN"
    # ...and outside it the admin document check is still required.
    async with api_factory(engine_bridge_url=engine_bridge_url, registry_lookup="stub") as api:
        assert (await api.post(verify_url, headers=admin, json={"docsChecked": False})).status_code == 409
        ver = await api.post(verify_url, headers=admin, json={"docsChecked": True})
        assert ver.status_code == 200, ver.text
        assert ver.json()["factory"]["status"] == "verified"
        assert ver.json()["registryLookup"]["source"] == "stub"

    async with api_factory(engine_bridge_url=engine_bridge_url) as api:
        m = await api.post(
            "/match", headers=buyer, json={**MATCH, "near": {"lat": 28.7, "lng": 77.1, "radiusKm": 100}}
        )
        assert m.status_code == 200
        assert len(m.json()) == 1
        assert m.json()[0]["eligible"] is True
        assert isinstance(m.json()[0]["explanation"], str)

        d = await make_design(api, buyer, tables_url, engine_bridge_url)
        rfq = await api.post(
            "/rfqs", headers=buyer, json={"designId": d.design_id, "qty": 2000, "deadlineIso": DEADLINE}
        )
        assert rfq.status_code == 201, rfq.text
        assert rfq.json()["designVersionHash"] == d.v2
        rid = rfq.json()["id"]
        quote = {"factoryId": fid, **QUOTE}
        assert (
            await api.post(f"/rfqs/{rid}/quotes", headers=fac, json=quote)
        ).status_code == 409  # not invited yet
        assert (
            await api.post(f"/rfqs/{rid}/invite", headers=buyer, json={"factoryIds": ["nope"]})
        ).status_code == 422
        assert (await api.get(f"/rfqs/{rid}", headers=fac)).status_code == 404
        invited = await api.post(f"/rfqs/{rid}/invite", headers=buyer, json={"factoryIds": [fid]})
        assert invited.json()["status"] == "invited"
        assert (await api.get(f"/rfqs/{rid}", headers=fac)).status_code == 200
        assert (await api.post(f"/rfqs/{rid}/quotes", headers=other, json=quote)).status_code == 403
        q = await api.post(f"/rfqs/{rid}/quotes", headers=fac, json=quote)
        assert q.status_code == 201, q.text
        assert (await api.post(f"/rfqs/{rid}/quotes", headers=fac, json=quote)).status_code == 409
        qid = q.json()["id"]

        s = await api.post(f"/quotes/{qid}/sample", headers=buyer, json={"address": "12 MG Road, Pune"})
        assert s.status_code == 201, s.text
        sid = s.json()["id"]
        assert (await api.post(f"/samples/{sid}/deliver", headers=buyer)).status_code == 409
        tracking = {"trackingCode": "TRK1"}
        assert (await api.post(f"/samples/{sid}/ship", headers=buyer, json=tracking)).status_code == 403
        assert (await api.post(f"/samples/{sid}/ship", headers=fac, json=tracking)).json()[
            "status"
        ] == "shipped"
        assert (await api.post(f"/samples/{sid}/deliver", headers=buyer)).json()["status"] == "delivered"

        assert (await api.post(f"/quotes/{qid}/award", headers=fac)).status_code == 404
        aw = await api.post(f"/quotes/{qid}/award", headers=buyer)
        assert aw.status_code == 201, aw.text
        assert aw.json()["order"]["designVersionHash"] == d.v2
        assert aw.json()["order"]["commissionInr"] == 1250  # 5% of 12.5 x 2000
        assert (await api.post(f"/quotes/{qid}/award", headers=buyer)).status_code == 409
        oid = aw.json()["order"]["id"]

        async def step(ms: str) -> httpx.Response:
            return await api.post(f"/orders/{oid}/milestones", headers=fac, json={"milestone": ms})

        assert (await api.post(f"/orders/{oid}/escrow/release", headers=buyer)).status_code == 409
        assert (await api.post(f"/orders/{oid}/escrow/fund", headers=fac)).status_code == 404
        assert (await api.post(f"/orders/{oid}/escrow/fund", headers=buyer)).json()[
            "escrowStatus"
        ] == "funded"
        assert (await api.post(f"/orders/{oid}/escrow/fund", headers=buyer)).status_code == 409
        assert (await step("printing")).status_code == 409  # out of order
        assert (await step("artwork-approved")).status_code == 200
        plates = await api.post(f"/orders/{oid}/milestones", headers=buyer, json={"milestone": "plates-made"})
        assert plates.status_code == 403
        assert (await api.post(f"/orders/{oid}/escrow/release", headers=buyer)).status_code == 409
        for ms in MILESTONES[1:]:
            assert (await step(ms)).status_code == 200, ms
        rel = await api.post(f"/orders/{oid}/escrow/release", headers=buyer)
        assert rel.json()["escrowStatus"] == "released"
        assert len((await api.get(f"/orders/{oid}", headers=fac)).json()["milestonesCompleted"]) == 6
        assert (await api.get(f"/orders/{oid}", headers=other)).status_code == 404

    funnel = await funnel_counts(tables_url, "org-b")
    assert funnel == {"projects": 1, "designs": 1, "exports": 0, "rfqs": 1, "quotes": 1, "orders": 1}
    log = [e.action for e in await audit_events(tables_url, "org-b")]
    for action in ["quote.award", "order.escrow.fund", "order.escrow.release"]:
        assert action in log, action


# --- POST /factories ---


async def test_onboarding_response_and_stored_row(api: httpx.AsyncClient, tables_url: str) -> None:
    res = await api.post("/factories", headers=FAC, json=FACTORY)
    assert res.status_code == 201
    body = res.json()
    assert list(body) == FACTORY_KEYS  # no description: it was not given
    assert body["location"] == FACTORY["location"]
    assert body["maxSheetSizeMm"] == {"w": 720, "h": 1020}
    assert (body["rating"], body["onboardingSource"], body["status"]) == (0, "self", "pending")
    [row] = await rows(tables_url, Factory, Factory.id == body["id"])
    assert (row.org_id, row.description, row.registry_lookup, row.verified_at) == ("org-f", None, None, None)
    assert await audit_events(tables_url, "org-f") == []  # sign-ups are not audited


async def test_onboarding_defaults_and_description(api: httpx.AsyncClient) -> None:
    body = factory_body(1, description="Folding cartons since 1998")
    del body["certifications"], body["finishes"]
    res = (await api.post("/factories", headers=FAC, json=body)).json()
    assert (res["certifications"], res["finishes"]) == ([], [])
    assert list(res)[-1] == "description"
    assert res["description"] == "Folding cartons since 1998"
    # An empty description is stored but, being falsy, left out of the response.
    empty = (await api.post("/factories", headers=FAC, json=factory_body(2, description=""))).json()
    assert "description" not in empty


@pytest.mark.parametrize(
    "changes",
    [
        {"legalName": ""},
        {"processes": []},
        {"processes": ["laser"]},
        {"substrates": []},
        {"location": {**FACTORY["location"], "lat": 91}},
        {"location": {**FACTORY["location"], "lng": -180.5}},
        {"location": {**FACTORY["location"], "city": ""}},
        {"maxSheetSizeMm": {"w": 0, "h": 10}},
        {"minQty": 1.5},
        {"leadTimeDays": 0},
        {"capacityPerMonth": -1},
        {"dielineFamilies": []},
        {"description": None},
        {"gstin": 15},
    ],
)
async def test_onboarding_validation_comes_before_the_role(
    api: httpx.AsyncClient, changes: dict[str, Any]
) -> None:
    res = await api.post("/factories", headers=who("u-fv", "org-f", "Viewer"), json={**FACTORY, **changes})
    assert res.status_code == 400
    assert res.json()["message"] == "validation failed"


async def test_onboarding_errors(api: httpx.AsyncClient) -> None:
    viewer = await api.post("/factories", headers=who("u-fv", "org-f", "Viewer"), json=FACTORY)
    assert viewer.json() == shape_a(403, "Viewers have read-only access")
    bad = await api.post("/factories", headers=FAC, json={**FACTORY, "gstin": "BAD", "udyamReg": "UDYAM-1"})
    assert bad.status_code == 422
    assert bad.json() == {
        "message": "registration format invalid",
        "issues": [
            "GSTIN format invalid (expected 15 chars: 2-digit state + PAN + entity + Z + checksum)",
            "Udyam format invalid (expected UDYAM-XX-00-0000000)",
        ],
    }
    assert (await api.post("/factories", headers=FAC, json=FACTORY)).status_code == 201
    again = await api.post("/factories", headers=OTHER, json={**FACTORY, "udyamReg": "UDYAM-DL-09-7654321"})
    assert again.json() == shape_b(409, "a factory with this GSTIN is already registered")


async def test_two_sign_ups_with_one_gstin_at_once_give_a_500(
    api: httpx.AsyncClient, tables_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PORTING_NOTES.md prompt 0 note 7: the GSTIN check takes no lock, so a race hits the unique key."""
    read = marketplace._first

    async def slow(*args: Any) -> Any:
        found = await read(*args)
        await asyncio.sleep(0.1)  # both requests have checked before either inserts
        return found

    monkeypatch.setattr(marketplace, "_first", slow)
    results = await asyncio.gather(
        api.post("/factories", headers=FAC, json=FACTORY), api.post("/factories", headers=OTHER, json=FACTORY)
    )
    assert sorted(r.status_code for r in results) == [201, 500]
    assert len(await rows(tables_url, Factory)) == 1


# --- GET /factories ---


async def test_factory_list_visibility(stub_api: httpx.AsyncClient) -> None:
    verified = await onboard(stub_api, FAC, 0)
    pending_f = await onboard(stub_api, FAC, 1, verify=False)
    pending_g = await onboard(stub_api, FAC2, 2, verify=False)

    async def ids(headers: dict[str, str]) -> list[str]:
        res = await stub_api.get("/factories", headers=headers)
        assert res.status_code == 200
        return [f["id"] for f in res.json()]

    assert await ids(BUYER) == [verified]
    assert await ids(FAC) == [verified, pending_f]  # oldest first
    assert await ids(FAC2) == [verified, pending_g]
    assert await ids(ADMIN) == [verified, pending_f, pending_g]
    assert await ids(who("u-b-view", "org-b", "Viewer")) == [verified]  # members may read
    listed = (await stub_api.get("/factories", headers=BUYER)).json()[0]
    assert list(listed) == FACTORY_KEYS and listed["status"] == "verified"


# --- POST /admin/factories/:id/verify ---


async def test_verify_without_a_registry_lookup_is_503(api: httpx.AsyncClient, tables_url: str) -> None:
    fid = await onboard(api, FAC, verify=False)
    res = await api.post(f"/admin/factories/{fid}/verify", headers=ADMIN, json={"docsChecked": True})
    assert res.status_code == 503
    body = res.json()
    assert list(body) == ["message", "registryLookup"]
    assert body["message"] == "cannot verify: live GSTIN/Udyam lookup is not implemented"
    lookup = body["registryLookup"]
    assert list(lookup) == ["state", "source", "detail", "checkedAtIso"]
    assert (lookup["state"], lookup["source"]) == ("NOT_RUN", "none")
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", lookup["checkedAtIso"])
    [row] = await rows(tables_url, Factory)
    assert row.status == "pending" and row.registry_lookup is None


async def test_verify_records_the_lookup_and_audits_under_the_admins_org(
    stub_api: httpx.AsyncClient, tables_url: str
) -> None:
    fid = await onboard(stub_api, FAC, verify=False)
    res = await stub_api.post(f"/admin/factories/{fid}/verify", headers=ADMIN, json={"docsChecked": True})
    assert res.status_code == 200
    body = res.json()
    assert list(body) == ["factory", "registryLookup"]
    assert list(body["factory"]) == FACTORY_KEYS
    assert body["registryLookup"]["state"] == "CONFIRMED"
    [row] = await rows(tables_url, Factory)
    assert row.status == "verified"
    assert row.registry_lookup == body["registryLookup"]
    assert row.verified_by_admin_id == "admin1" and row.verified_at is not None
    # PORTING_NOTES.md prompt 0 note 4: the factory's org never sees this event.
    assert await audit_events(tables_url, "org-f") == []
    [event] = await audit_events(tables_url, "org-platform")
    assert (event.action, event.actor_id, event.entity_type, event.entity_id) == (
        "factory.verify",
        "admin1",
        "Factory",
        fid,
    )
    assert event.data == {"registryLookup": body["registryLookup"]}
    # adminVerify does not look at the current status: verifying again works (and is audited again).
    again = await stub_api.post(f"/admin/factories/{fid}/verify", headers=ADMIN, json={"docsChecked": True})
    assert again.status_code == 200
    assert len(await audit_events(tables_url, "org-platform")) == 2


async def test_verify_errors(stub_api: httpx.AsyncClient, tables_url: str) -> None:
    fid = await onboard(stub_api, FAC, verify=False)
    url = f"/admin/factories/{fid}/verify"
    assert (await stub_api.post(url, headers=ADMIN, json={})).status_code == 400
    assert (await stub_api.post(url, headers=ADMIN, json={"docsChecked": "yes"})).status_code == 400
    assert (await stub_api.post(url, headers=FAC, json={"docsChecked": True})).json() == shape_a(
        403, "platform admin only"
    )
    missing = await stub_api.post("/admin/factories/nope/verify", headers=ADMIN, json={"docsChecked": True})
    assert missing.json() == shape_a(404, "factory not found")
    unchecked = await stub_api.post(url, headers=ADMIN, json={"docsChecked": False})
    assert unchecked.json() == shape_a(409, "admin must complete document check first")
    # A malformed registration can only come from the database (sign-up refuses it).
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        row = await session.get(Factory, fid)
        assert row is not None
        row.gstin = "07AAECC1234E1X5"
    bad = await stub_api.post(url, headers=ADMIN, json={"docsChecked": True})
    assert bad.json() == shape_a(
        409,
        "cannot verify: GSTIN format invalid"
        " (expected 15 chars: 2-digit state + PAN + entity + Z + checksum)",
    )


# --- POST /match ---


async def test_match_scores_every_verified_factory(stub_api: httpx.AsyncClient) -> None:
    near = await onboard(stub_api, FAC, 0)
    await onboard(stub_api, FAC2, 1, verify=False)  # pending: never matched
    res = await stub_api.post("/match", headers=who("u-m", "org-m", "Viewer"), json=MATCH)  # any member
    assert res.status_code == 200
    [m] = res.json()
    assert list(m) == ["factory", "score", "eligible", "reasons", "disqualifications", "explanation"]
    assert m["factory"]["id"] == near
    assert m["eligible"] is True and m["disqualifications"] == []
    # Without `near` every factory gets geoFit 0.5 (PORTING_NOTES.md 4b oddity 4).
    unfit = await stub_api.post("/match", headers=BUYER, json={**MATCH, "process": "flexo", "qty": 100})
    assert unfit.json()[0]["eligible"] is False
    assert unfit.json()[0]["disqualifications"]


async def test_match_with_an_infinite_location_gives_a_null_score(stub_api: httpx.AsyncClient) -> None:
    """PORTING_NOTES.md 4b oddity 3: 1e400 (Infinity) passes z.number(); the score is NaN, written as null."""
    await onboard(stub_api, FAC)
    body = '{"process":"offset","substrate":"SBS","sheetW":500,"sheetH":700,"qty":1000,'
    body += '"dielineFamily":"tuck-end","near":{"lat":1e400,"lng":0,"radiusKm":100}}'
    res = await stub_api.post("/match", headers={**BUYER, "content-type": "application/json"}, content=body)
    assert res.status_code == 200
    assert res.json()[0]["score"] is None
    assert "NaNkm from your location" in res.json()[0]["reasons"]


@pytest.mark.parametrize(
    "changes",
    [{"process": "laser"}, {"substrate": ""}, {"sheetW": 0}, {"qty": 2.5}, {"near": {"lat": 1, "lng": 2}}],
)
async def test_match_validation(api: httpx.AsyncClient, changes: dict[str, Any]) -> None:
    assert (await api.post("/match", headers=BUYER, json={**MATCH, **changes})).status_code == 400


# --- RFQs ---


async def test_create_rfq_response_defaults_and_pinning(
    market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(market, BUYER, tables_url, engine_bridge_url)
    res = await market.post(
        "/rfqs", headers=BUYER, json={"designId": d.design_id, "qty": 2000, "deadlineIso": "x"}
    )
    assert res.status_code == 201
    body = res.json()
    assert list(body) == RFQ_KEYS  # no targetUnitPriceInr: not given
    assert (body["status"], body["questions"], body["invitedFactoryIds"]) == ("draft", [], [])
    assert body["designVersionHash"] == d.v2
    pinned = await market.post(
        "/rfqs",
        headers=BUYER,
        json={
            "designId": d.design_id, "designVersionHash": d.v1, "qty": 10, "deadlineIso": DEADLINE,
            "targetUnitPriceInr": 9.5, "questions": ["Matte or gloss?"],
        },
    )  # fmt: skip
    assert pinned.status_code == 201
    assert list(pinned.json()) == [*RFQ_KEYS, "targetUnitPriceInr"]
    assert (pinned.json()["designVersionHash"], pinned.json()["targetUnitPriceInr"]) == (d.v1, 9.5)
    [row] = await rows(tables_url, Rfq, Rfq.id == pinned.json()["id"])
    assert (row.org_id, row.design_id) == ("org-b", d.design_id)
    # A newer head does not move an RFQ (Law #7).
    await add_version(tables_url, d, "u-b", "org-b", d.v2, {"L": 95, "W": 40, "H": 150})
    assert (await market.get(f"/rfqs/{body['id']}", headers=BUYER)).json()["designVersionHash"] == d.v2


async def test_create_rfq_errors(market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str) -> None:
    d = await make_design(market, BUYER, tables_url, engine_bridge_url)
    base = {"designId": d.design_id, "qty": 10, "deadlineIso": DEADLINE}
    for bad in (
        {**base, "qty": 0},
        {**base, "designId": ""},
        {**base, "targetUnitPriceInr": 0},
        {**base, "deadlineIso": ""},
    ):
        assert (
            await market.post("/rfqs", headers=who("u-bv", "org-b", "Viewer"), json=bad)
        ).status_code == 400
    viewer = await market.post("/rfqs", headers=who("u-bv", "org-b", "Viewer"), json=base)
    assert viewer.json() == shape_a(403, "Viewers have read-only access")
    other = await market.post("/rfqs", headers=OTHER, json=base)  # another org's design
    assert other.json() == shape_a(404, "design not found")
    version = await market.post("/rfqs", headers=BUYER, json={**base, "designVersionHash": "nope"})
    assert version.json() == shape_a(404, "design version not found")


async def test_rfq_list_is_the_callers_newest_first(
    market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    d = await make_design(market, BUYER, tables_url, engine_bridge_url)
    made = []
    for qty in (1, 2):
        made.append(
            (
                await market.post(
                    "/rfqs",
                    headers=BUYER,
                    json={"designId": d.design_id, "qty": qty, "deadlineIso": DEADLINE},
                )
            ).json()
        )
        await asyncio.sleep(0.005)
    assert (await market.get("/rfqs", headers=BUYER)).json() == [made[1], made[0]]
    assert (await market.get("/rfqs", headers=OTHER)).json() == []


async def test_rfq_visibility_and_quote_filtering(
    market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    deal = await make_deal(market, tables_url, engine_bridge_url)
    other_fid = await onboard(market, FAC2, 1)
    url = f"/rfqs/{deal.rfq_id}"
    assert (await market.get(url, headers=FAC2)).json() == shape_b(404, "rfq not found")  # not invited
    assert (await market.get("/rfqs/nope", headers=BUYER)).json() == shape_a(404, "rfq not found")
    # Invitations are closed once quoting has started (4b oddity 14), so add the second one directly.
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        rfq = await session.get(Rfq, deal.rfq_id)
        assert rfq is not None
        rfq.invited_factory_ids = [deal.factory_id, other_fid]
        session.add(Quote(rfq_id=deal.rfq_id, factory_id=other_fid, unit_price_inr=11, tooling_cost_inr=0,
                          lead_time_days=9, sample_cost_inr=0, terms="", status="submitted"))  # fmt: skip
    buyer_view = (await market.get(url, headers=BUYER)).json()
    assert list(buyer_view) == [*RFQ_KEYS, "quotes"]
    assert buyer_view["status"] == "quoting"
    assert sorted(q["factoryId"] for q in buyer_view["quotes"]) == sorted([deal.factory_id, other_fid])
    assert list(buyer_view["quotes"][0]) == QUOTE_KEYS
    fac_view = (await market.get(url, headers=who("u-f-view", "org-f", "Viewer"))).json()
    assert [q["factoryId"] for q in fac_view["quotes"]] == [deal.factory_id]
    assert [q["factoryId"] for q in (await market.get(url, headers=FAC2)).json()["quotes"]] == [other_fid]
    assert (await market.get(url, headers=OTHER)).status_code == 404


async def test_invite_errors(market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str) -> None:
    d = await make_design(market, BUYER, tables_url, engine_bridge_url)
    fid = await onboard(market, FAC, 0)
    pending = await onboard(market, FAC, 1, verify=False)
    rid = (
        await market.post(
            "/rfqs", headers=BUYER, json={"designId": d.design_id, "qty": 9, "deadlineIso": "x"}
        )
    ).json()["id"]
    url = f"/rfqs/{rid}/invite"
    assert (await market.post(url, headers=BUYER, json={"factoryIds": [""]})).status_code == 400
    viewer = await market.post(url, headers=who("u-bv", "org-b", "Viewer"), json={"factoryIds": [fid]})
    assert viewer.json() == shape_a(403, "Viewers have read-only access")
    assert (await market.post(url, headers=OTHER, json={"factoryIds": [fid]})).json() == shape_a(
        404, "rfq not found"
    )
    assert (
        await market.post("/rfqs/nope/invite", headers=BUYER, json={"factoryIds": [fid]})
    ).status_code == 404
    # Every id that is not a verified factory is named, repeats included.
    missing = await market.post(url, headers=BUYER, json={"factoryIds": [fid, "x", pending, "x"]})
    assert missing.json() == shape_b(422, f"not verified factories: x, {pending}, x")
    assert (await market.post(url, headers=BUYER, json={"factoryIds": []})).json() == shape_a(
        409, "invite at least one factory"
    )
    ok = await market.post(url, headers=BUYER, json={"factoryIds": [fid, fid]})
    assert ok.status_code == 200
    assert list(ok.json()) == RFQ_KEYS
    assert (ok.json()["status"], ok.json()["invitedFactoryIds"]) == ("invited", [fid])
    await market.post(f"/rfqs/{rid}/quotes", headers=FAC, json={"factoryId": fid, **QUOTE})
    late = await market.post(url, headers=BUYER, json={"factoryIds": [fid]})
    assert late.json() == shape_a(409, "cannot invite from status quoting")


async def test_quote_response_and_rfq_status(deal: Deal, market: httpx.AsyncClient, tables_url: str) -> None:
    [row] = await rows(tables_url, Quote, Quote.id == deal.quote_id)
    assert (row.status, row.unit_price_inr, row.terms) == ("submitted", 12.5, "50% advance")
    [rfq] = await rows(tables_url, Rfq, Rfq.id == deal.rfq_id)
    assert rfq.status == "quoting"
    quotes = (await market.get(f"/rfqs/{deal.rfq_id}", headers=FAC)).json()["quotes"]
    assert quotes == [{"id": deal.quote_id, "rfqId": deal.rfq_id, "factoryId": deal.factory_id, **QUOTE,
                       "status": "submitted"}]  # fmt: skip


async def test_quote_errors(market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str) -> None:
    d = await make_design(market, BUYER, tables_url, engine_bridge_url)
    fid = await onboard(market, FAC, 0)
    uninvited = await onboard(market, FAC, 1)
    rid = (
        await market.post(
            "/rfqs", headers=BUYER, json={"designId": d.design_id, "qty": 9, "deadlineIso": "x"}
        )
    ).json()["id"]
    await market.post(f"/rfqs/{rid}/invite", headers=BUYER, json={"factoryIds": [fid]})
    url = f"/rfqs/{rid}/quotes"
    for bad in (
        {**QUOTE},
        {"factoryId": fid, **QUOTE, "toolingCostInr": -1},
        {"factoryId": fid, **QUOTE, "leadTimeDays": 0},
    ):
        assert (await market.post(url, headers=who("u-fv", "org-f", "Viewer"), json=bad)).status_code == 400
    body = {"factoryId": fid, **QUOTE}
    assert (await market.post(url, headers=who("u-fv", "org-f", "Viewer"), json=body)).json() == shape_a(
        403, "Viewers have read-only access"
    )
    assert (await market.post("/rfqs/nope/quotes", headers=FAC, json=body)).json() == shape_a(
        404, "rfq not found"
    )
    assert (await market.post(url, headers=FAC, json={**body, "factoryId": "nope"})).json() == shape_a(
        404, "factory not found"
    )
    assert (await market.post(url, headers=OTHER, json=body)).json() == shape_a(
        403, "this factory belongs to another org"
    )
    assert (await market.post(url, headers=FAC, json={**body, "factoryId": uninvited})).json() == shape_a(
        409, "factory was not invited"
    )
    assert (await market.post(url, headers=FAC, json={**body, "unitPriceInr": 0})).json() == shape_a(
        409, "unit price must be positive"
    )
    terms_default = {k: v for k, v in body.items() if k != "terms"}
    first = await market.post(url, headers=FAC, json=terms_default)
    assert first.status_code == 201 and first.json()["terms"] == ""
    assert list(first.json()) == QUOTE_KEYS
    assert (await market.post(url, headers=FAC, json=body)).json() == shape_b(
        409, "this factory already quoted on the rfq"
    )


# --- award ---


async def test_award_creates_the_order_rejects_the_rest_and_audits(
    deal: Deal, market: httpx.AsyncClient, tables_url: str
) -> None:
    fid2 = await onboard(market, FAC2, 1)
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        rfq = await session.get(Rfq, deal.rfq_id)
        assert rfq is not None
        rfq.invited_factory_ids = [deal.factory_id, fid2]
    q2 = await market.post(f"/rfqs/{deal.rfq_id}/quotes", headers=FAC2, json={"factoryId": fid2, **QUOTE})
    assert q2.status_code == 201
    res = await market.post(f"/quotes/{deal.quote_id}/award", headers=who("u-b-ed", "org-b", "Editor"))
    assert res.status_code == 201
    body = res.json()
    assert list(body) == ["rfq", "order"]
    assert list(body["rfq"]) == [*RFQ_KEYS]  # the domain's copy, id overwritten in place
    assert body["rfq"]["status"] == "awarded"
    assert list(body["order"]) == [*ORDER_KEYS, "commissionInr"]
    order = body["order"]
    assert (order["quoteId"], order["designVersionHash"], order["qty"]) == (
        deal.quote_id,
        deal.design.v2,
        2000,
    )
    assert (order["escrowStatus"], order["milestonesCompleted"], order["commissionInr"]) == ("none", [], 1250)
    statuses = {q.id: q.status for q in await rows(tables_url, Quote)}
    assert statuses == {deal.quote_id: "accepted", q2.json()["id"]: "rejected"}
    [row] = await rows(tables_url, OrderRow)
    assert (row.id, row.org_id, row.factory_id, row.commission_inr) == (
        order["id"],
        "org-b",
        deal.factory_id,
        1250,
    )
    [event] = [e for e in await audit_events(tables_url, "org-b") if e.action == "quote.award"]
    assert (event.actor_id, event.entity_type, event.entity_id) == ("u-b-ed", "ProductionOrder", order["id"])
    assert event.data == {
        "quoteId": deal.quote_id,
        "designVersionHash": deal.design.v2,
        "commissionInr": 1250,
    }
    # The rejected quote cannot be awarded either: the RFQ check comes first.
    late = await market.post(f"/quotes/{q2.json()['id']}/award", headers=BUYER)
    assert late.json() == shape_a(409, "rfq already awarded")


async def test_award_errors(deal: Deal, market: httpx.AsyncClient, tables_url: str) -> None:
    url = f"/quotes/{deal.quote_id}/award"
    viewer = await market.post(url, headers=who("u-bv", "org-b", "Viewer"))
    assert viewer.json() == shape_a(403, "Viewers have read-only access")
    assert (await market.post("/quotes/nope/award", headers=BUYER)).json() == shape_a(404, "quote not found")
    # Another org (even the quoting factory's) gets the same 404: the RFQ is looked up with the caller's org.
    assert (await market.post(url, headers=FAC)).json() == shape_a(404, "quote not found")
    assert (await market.post(url, headers=OTHER)).json() == shape_a(404, "quote not found")
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        rfq = await session.get(Rfq, deal.rfq_id)
        assert rfq is not None
        rfq.status = "closed"
    assert (await market.post(url, headers=BUYER)).json() == shape_a(409, "rfq already closed")
    assert await rows(tables_url, OrderRow) == []


async def test_award_with_an_infinite_price_stores_an_infinite_commission(
    market: httpx.AsyncClient, tables_url: str, engine_bridge_url: str
) -> None:
    """PORTING_NOTES.md 4b oddity 13: 1e400 passes the quote checks; the API writes Infinity as null."""
    fid = await onboard(market, FAC)
    d = await make_design(market, BUYER, tables_url, engine_bridge_url)
    rid = (
        await market.post(
            "/rfqs", headers=BUYER, json={"designId": d.design_id, "qty": 10, "deadlineIso": "x"}
        )
    ).json()["id"]
    await market.post(f"/rfqs/{rid}/invite", headers=BUYER, json={"factoryIds": [fid]})
    # JSON can carry 1e400 but Python's json module cannot write it, so the body is written by hand.
    raw = (
        '{"factoryId":"'
        + fid
        + '","unitPriceInr":1e400,"toolingCostInr":0,"leadTimeDays":1,"sampleCostInr":0}'
    )
    q = await market.post(
        f"/rfqs/{rid}/quotes", headers={**FAC, "content-type": "application/json"}, content=raw
    )
    assert q.status_code == 201
    assert q.json()["unitPriceInr"] is None
    aw = await market.post(f"/quotes/{q.json()['id']}/award", headers=BUYER)
    assert aw.status_code == 201
    assert aw.json()["order"]["commissionInr"] is None
    [row] = await rows(tables_url, OrderRow)
    assert row.commission_inr == float("inf")


async def test_concurrent_awards_on_one_rfq_award_once(
    deal: Deal, market: httpx.AsyncClient, tables_url: str
) -> None:
    """The "rfq:<id>" lock: ten awards at once, on two different quotes of one RFQ, give one order."""
    fid2 = await onboard(market, FAC2, 1)
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        rfq = await session.get(Rfq, deal.rfq_id)
        assert rfq is not None
        rfq.invited_factory_ids = [deal.factory_id, fid2]
    q2 = (
        await market.post(f"/rfqs/{deal.rfq_id}/quotes", headers=FAC2, json={"factoryId": fid2, **QUOTE})
    ).json()
    targets = [deal.quote_id, q2["id"]] * 5
    results = await asyncio.gather(*(market.post(f"/quotes/{q}/award", headers=BUYER) for q in targets))
    assert sorted(r.status_code for r in results) == [201] + [409] * 9
    assert {r.json()["message"] for r in results if r.status_code == 409} == {"rfq already awarded"}
    assert len(await rows(tables_url, OrderRow)) == 1
    assert sorted(q.status for q in await rows(tables_url, Quote)) == ["accepted", "rejected"]


async def test_without_the_lock_two_awards_both_win(
    deal: Deal, market: httpx.AsyncClient, tables_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Shows the test above would catch a missing lock: both requests read "quoting" and both award."""
    fid2 = await onboard(market, FAC2, 1)
    async with sessions_for(tables_url) as sessions, sessions() as session, session.begin():
        rfq = await session.get(Rfq, deal.rfq_id)
        assert rfq is not None
        rfq.invited_factory_ids = [deal.factory_id, fid2]
    q2 = (
        await market.post(f"/rfqs/{deal.rfq_id}/quotes", headers=FAC2, json={"factoryId": fid2, **QUOTE})
    ).json()
    barrier = asyncio.Barrier(2)

    async def no_lock(session: Any, key: str) -> None:
        await asyncio.wait_for(barrier.wait(), timeout=5)  # both get here before either reads the RFQ

    monkeypatch.setattr(marketplace, "advisory_xact_lock", no_lock)
    results = await asyncio.gather(
        market.post(f"/quotes/{deal.quote_id}/award", headers=BUYER),
        market.post(f"/quotes/{q2['id']}/award", headers=BUYER),
    )
    assert [r.status_code for r in results] == [201, 201]
    assert len(await rows(tables_url, OrderRow)) == 2


# --- samples ---


async def test_sample_request_ship_and_deliver(
    deal: Deal, market: httpx.AsyncClient, tables_url: str
) -> None:
    s = await market.post(f"/quotes/{deal.quote_id}/sample", headers=BUYER, json={"address": " 12 MG Road "})
    assert s.status_code == 201
    assert list(s.json()) == ["id", "quoteId", "address", "status"]
    assert (s.json()["address"], s.json()["status"]) == (" 12 MG Road ", "requested")  # stored untrimmed
    sid = s.json()["id"]
    shipped = await market.post(f"/samples/{sid}/ship", headers=FAC, json={"trackingCode": "TRK1"})
    assert shipped.status_code == 200
    assert shipped.json() == {
        "id": sid, "quoteId": deal.quote_id, "address": " 12 MG Road ",
        "status": "shipped", "trackingCode": "TRK1",
    }  # fmt: skip
    again = await market.post(f"/samples/{sid}/ship", headers=FAC, json={"trackingCode": "TRK2"})
    assert again.json() == shape_a(409, "sample not awaiting shipment")
    delivered = await market.post(f"/samples/{sid}/deliver", headers=BUYER)
    assert delivered.status_code == 200 and delivered.json()["status"] == "delivered"
    assert delivered.json()["trackingCode"] == "TRK1"
    assert (await market.post(f"/samples/{sid}/deliver", headers=BUYER)).json() == shape_a(
        409, "sample not in transit"
    )
    [row] = await rows(tables_url, SampleOrder)
    assert (row.status, row.tracking_code) == ("delivered", "TRK1")
    assert await audit_events(tables_url, "org-f") == []  # sample steps are not audited


async def test_sample_errors(deal: Deal, market: httpx.AsyncClient) -> None:
    url = f"/quotes/{deal.quote_id}/sample"
    assert (await market.post(url, headers=who("u-bv", "org-b", "Viewer"), json={})).status_code == 400
    assert (
        await market.post(url, headers=who("u-bv", "org-b", "Viewer"), json={"address": "a"})
    ).json() == shape_a(403, "Viewers have read-only access")
    assert (await market.post("/quotes/nope/sample", headers=BUYER, json={"address": "a"})).json() == shape_a(
        404, "quote not found"
    )
    # The factory's own org is not the buyer: shape B, same message.
    assert (await market.post(url, headers=FAC, json={"address": "a"})).json() == shape_b(
        404, "quote not found"
    )
    assert (await market.post(url, headers=OTHER, json={"address": "a"})).json() == shape_b(
        404, "quote not found"
    )
    assert (await market.post(url, headers=BUYER, json={"address": "  "})).json() == shape_a(
        409, "delivery address required"
    )
    assert (await market.post(url, headers=BUYER, json={"address": "a"})).status_code == 201
    assert (await market.post(url, headers=BUYER, json={"address": "b"})).json() == shape_b(
        409, "sample already requested for this quote"
    )


async def test_samples_only_against_submitted_quotes(deal: Deal, market: httpx.AsyncClient) -> None:
    await awarded(market, deal)
    res = await market.post(f"/quotes/{deal.quote_id}/sample", headers=BUYER, json={"address": "a"})
    assert res.json() == shape_a(409, "samples only against submitted quotes")


async def test_ship_and_deliver_errors(deal: Deal, market: httpx.AsyncClient, tables_url: str) -> None:
    sid = (await market.post(f"/quotes/{deal.quote_id}/sample", headers=BUYER, json={"address": "a"})).json()[
        "id"
    ]
    ship, deliver = f"/samples/{sid}/ship", f"/samples/{sid}/deliver"
    assert (await market.post(ship, headers=FAC, json={"trackingCode": ""})).status_code == 400
    assert (
        await market.post(ship, headers=who("u-fv", "org-f", "Viewer"), json={"trackingCode": "T"})
    ).json() == shape_a(403, "Viewers have read-only access")
    assert (
        await market.post("/samples/nope/ship", headers=FAC, json={"trackingCode": "T"})
    ).json() == shape_a(404, "sample not found")
    assert (await market.post(ship, headers=BUYER, json={"trackingCode": "T"})).json() == shape_a(
        403, "this factory belongs to another org"
    )
    assert (await market.post(deliver, headers=who("u-bv", "org-b", "Viewer"))).json() == shape_a(
        403, "Viewers have read-only access"
    )
    assert (await market.post("/samples/nope/deliver", headers=BUYER)).json() == shape_a(
        404, "sample not found"
    )
    # Only the buyer confirms delivery; anyone else gets shape B.
    assert (await market.post(deliver, headers=FAC)).json() == shape_b(404, "sample not found")
    assert (await market.post(deliver, headers=OTHER)).json() == shape_b(404, "sample not found")
    assert (await market.post(deliver, headers=BUYER)).json() == shape_a(409, "sample not in transit")


async def test_concurrent_ships_ship_once(deal: Deal, market: httpx.AsyncClient) -> None:
    """The "sample:<id>" lock: of five ships at once, one wins and keeps its tracking code."""
    sid = (await market.post(f"/quotes/{deal.quote_id}/sample", headers=BUYER, json={"address": "a"})).json()[
        "id"
    ]
    results = await asyncio.gather(
        *(market.post(f"/samples/{sid}/ship", headers=FAC, json={"trackingCode": f"T{i}"}) for i in range(5))
    )
    assert sorted(r.status_code for r in results) == [200, 409, 409, 409, 409]
    [won] = [r.json()["trackingCode"] for r in results if r.status_code == 200]
    delivered = await market.post(f"/samples/{sid}/deliver", headers=BUYER)
    assert delivered.json()["trackingCode"] == won


async def test_two_sample_requests_at_once_give_a_500(
    deal: Deal, market: httpx.AsyncClient, tables_url: str, monkeypatch: pytest.MonkeyPatch
) -> None:
    """PORTING_NOTES.md prompt 0 note 7: sample requests take no lock, so a race hits the unique key."""
    read = marketplace._first

    async def slow(*args: Any) -> Any:
        found = await read(*args)
        await asyncio.sleep(0.1)
        return found

    monkeypatch.setattr(marketplace, "_first", slow)
    url = f"/quotes/{deal.quote_id}/sample"
    results = await asyncio.gather(
        market.post(url, headers=BUYER, json={"address": "a"}),
        market.post(url, headers=BUYER, json={"address": "b"}),
    )
    assert sorted(r.status_code for r in results) == [201, 500]
    assert len(await rows(tables_url, SampleOrder)) == 1


# --- orders and escrow ---


async def test_order_visibility(deal: Deal, market: httpx.AsyncClient) -> None:
    oid = await awarded(market, deal)
    for headers in (BUYER, FAC, who("u-f-view", "org-f", "Viewer")):
        res = await market.get(f"/orders/{oid}", headers=headers)
        assert res.status_code == 200
        assert list(res.json()) == [*ORDER_KEYS, "factoryId", "commissionInr"]
        assert (res.json()["factoryId"], res.json()["commissionInr"]) == (deal.factory_id, 1250)
    assert (await market.get(f"/orders/{oid}", headers=OTHER)).json() == shape_b(404, "order not found")
    assert (await market.get("/orders/nope", headers=BUYER)).json() == shape_a(404, "order not found")


async def test_escrow_and_milestones_record_audit_events(
    deal: Deal, market: httpx.AsyncClient, tables_url: str
) -> None:
    oid = await awarded(market, deal)
    funded = await market.post(f"/orders/{oid}/escrow/fund", headers=BUYER)
    assert funded.status_code == 200
    assert list(funded.json()) == ORDER_KEYS  # no factoryId or commissionInr here
    for ms in MILESTONES:
        res = await market.post(f"/orders/{oid}/milestones", headers=FAC, json={"milestone": ms})
        assert res.status_code == 200
    released = (await market.post(f"/orders/{oid}/escrow/release", headers=BUYER)).json()
    assert (released["escrowStatus"], released["milestonesCompleted"]) == ("released", MILESTONES)
    buyer_events = [(e.action, e.data) for e in reversed(await audit_events(tables_url, "org-b"))]
    assert buyer_events[-2:] == [
        ("order.escrow.fund", {"escrowStatus": "funded", "milestones": []}),
        ("order.escrow.release", {"escrowStatus": "released", "milestones": MILESTONES}),
    ]
    # Milestones are audited under the factory's org.
    factory_events = [
        (e.action, e.entity_id, e.data) for e in reversed(await audit_events(tables_url, "org-f"))
    ]
    assert factory_events == [
        ("order.milestone", oid, {"escrowStatus": "funded", "milestones": MILESTONES[: i + 1]})
        for i in range(len(MILESTONES))
    ]


async def test_order_step_errors(deal: Deal, market: httpx.AsyncClient) -> None:
    oid = await awarded(market, deal)
    fund, release, step = (
        f"/orders/{oid}/escrow/fund",
        f"/orders/{oid}/escrow/release",
        f"/orders/{oid}/milestones",
    )
    assert (await market.post(step, headers=FAC, json={"milestone": "shipped"})).status_code == 400
    for url, headers in ((fund, who("u-bv", "org-b", "Viewer")), (release, who("u-bv", "org-b", "Viewer"))):
        assert (await market.post(url, headers=headers)).json() == shape_a(
            403, "Viewers have read-only access"
        )
    for url in ("/orders/nope/escrow/fund", "/orders/nope/escrow/release"):
        assert (await market.post(url, headers=BUYER)).json() == shape_a(404, "order not found")
    nope = await market.post("/orders/nope/milestones", headers=FAC, json={"milestone": "qc"})
    assert nope.json() == shape_a(404, "order not found")
    # Buyer steps from any other org (the factory's included): 404 shape B.
    for url in (fund, release):
        assert (await market.post(url, headers=FAC)).json() == shape_b(404, "order not found")
        assert (await market.post(url, headers=OTHER)).json() == shape_b(404, "order not found")
    # Factory steps from any other org (the buyer's included): 403.
    for headers in (BUYER, OTHER):
        res = await market.post(step, headers=headers, json={"milestone": "artwork-approved"})
        assert res.json() == shape_a(403, "this factory belongs to another org")
    assert (await market.post(release, headers=BUYER)).json() == shape_a(409, "escrow not funded")
    assert (await market.post(step, headers=FAC, json={"milestone": "qc"})).json() == shape_a(
        409, "milestones must follow order; next is artwork-approved"
    )
    await market.post(fund, headers=BUYER)
    assert (await market.post(fund, headers=BUYER)).json() == shape_a(409, "escrow already funded")
    assert (await market.post(release, headers=BUYER)).json() == shape_a(409, "release only after dispatch")
    await market.post(step, headers=FAC, json={"milestone": "artwork-approved"})
    again = await market.post(step, headers=FAC, json={"milestone": "artwork-approved"})
    assert again.json() == shape_a(409, "milestone already completed")


async def test_milestones_do_not_need_funded_escrow(deal: Deal, market: httpx.AsyncClient) -> None:
    """PORTING_NOTES.md 4b oddity 11: the factory can finish every milestone before the buyer funds."""
    oid = await awarded(market, deal)
    for ms in MILESTONES:
        res = await market.post(f"/orders/{oid}/milestones", headers=FAC, json={"milestone": ms})
        assert res.status_code == 200
        assert res.json()["escrowStatus"] == "none"
    assert (await market.post(f"/orders/{oid}/escrow/fund", headers=BUYER)).status_code == 200
    assert (await market.post(f"/orders/{oid}/escrow/release", headers=BUYER)).json()[
        "escrowStatus"
    ] == "released"


async def test_concurrent_order_steps_apply_once(
    deal: Deal, market: httpx.AsyncClient, tables_url: str
) -> None:
    """The "order:<id>" lock: five funds at once fund once; five equal milestones complete it once."""
    oid = await awarded(market, deal)
    funds = await asyncio.gather(
        *(market.post(f"/orders/{oid}/escrow/fund", headers=BUYER) for _ in range(5))
    )
    assert sorted(r.status_code for r in funds) == [200, 409, 409, 409, 409]
    steps = await asyncio.gather(
        *(
            market.post(f"/orders/{oid}/milestones", headers=FAC, json={"milestone": "artwork-approved"})
            for _ in range(5)
        )
    )
    assert sorted(r.status_code for r in steps) == [200, 409, 409, 409, 409]
    [row] = await rows(tables_url, OrderRow)
    assert (row.escrow_status, row.milestones_completed) == ("funded", ["artwork-approved"])
    events = await rows(
        tables_url, AuditEvent, AuditEvent.action.in_(["order.escrow.fund", "order.milestone"])
    )
    assert len(events) == 2
