"""apps/api/test/e2e.test.mjs, ported test for test.

The TS file has 19 tests (prompt 11 says 21: counting the text "test(" also
finds two regex `.test(` calls). They are all here, in the same order, with
the same names, steps and assertions. As in the TS file:

- One API runs on a real port for the whole file (`main`), on one database
  schema (api_test_py) that is dropped and rebuilt at the start of the run and
  left in place afterwards, so a failed run can be inspected.
- Every test uses its own user and org ids, so they share that database without
  meeting, apart from the factories in the marketplace test (factories are not
  per org). The tests depend on running in file order, as the TS tests do.
- Requests go over real HTTP (httpx), WebSockets over a real socket.

Differences, all because the Python API reads its settings once at startup
(PORTING_NOTES.md, prompt 1, difference 11):

- Where the TS test changes process.env mid-test (AUTH_MODE, NODE_ENV,
  PREPRESS_URL, REGISTRY_LOOKUP, CLERK_*, STRIPE_/RAZORPAY_WEBHOOK_SECRET),
  this test starts a second API with those settings on the same database
  (`stack.server(...)`) and sends those requests there.
- Sentry is started by the test itself, as in the TS test, and reset after it.

The schema is built with `alembic upgrade head`, the command production will
run (prompt 12), where the TS test runs `prisma migrate deploy`.

Needs TEST_DATABASE_URL and Node 22.18+ (the engine bridge); skipped without
them. The two job queue tests also need Redis at TEST_REDIS_URL and are
skipped without it, as in the TS file; S3 is the stand-in from tests/s3stub.py
where the TS test uses S3Mock in Docker.
"""

import asyncio
import base64
import hashlib
import hmac as hmac_lib
import json
import os
import re
import time
from collections.abc import AsyncIterator
from contextlib import AsyncExitStack, asynccontextmanager
from dataclasses import dataclass
from types import SimpleNamespace
from typing import Any

import httpx
import jwt
import pytest
import pytest_asyncio
import sentry_sdk
from alembic import command
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from websockets.asyncio.client import connect
from websockets.exceptions import InvalidStatus

from app import worker
from app.config import Settings
from app.db.migrate import alembic_config
from app.main import create_app
from app.sentry import init_sentry
from app.services.registry import registry_lookup
from tests.dbtools import run_script, with_schema
from tests.design_setup import COMPLIANCE, PANELS, STE, make_design
from tests.helpers import make_settings, who
from tests.s3stub import S3Stub, s3_settings
from tests.server import Socket, open_socket, serve
from tests.stubs import prepress_stub, sentry_stub

# One event loop for the whole file: the shared API server runs in it.
pytestmark = pytest.mark.asyncio(loop_scope="module")

SCHEMA = "api_test_py"


# --- the TS test's `call`, `get`, `post` and `rawPost` ---


def stringify(value: Any) -> str:
    """JSON.stringify for the plain values these tests send (no spaces, non-ASCII kept)."""
    return json.dumps(value, separators=(",", ":"), ensure_ascii=False)


@dataclass
class Res:
    """What `call()` returns in the TS test: the status and the parsed body (text if not JSON)."""

    status: int
    data: Any


NO_BODY: Any = object()


class Api:
    """A client for one running API."""

    def __init__(self, client: httpx.AsyncClient) -> None:
        self.client = client
        self.url = str(client.base_url).rstrip("/")

    async def call(
        self, method: str, route: str, headers: dict[str, str] | None = None, body: Any = NO_BODY
    ) -> Res:
        sent = dict(headers or {})
        content = None
        if body is not NO_BODY:
            sent["content-type"] = "application/json"
            content = stringify(body)
        return self._result(await self.client.request(method, route, headers=sent, content=content))

    async def get(self, route: str, headers: dict[str, str] | None = None) -> Res:
        return await self.call("GET", route, headers)

    async def post(self, route: str, headers: dict[str, str] | None = None, body: Any = None) -> Res:
        """POST with a JSON body; `{}` when none is given, as the TS `post` sends."""
        return await self.call("POST", route, headers, {} if body is None else body)

    async def raw_post(self, route: str, headers: dict[str, str], raw: str) -> Res:
        """POST these exact bytes (a signed webhook payload)."""
        sent = {"content-type": "application/json", **headers}
        return self._result(await self.client.post(route, headers=sent, content=raw.encode()))

    @staticmethod
    def _result(res: httpx.Response) -> Res:
        try:
            data = res.json() if res.text else None
        except ValueError:
            data = res.text
        return Res(res.status_code, data)


# --- the API under test ---


class Stack:
    """The test database and engine bridge, and a way to start APIs on them."""

    def __init__(self, database_url: str, engine_bridge_url: str) -> None:
        self.database_url = database_url
        self.engine_bridge_url = engine_bridge_url

    def settings(self, **overrides: Any) -> Settings:
        """The TS test's environment: dev-header auth, admin1 as platform admin, no integrations."""
        values: dict[str, Any] = {
            "database_url": self.database_url,
            "auth_mode": "dev-headers",
            "admin_user_ids": "admin1",
            "engine_bridge_url": self.engine_bridge_url,
        }
        values.update(overrides)
        return make_settings(**values)

    @asynccontextmanager
    async def server(self, **overrides: Any) -> AsyncIterator[Api]:
        """An API on a real port with these settings changed (the TS test changes process.env)."""
        app = create_app(self.settings(**overrides))
        async with serve(app) as url, httpx.AsyncClient(base_url=url, timeout=60) as client:
            yield Api(client)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def stack(engine_bridge_url: str) -> AsyncIterator[Stack]:
    base = os.environ.get("TEST_DATABASE_URL")
    if not base:
        pytest.skip("set TEST_DATABASE_URL to run the database tests")
    with pytest.MonkeyPatch.context() as env:
        # The developer's own REDIS_URL, SENTRY_DSN, ... must not reach these APIs.
        for name in Settings.model_fields:
            env.delenv(name.upper(), raising=False)
        await run_script(base, f'DROP SCHEMA IF EXISTS "{SCHEMA}" CASCADE; CREATE SCHEMA "{SCHEMA}"')
        url = with_schema(base, SCHEMA)
        # Alembic's commands start their own event loop, so they run in a thread.
        await asyncio.to_thread(command.upgrade, alembic_config(url, configure_logging=False), "head")
        yield Stack(url, engine_bridge_url)


@pytest_asyncio.fixture(scope="module", loop_scope="module")
async def main(stack: Stack) -> AsyncIterator[Api]:
    """The API every test talks to unless it needs other settings (`app` and `url` in the TS test)."""
    async with stack.server() as api:
        yield api


def ok(res: Res) -> str:
    """The body as text, for assertion messages (JSON.stringify(x.data) in the TS test)."""
    return stringify(res.data)


# ---------- the tests, in the TS file's order ----------


async def test_health_is_public_everything_else_needs_auth(main: Api) -> None:
    assert (await main.get("/health")).data == {"status": "ok", "db": "ok"}
    assert (await main.get("/templates")).status == 200
    assert (await main.get("/projects")).status == 401
    assert (await main.get("/projects", who("u-a", "org-a", "Boss"))).status == 401


async def test_dev_header_auth_is_refused_when_not_enabled_and_in_production(stack: Stack) -> None:
    # AUTH_MODE="" in the TS test; an empty variable counts as unset here.
    async with stack.server(auth_mode=None) as api:
        off = await api.get("/projects", who("u-a", "org-a"))
    async with stack.server(node_env="production") as api:
        prod = await api.get("/projects", who("u-a", "org-a"))
    assert off.status == 401
    assert "authentication is not configured" in off.data["message"]
    assert prod.status == 401


async def test_catalog_dieline_and_cost_endpoints_wrap_the_packages(main: Api) -> None:
    h = who("u-cat", "org-cat")
    templates = (await main.get("/templates")).data
    assert any(t["code"] == "STE" for t in templates)
    inst = await main.post("/dielines/instantiate", h, {"templateCode": "STE", "params": STE["params"]})
    assert inst.status == 200
    assert len(inst.data["graph"]["panels"]) > 0
    assert re.fullmatch(r"[0-9a-f]+", inst.data["graphHash"])
    assert (await main.post("/dielines/instantiate", h, {"templateCode": "NOPE", "params": {}})).status == 422
    assert (await main.post("/dielines/instantiate", h, {"templateCode": "STE"})).status == 400
    cost = await main.post(
        "/cost/estimate", h, {**STE, "colors": 4, "finishes": ["foil"], "qtyTiers": [100, 1000]}
    )
    assert cost.status == 200
    assert len(cost.data["tiers"]) == 2
    assert cost.data["tiers"][0]["unitPriceInr"] > cost.data["tiers"][1]["unitPriceInr"]


async def test_ai_directions_spend_credits_and_stop_at_zero_with_402(main: Api) -> None:
    h = who("u-ai", "org-ai")
    body = {"productName": "Chai", "category": "food", "minimalism": 50}
    balances = []
    for _ in range(3):
        r = await main.post("/ai/directions", h, body)
        assert r.status == 200, ok(r)
        assert r.data["provider"] == "mock-procedural-v1"
        assert len(r.data["directions"]) == 6
        balances.append(r.data["creditsRemaining"])
    assert balances == [20, 10, 0]
    assert (await main.post("/ai/directions", h, body)).status == 402
    ledger = (await main.get("/billing/ledger", h)).data
    assert len(ledger) == 4
    assert ledger[-1]["balanceAfter"] == 0
    assert (await main.post("/ai/directions", who("u-ai-view", "org-ai", "Viewer"), body)).status == 403


async def test_design_versions_are_append_only_and_guarded_against_stale_parents(main: Api) -> None:
    h = who("u-d", "org-d")
    d = await make_design(main.client, h)
    versions_url = f"/designs/{d.design_id}/versions"
    stale = await main.post(versions_url, h, {"parentVersionHash": d.v1, "panels": []})
    assert stale.status == 409
    bad = await main.post(
        versions_url, h, {"parentVersionHash": d.v2, "panels": [{"panelId": "no-such-panel"}]}
    )
    assert bad.status == 422
    versions = (await main.get(versions_url, h)).data
    assert [v["version"] for v in versions] == [1, 2]
    head = (await main.get(f"/designs/{d.design_id}", h)).data
    assert head["document"]["versionHash"] == d.v2
    assert head["document"]["parentVersionHash"] == d.v1
    diff = await main.get(f"/designs/{d.design_id}/diff?from={d.v1}&to={d.v2}", h)
    assert diff.status == 200
    # another org cannot see it
    assert (await main.get(f"/designs/{d.design_id}", who("u-x", "org-x"))).status == 404


async def test_export_gate_compliance_approval_preflight_and_pdfx4_via_prepress(
    stack: Stack, main: Api
) -> None:
    h = who("u-e", "org-e")
    d = await make_design(main.client, h)

    def ex(kind: str, api: Api = main) -> Any:
        return api.post(f"/designs/{d.design_id}/exports", h, {"kind": kind})

    assert (await ex("PDF_X4")).status == 501
    locked = await ex("DXF")
    assert locked.status == 409
    assert "no approved compliance report" in locked.data["message"]

    # The empty first version has BLOCKER findings, so it cannot be approved.
    empty = await main.post(
        f"/designs/{d.design_id}/compliance", h, {**COMPLIANCE, "designVersionHash": d.v1}
    )
    assert empty.status == 201
    assert any(f["severity"] == "BLOCKER" for f in empty.data["report"]["findings"])
    assert (await main.post(f"/compliance/{empty.data['id']}/approve", h)).status == 409

    rep = await main.post(f"/designs/{d.design_id}/compliance", h, COMPLIANCE)
    assert rep.status == 201
    assert rep.data["designVersionHash"] == d.v2
    findings = rep.data["report"]["findings"]
    assert len([f for f in findings if f["severity"] == "BLOCKER"]) == 0, stringify(findings)
    approve = f"/compliance/{rep.data['id']}/approve"
    assert (await main.post(approve, who("u-e-view", "org-e", "Viewer"))).status == 403
    assert (await main.post(approve, who("u-x", "org-x"))).status == 404
    approved = await main.post(approve, h)
    assert approved.status == 200, ok(approved)
    assert approved.data["report"]["approvedByUserId"] == "u-e"
    assert (await main.post(approve, h)).status == 409

    no_pre = await ex("DXF")
    assert no_pre.status == 409
    assert "preflight has not been run" in no_pre.data["message"]
    pre = await main.post(f"/designs/{d.design_id}/preflight", h)
    assert pre.status == 201
    assert pre.data["report"]["overallPass"] is True, stringify(pre.data["report"]["checks"])
    assert any(c["state"] == "NOT_RUN" for c in pre.data["report"]["checks"])

    dxf = await ex("DXF")
    assert dxf.status == 201, ok(dxf)
    assert dxf.data["designVersionHash"] == d.v2
    assert "ENTITIES" in dxf.data["content"]
    assert dxf.data["creditsRemaining"] == 25
    svg = await ex("SVG")
    assert svg.data["watermarked"] is True
    assert "PackForge Free plan" in svg.data["content"]
    pdf = await ex("PROOF_PDF")
    assert pdf.status == 201
    assert base64.b64decode(pdf.data["content"])[:5] == b"%PDF-"
    assert (await ex("CF2")).status == 201
    assert (await main.get("/billing", h)).data["credits"] == 10
    assert (await ex("PDF_X4")).status == 501

    # PDF/X-4 goes through the prepress service; failures there are surfaced and cost nothing.
    with prepress_stub() as prepress:
        async with stack.server(prepress_url=prepress.url + "/") as api:
            x4 = await ex("PDF_X4", api)
            assert x4.status == 201, ok(x4)
            assert base64.b64decode(x4.data["content"]) == b"%PDF-1.6 converted"
            assert x4.data["pdfx"] == {"outputIntent": "FOGRA39", "pressStandard": True}
            assert x4.data["filename"].endswith("-pdfx4.pdf")
            assert prepress.received is not None
            assert prepress.received["url"].startswith("/pdfx?profile=generic-fogra39&title=")
            assert "%PDF-" in prepress.received["body"], "the proof PDF is uploaded"
            prepress.mode = "down"
            down = await ex("PDF_X4", api)
            assert down.status == 503
            assert "ICC profile missing" in down.data["message"]
            prepress.mode = "unmarked"
            assert (await ex("PDF_X4", api)).status == 502
            assert (await api.get("/billing", h)).data["credits"] == 5

    # A new version is locked again until it gets its own approval.
    v3 = await main.post(
        f"/designs/{d.design_id}/versions",
        h,
        {"parentVersionHash": d.v2, "panels": PANELS, "params": {"L": 95, "W": 40, "H": 150}},
    )
    assert v3.status == 201, ok(v3)
    assert (await ex("DXF")).status == 409


async def test_review_trail_comments_approvals_viewer_cannot_approve(main: Api) -> None:
    h = who("u-r", "org-r")
    d = await make_design(main.client, h)
    c = await main.post(
        f"/designs/{d.design_id}/comments",
        h,
        {
            "designVersionHash": d.v2,
            "body": "Logo too small @priya",
            "anchor": {"kind": "panel2d", "panelId": "back", "x": 5, "y": 5},
        },
    )
    assert c.status == 201, ok(c)
    assert c.data["mentions"] == ["priya"]
    r = await main.post(f"/comments/{c.data['id']}/resolve", h)
    assert r.data["status"] == "resolved"
    viewer = who("u-r-view", "org-r", "Viewer")
    approvals = f"/designs/{d.design_id}/approvals"
    assert (
        await main.post(approvals, viewer, {"designVersionHash": d.v2, "decision": "approved"})
    ).status == 403
    changes = {"designVersionHash": d.v2, "decision": "changes-requested"}
    assert (await main.post(approvals, h, changes)).status == 201
    assert (await main.post(approvals, h, {"designVersionHash": d.v2, "decision": "approved"})).status == 201
    trail = (await main.get(approvals, viewer)).data
    assert len(trail["trail"]) == 2
    assert trail["headDecision"] == "approved"


async def test_reorder_forks_a_new_head_from_a_pinned_version(main: Api) -> None:
    h = who("u-o", "org-o")
    d = await make_design(main.client, h)
    reorder = await main.post(f"/designs/{d.design_id}/reorder", h, {"pinnedVersionHash": d.v1, "qty": 5000})
    assert reorder.status == 201, ok(reorder)
    assert reorder.data["document"]["version"] == 3
    assert reorder.data["document"]["versionHash"] != d.v1
    assert reorder.data["document"]["panels"] == []
    nope = await main.post(f"/designs/{d.design_id}/reorder", h, {"pinnedVersionHash": "nope", "qty": 1})
    assert nope.status == 404
    versions = (await main.get(f"/designs/{d.design_id}/versions", h)).data
    assert [v["version"] for v in versions] == [1, 2, 3]


async def test_free_plan_allows_3_projects_then_402(main: Api) -> None:
    h = who("u-p", "org-p")
    for i in range(3):
        assert (await main.post("/projects", h, {"name": f"P{i}"})).status == 201
    assert (await main.post("/projects", h, {"name": "P4"})).status == 402


FACTORY: dict[str, Any] = {
    "legalName": "Capital Cartons Pvt Ltd", "gstin": "07AAECC1234E1Z5", "udyamReg": "UDYAM-DL-09-0012345",
    "location": {"lat": 28.61, "lng": 77.21, "city": "New Delhi", "state": "Delhi"},
    "processes": ["offset", "digital"], "substrates": ["SBS", "KRAFT"],
    "maxSheetSizeMm": {"w": 720, "h": 1020}, "minQty": 500, "certifications": ["ISO-9001"],
    "finishes": ["foil", "spot-uv"], "leadTimeDays": 12, "capacityPerMonth": 400000,
    "dielineFamilies": ["tuck-end"],
}  # fmt: skip
MATCH: dict[str, Any] = {
    "process": "offset", "substrate": "SBS", "sheetW": 500, "sheetH": 700, "qty": 1000,
    "dielineFamily": "tuck-end",
}  # fmt: skip


async def test_marketplace_verify_needs_both_gates_then_rfq_quote_sample_order_escrow(
    stack: Stack, main: Api
) -> None:
    buyer, fac = who("u-b", "org-b"), who("u-f", "org-f")
    admin, other = who("admin1", "org-platform"), who("u-z", "org-z")

    assert (await main.post("/factories", fac, {**FACTORY, "gstin": "BAD"})).status == 422
    f = await main.post("/factories", fac, FACTORY)
    assert f.status == 201, ok(f)
    assert f.data["status"] == "pending"
    assert (await main.post("/factories", other, FACTORY)).status == 409
    fid = f.data["id"]
    verify = f"/admin/factories/{fid}/verify"

    # B8: with no live registry lookup the factory cannot be verified.
    assert (await main.post(verify, fac, {"docsChecked": True})).status == 403
    refused = await main.post(verify, admin, {"docsChecked": True})
    assert refused.status == 503
    assert refused.data["registryLookup"]["state"] == "NOT_RUN"
    assert (await main.post("/match", buyer, MATCH)).data == []
    assert len((await main.get("/factories", buyer)).data) == 0

    # The stub is ignored in production...
    registration = SimpleNamespace(
        gstin=FACTORY["gstin"], udyam_reg=FACTORY["udyamReg"], legal_name=FACTORY["legalName"]
    )
    production = stack.settings(registry_lookup="stub", node_env="production")
    prod_state = (await registry_lookup(production).lookup(registration))["state"]
    assert prod_state == "NOT_RUN"
    # ...and outside it the admin document check is still required.
    async with stack.server(registry_lookup="stub") as stubbed:
        assert (await stubbed.post(verify, admin, {"docsChecked": False})).status == 409
        ver = await stubbed.post(verify, admin, {"docsChecked": True})
        assert ver.status == 200, ok(ver)
        assert ver.data["factory"]["status"] == "verified"
        assert ver.data["registryLookup"]["source"] == "stub"

    m = await main.post("/match", buyer, {**MATCH, "near": {"lat": 28.7, "lng": 77.1, "radiusKm": 100}})
    assert m.status == 200
    assert len(m.data) == 1
    assert m.data[0]["eligible"] is True
    assert isinstance(m.data[0]["explanation"], str)

    d = await make_design(main.client, buyer)
    rfq = await main.post(
        "/rfqs", buyer, {"designId": d.design_id, "qty": 2000, "deadlineIso": "2027-01-31T00:00:00.000Z"}
    )
    assert rfq.status == 201, ok(rfq)
    assert rfq.data["designVersionHash"] == d.v2
    rid = rfq.data["id"]
    quote = {
        "factoryId": fid, "unitPriceInr": 12.5, "toolingCostInr": 4000, "leadTimeDays": 14,
        "sampleCostInr": 500, "terms": "50% advance",
    }  # fmt: skip
    assert (await main.post(f"/rfqs/{rid}/quotes", fac, quote)).status == 409  # not invited yet
    assert (await main.post(f"/rfqs/{rid}/invite", buyer, {"factoryIds": ["nope"]})).status == 422
    assert (await main.get(f"/rfqs/{rid}", fac)).status == 404
    assert (await main.post(f"/rfqs/{rid}/invite", buyer, {"factoryIds": [fid]})).data["status"] == "invited"
    assert (await main.get(f"/rfqs/{rid}", fac)).status == 200
    assert (await main.post(f"/rfqs/{rid}/quotes", other, quote)).status == 403
    q = await main.post(f"/rfqs/{rid}/quotes", fac, quote)
    assert q.status == 201, ok(q)
    assert (await main.post(f"/rfqs/{rid}/quotes", fac, quote)).status == 409
    qid = q.data["id"]

    s = await main.post(f"/quotes/{qid}/sample", buyer, {"address": "12 MG Road, Pune"})
    assert s.status == 201, ok(s)
    sample = f"/samples/{s.data['id']}"
    assert (await main.post(sample + "/deliver", buyer)).status == 409
    assert (await main.post(sample + "/ship", buyer, {"trackingCode": "TRK1"})).status == 403
    assert (await main.post(sample + "/ship", fac, {"trackingCode": "TRK1"})).data["status"] == "shipped"
    assert (await main.post(sample + "/deliver", buyer)).data["status"] == "delivered"

    assert (await main.post(f"/quotes/{qid}/award", fac)).status == 404
    aw = await main.post(f"/quotes/{qid}/award", buyer)
    assert aw.status == 201, ok(aw)
    assert aw.data["order"]["designVersionHash"] == d.v2
    assert aw.data["order"]["commissionInr"] == 1250  # 5% of 12.5 x 2000
    assert (await main.post(f"/quotes/{qid}/award", buyer)).status == 409
    order = "/orders/" + aw.data["order"]["id"]

    def step(ms: str) -> Any:
        return main.post(order + "/milestones", fac, {"milestone": ms})

    assert (await main.post(order + "/escrow/release", buyer)).status == 409
    assert (await main.post(order + "/escrow/fund", fac)).status == 404
    assert (await main.post(order + "/escrow/fund", buyer)).data["escrowStatus"] == "funded"
    assert (await main.post(order + "/escrow/fund", buyer)).status == 409
    assert (await step("printing")).status == 409  # out of order
    assert (await step("artwork-approved")).status == 200
    assert (await main.post(order + "/milestones", buyer, {"milestone": "plates-made"})).status == 403
    assert (await main.post(order + "/escrow/release", buyer)).status == 409
    for ms in ["plates-made", "printing", "finishing", "qc", "dispatched"]:
        assert (await step(ms)).status == 200, ms
    rel = await main.post(order + "/escrow/release", buyer)
    assert rel.data["escrowStatus"] == "released"
    assert len((await main.get(order, fac)).data["milestonesCompleted"]) == 6
    assert (await main.get(order, other)).status == 404

    funnel = (await main.get("/analytics/funnel", buyer)).data
    assert funnel["counts"] == {
        "projects": 1,
        "designs": 1,
        "exports": 0,
        "rfqs": 1,
        "quotes": 1,
        "orders": 1,
    }
    log = [e["action"] for e in (await main.get("/audit", buyer)).data]
    for a in ["quote.award", "order.escrow.fund", "order.escrow.release"]:
        assert a in log, a


async def test_only_a_platform_admin_can_grant_credits(main: Api) -> None:
    h = who("u-g", "org-g")
    admin = who("admin1", "org-platform")
    assert (await main.get("/billing", h)).data["credits"] == 30
    assert (await main.post("/admin/orgs/org-g/credits", h, {"amount": 100})).status == 403
    g = await main.post("/admin/orgs/org-g/credits", admin, {"amount": 100})
    assert g.status == 200, ok(g)
    assert g.data["credits"] == 130
    assert (await main.post("/admin/orgs/org-g/credits", admin, {"amount": -5})).status == 400


# Clerk mode, verified without the network: the test signs session tokens with its own
# RSA key and gives the API the public half as CLERK_JWT_KEY.
async def test_auth_mode_clerk_verifies_session_tokens_and_maps_org_and_role(stack: Stack) -> None:
    private_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    other_key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    now = int(time.time())

    def sign(claims: dict[str, Any], key: rsa.RSAPrivateKey = private_key) -> str:
        payload = {
            "iss": "https://test.clerk.accounts.dev", "sid": "sess_1", "v": 2, "iat": now - 5,
            "nbf": now - 5, "exp": now + 60, "azp": "http://localhost:3000", **claims,
        }  # fmt: skip
        return jwt.encode(payload, key, algorithm="RS256", headers={"kid": "test", "cat": "cl_B7d4PD111AAA"})

    def bearer(token: str) -> dict[str, str]:
        return {"authorization": "Bearer " + token}

    public_pem = (
        private_key.public_key()
        .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
        .decode()
    )
    clerk = {"auth_mode": "clerk", "clerk_authorized_parties": "http://localhost:3000"}
    async with stack.server(**clerk, clerk_jwt_key=public_pem) as api:
        assert (await api.get("/health")).status == 200
        assert (await api.get("/me")).status == 401
        assert (await api.get("/me", who("u-x", "org-x"))).status == 401  # dev headers are ignored
        assert (await api.get("/me", bearer("not-a-token"))).status == 401
        assert (await api.get("/me", bearer(sign({"sub": "user_a"}, other_key)))).status == 401  # wrong key
        assert (
            await api.get("/me", bearer(sign({"sub": "user_a", "exp": now - 600})))
        ).status == 401  # expired
        evil = sign({"sub": "user_a", "azp": "https://evil.example"})
        assert (await api.get("/me", bearer(evil))).status == 401

        admin = await api.get(
            "/me", bearer(sign({"sub": "user_a", "o": {"id": "org_acme", "rol": "admin", "slg": "acme"}}))
        )
        assert admin.status == 200, ok(admin)
        assert admin.data == {"userId": "user_a", "orgId": "org_acme", "role": "Owner", "isAdmin": False}
        owner = bearer(sign({"sub": "user_a", "o": {"id": "org_acme", "rol": "admin"}}))
        assert (await api.get("/billing", owner)).data["credits"] == 30

        # A role change in Clerk takes effect on the next request.
        member = bearer(sign({"sub": "user_a", "o": {"id": "org_acme", "rol": "member"}}))
        assert (await api.get("/me", member)).data["role"] == "Editor"
        viewer = bearer(sign({"sub": "user_a", "o": {"id": "org_acme", "rol": "some_custom_role"}}))
        assert (await api.get("/me", viewer)).data["role"] == "Viewer"
        assert (await api.post("/projects", viewer, {"name": "nope"})).status == 403

        # Version 1 claims, and no active organization (personal workspace).
        v1 = bearer(sign({"sub": "user_b", "v": 1, "org_id": "org_acme", "org_role": "org:member"}))
        assert (await api.get("/me", v1)).data == {
            "userId": "user_b", "orgId": "org_acme", "role": "Editor", "isAdmin": False,
        }  # fmt: skip
        assert (await api.get("/me", bearer(sign({"sub": "user_c"})))).data == {
            "userId": "user_c", "orgId": "user_c", "role": "Owner", "isAdmin": False,
        }  # fmt: skip
        # Switching organization moves the user and keeps data apart.
        p = await api.post("/projects", bearer(sign({"sub": "user_c"})), {"name": "personal"})
        assert p.status == 201, ok(p)
        in_acme = bearer(sign({"sub": "user_c", "o": {"id": "org_acme", "rol": "admin"}}))
        assert len((await api.get("/projects", in_acme)).data) == 0
        assert len((await api.get("/projects", bearer(sign({"sub": "user_c"})))).data) == 1

    async with stack.server(**clerk) as api:  # CLERK_JWT_KEY removed
        assert (await api.get("/me", bearer(sign({"sub": "user_a"})))).status == 401  # no key configured


# ---------- B10: payment webhooks, job queue, S3 storage, Sentry ----------

STRIPE_SECRET, RAZORPAY_SECRET = "whsec_test_e2e", "rzp_test_whsecret"


def hmac(secret: str, s: str) -> str:
    return hmac_lib.new(secret.encode(), s.encode(), hashlib.sha256).hexdigest()


def stripe_signed(
    event: dict[str, Any], *, t: int | None = None, secret: str = STRIPE_SECRET
) -> tuple[str, dict[str, str]]:
    t = int(time.time()) if t is None else t
    raw = stringify(event)
    return raw, {"stripe-signature": f"t={t},v1={hmac(secret, f'{t}.{raw}')}"}


def razorpay_signed(
    event: dict[str, Any], event_id: str, secret: str = RAZORPAY_SECRET
) -> tuple[str, dict[str, str]]:
    raw = stringify(event)
    return raw, {"x-razorpay-signature": hmac(secret, raw), "x-razorpay-event-id": event_id}


def stop_sentry() -> None:
    """Sentry.close() in the TS test; the reset also leaves Python's SDK switched off for later tests."""
    sentry_sdk.get_client().close(timeout=2)
    sentry_sdk.get_global_scope().set_client(None)


async def test_stripe_webhooks_signature_checked_replays_idempotent_credits_and_plan_updated(
    stack: Stack, main: Api
) -> None:
    h = who("u-pay", "org-pay")
    assert (await main.get("/billing", h)).data["credits"] == 30

    def pack(event_id: str, **extra: Any) -> dict[str, Any]:
        session = {
            "id": "cs_" + event_id, "mode": "payment", "payment_status": "paid", "amount_total": 49900,
            "currency": "inr", "payment_intent": "pi_" + event_id, "client_reference_id": "org-pay",
            "metadata": {"orgId": "org-pay", "packCode": "CREDITS_100"}, **extra,
        }  # fmt: skip
        return {"id": event_id, "type": "checkout.session.completed", "data": {"object": session}}

    # Not configured: refused with 503 and reported to Sentry as a server-side problem.
    with sentry_stub() as sentry:
        try:
            assert init_sentry(stack.settings(sentry_dsn=sentry.dsn), "api-test") is True
            off = await main.raw_post("/webhooks/stripe", {}, stringify(pack("evt_off")))
            assert off.status == 503
            assert "STRIPE_WEBHOOK_SECRET" in off.data["message"]
            assert (await main.get("/projects")).status == 401
            await asyncio.to_thread(sentry_sdk.flush, 5)
            assert any("STRIPE_WEBHOOK_SECRET" in b for b in sentry.bodies), "the 503 reached Sentry"
            assert not any("x-user-id and x-org-id" in b for b in sentry.bodies), (
                "4xx responses are not reported"
            )
        finally:
            stop_sentry()

    async with stack.server(stripe_webhook_secret=STRIPE_SECRET) as api:
        # Unsigned, wrongly signed, tampered and stale payloads are all refused with 400.
        unsigned = await api.raw_post("/webhooks/stripe", {}, stringify(pack("evt_1")))
        assert unsigned.status == 400
        assert "malformed Stripe-Signature" in unsigned.data["message"]
        raw1, sig1 = stripe_signed(pack("evt_1"))
        wrong = stripe_signed(pack("evt_1"), secret="whsec_wrong")[1]
        assert (await api.raw_post("/webhooks/stripe", wrong, raw1)).status == 400
        assert (await api.raw_post("/webhooks/stripe", sig1, raw1.replace("49900", "99900", 1))).status == 400
        stale = stripe_signed(pack("evt_1"), t=int(time.time()) - 600)
        stale_res = await api.raw_post("/webhooks/stripe", stale[1], stale[0])
        assert stale_res.status == 400
        assert "tolerance" in stale_res.data["message"]
        assert (await api.get("/billing", h)).data["credits"] == 30, "nothing applied from refused payloads"

        # Signed: applied once. The same event again is a duplicate and changes nothing.
        applied = await api.raw_post("/webhooks/stripe", sig1, raw1)
        assert applied.status == 200, ok(applied)
        assert applied.data["outcome"] == "applied"
        assert applied.data["credits"] == 130
        again = await api.raw_post("/webhooks/stripe", stripe_signed(pack("evt_1"))[1], raw1)
        assert again.status == 200
        assert again.data["duplicate"] is True
        # Two deliveries racing each other still apply once.
        raw_r, sig_r = stripe_signed(pack("evt_race"))
        race = await asyncio.gather(
            api.raw_post("/webhooks/stripe", sig_r, raw_r), api.raw_post("/webhooks/stripe", sig_r, raw_r)
        )
        assert [r.status for r in race] == [200, 200]
        assert len([r for r in race if r.data.get("outcome") == "applied"]) == 1, stringify(
            [r.data for r in race]
        )
        assert (await api.get("/billing", h)).data["credits"] == 230
        ledger = (await api.get("/billing/ledger", h)).data
        assert [e["refId"] for e in ledger if e["reason"] == "purchase"] == ["pi_evt_1", "pi_evt_race"]

        # Signed but wrong: the amount does not match the pack price. Recorded, no credits.
        raw_bad, sig_bad = stripe_signed(pack("evt_bad", amount_total=100))
        bad = await api.raw_post("/webhooks/stripe", sig_bad, raw_bad)
        assert bad.status == 200
        assert bad.data["outcome"] == "rejected"
        assert "price is 49900" in bad.data["reason"]
        ghost = stripe_signed(pack("evt_ghost", metadata={"orgId": "org-nobody", "packCode": "CREDITS_100"}))
        assert (await api.raw_post("/webhooks/stripe", ghost[1], ghost[0])).data["outcome"] == "rejected"

        # Subscriptions: invoice.paid sets the plan and grants its monthly credits.
        def invoice(event_id: str, sub: str, plan_code: str) -> dict[str, Any]:
            details = {"subscription": sub, "metadata": {"orgId": "org-pay", "planCode": plan_code}}
            obj = {"id": "in_" + event_id, "parent": {"subscription_details": details}}
            return {"id": event_id, "type": "invoice.paid", "data": {"object": obj}}

        raw_inv, sig_inv = stripe_signed(invoice("evt_inv1", "sub_1", "PRO"))
        inv = await api.raw_post("/webhooks/stripe", sig_inv, raw_inv)
        assert inv.data["outcome"] == "applied", ok(inv)
        bill = (await api.get("/billing", h)).data
        assert bill["planCode"] == "PRO"
        assert bill["subscriptionProvider"] == "stripe"
        assert bill["credits"] == 730

        # Deleting some other subscription does not downgrade; deleting the active one does.
        def delete(event_id: str, sub: str) -> tuple[str, dict[str, str]]:
            obj = {"id": sub, "metadata": {"orgId": "org-pay"}}
            return stripe_signed(
                {"id": event_id, "type": "customer.subscription.deleted", "data": {"object": obj}}
            )

        raw_old, sig_old = delete("evt_del_old", "sub_old")
        assert (await api.raw_post("/webhooks/stripe", sig_old, raw_old)).data["outcome"] == "ignored"
        assert (await api.get("/billing", h)).data["planCode"] == "PRO"
        raw_del, sig_del = delete("evt_del", "sub_1")
        assert (await api.raw_post("/webhooks/stripe", sig_del, raw_del)).data["outcome"] == "applied"
        bill = (await api.get("/billing", h)).data
        assert bill["planCode"] == "FREE"
        assert bill["credits"] == 730, "credits already paid for are kept"

        raw_other, sig_other = stripe_signed(
            {"id": "evt_other", "type": "charge.refunded", "data": {"object": {}}}
        )
        assert (await api.raw_post("/webhooks/stripe", sig_other, raw_other)).data["outcome"] == "ignored"
        audit = (await api.get("/audit", h)).data
        assert any(a["action"] == "billing.plan_paid" and a["actorId"] == "webhook:stripe" for a in audit)


async def test_razorpay_webhooks_signature_checked_replays_idempotent_even_under_a_new_event_id(
    stack: Stack, main: Api
) -> None:
    h = who("u-rzp", "org-rzp")
    assert (await main.get("/billing", h)).data["credits"] == 30
    order_paid = {
        "event": "order.paid",
        "payload": {
            "payment": {"entity": {"id": "pay_1", "amount": 199900, "currency": "INR"}},
            "order": {
                "entity": {
                    "id": "order_1", "amount_paid": 199900, "currency": "INR",
                    "notes": {"orgId": "org-rzp", "packCode": "CREDITS_500"},
                }
            },
        },
    }  # fmt: skip
    raw, sig = razorpay_signed(order_paid, "evt_r1")
    assert (await main.raw_post("/webhooks/razorpay", sig, raw)).status == 503
    async with stack.server(razorpay_webhook_secret=RAZORPAY_SECRET) as api:
        unsigned = await api.raw_post("/webhooks/razorpay", {"x-razorpay-event-id": "evt_r1"}, raw)
        assert unsigned.status == 400
        assert "missing X-Razorpay-Signature" in unsigned.data["message"]
        wrong = razorpay_signed(order_paid, "evt_r1", "wrong")[1]
        assert (await api.raw_post("/webhooks/razorpay", wrong, raw)).status == 400
        tampered = raw.replace("CREDITS_500", "CREDITS_100", 1)
        assert (await api.raw_post("/webhooks/razorpay", sig, tampered)).status == 400
        no_id = {"x-razorpay-signature": sig["x-razorpay-signature"]}
        assert (await api.raw_post("/webhooks/razorpay", no_id, raw)).status == 400, "event id required"

        applied = await api.raw_post("/webhooks/razorpay", sig, raw)
        assert applied.status == 200, ok(applied)
        assert applied.data["outcome"] == "applied"
        assert applied.data["credits"] == 530
        assert (await api.raw_post("/webhooks/razorpay", sig, raw)).data["duplicate"] is True
        # The event id header is not covered by the signature, so a replayed body under a new
        # id must still not pay twice: the payment id is unique too.
        replay = await api.raw_post(
            "/webhooks/razorpay", {**sig, "x-razorpay-event-id": "evt_r1_forged"}, raw
        )
        assert replay.status == 200
        assert replay.data["duplicate"] is True
        assert (await api.get("/billing", h)).data["credits"] == 530

        charged = {
            "event": "subscription.charged",
            "payload": {
                "subscription": {
                    "entity": {"id": "sub_r1", "notes": {"orgId": "org-rzp", "planCode": "BUSINESS"}}
                },
                "payment": {"entity": {"id": "pay_s1", "amount": 999900, "currency": "INR"}},
            },
        }
        raw_s, sig_s = razorpay_signed(charged, "evt_r2")
        assert (await api.raw_post("/webhooks/razorpay", sig_s, raw_s)).data["outcome"] == "applied"
        bill = (await api.get("/billing", h)).data
        assert bill["planCode"] == "BUSINESS"
        assert bill["subscriptionProvider"] == "razorpay"
        assert bill["credits"] == 2530
        cancelled = {
            "event": "subscription.cancelled",
            "payload": {"subscription": {"entity": {"id": "sub_r1", "notes": {"orgId": "org-rzp"}}}},
        }
        raw_c, sig_c = razorpay_signed(cancelled, "evt_r3")
        assert (await api.raw_post("/webhooks/razorpay", sig_c, raw_c)).data["outcome"] == "applied"
        assert (await api.get("/billing", h)).data["planCode"] == "FREE"


async def test_checkout_owner_only_validated_501_without_gateway_keys(main: Api) -> None:
    h = who("u-co", "org-co")
    packs = (await main.get("/billing", h)).data["creditPacks"]
    assert [p["code"] for p in packs] == ["CREDITS_100", "CREDITS_500"]
    editor = who("u-co-ed", "org-co", "Editor")
    assert (
        await main.post("/billing/checkout", editor, {"provider": "stripe", "packCode": "CREDITS_100"})
    ).status == 403
    assert (await main.post("/billing/checkout", h, {"provider": "stripe"})).status == 422
    assert (await main.post("/billing/checkout", h, {"provider": "stripe", "planCode": "FREE"})).status == 422
    assert (
        await main.post("/billing/checkout", h, {"provider": "paypal", "packCode": "CREDITS_100"})
    ).status == 400
    s = await main.post("/billing/checkout", h, {"provider": "stripe", "packCode": "CREDITS_100"})
    assert s.status == 501
    assert "STRIPE_SECRET_KEY" in s.data["message"]
    assert (
        await main.post("/billing/checkout", h, {"provider": "razorpay", "planCode": "PRO"})
    ).status == 501


# Needs Redis (the `redis_url` fixture skips without it). The TS test also needs S3Mock;
# here S3 is the stand-in from tests/s3stub.py.
# Own key prefix per run, so a dev API or worker on the same Redis never takes these jobs.
QPREFIX = f"pf-test-{os.getpid()}-{time.time_ns()}"


async def poll(api: Api, job_id: str, h: dict[str, str]) -> Res:
    for _ in range(100):
        s = await api.get("/jobs/" + job_id, h)
        if s.data["state"] in ("completed", "failed"):
            return s
        await asyncio.sleep(0.1)
    raise AssertionError(f"job {job_id} did not finish")


async def test_job_queue_and_s3_storage_for_exports_and_renders(
    stack: Stack, main: Api, redis_url: str, s3: S3Stub
) -> None:
    queue = {"redis_url": redis_url, "queue_prefix": QPREFIX}
    async with stack.server(**queue, **s3_settings(s3)) as q, httpx.AsyncClient() as outside:
        h = who("u-q", "org-q")
        d = await make_design(main.client, h)
        rep = await main.post(f"/designs/{d.design_id}/compliance", h, COMPLIANCE)
        assert (await main.post(f"/compliance/{rep.data['id']}/approve", h)).status == 200
        assert (await main.post(f"/designs/{d.design_id}/preflight", h)).status == 201
        exports = f"/designs/{d.design_id}/exports"

        # Waiting export: same response as inline, plus the stored copy.
        svg = await q.post(exports, h, {"kind": "SVG"})
        assert svg.status == 201, ok(svg)
        assert "PackForge Free plan" in svg.data["content"]
        assert re.fullmatch(r"exports/org-q/.+\.svg", svg.data["storageKey"])
        stored = await outside.get(svg.data["downloadUrl"])
        assert stored.status_code == 200
        assert stored.text == svg.data["content"]

        # async: 202 and a job id; the result is fetched from /jobs/:id by the same org only.
        pdf = await q.post(exports, h, {"kind": "PROOF_PDF", "async": True})
        assert pdf.status == 202, ok(pdf)
        assert (await q.get("/jobs/" + pdf.data["jobId"], who("u-q2", "org-q2"))).status == 404
        done = await poll(q, pdf.data["jobId"], h)
        assert done.data["state"] == "completed", ok(done)
        assert base64.b64decode(done.data["result"]["content"])[:5] == b"%PDF-"
        download = f"/exports/{done.data['result']['id']}/download"
        link = await q.get(download, h)
        assert link.status == 200
        assert (await outside.get(link.data["url"])).content[:5] == b"%PDF-"
        assert (await q.get(download, who("u-q2", "org-q2"))).status == 404

        # Artwork render job spends "render" credits (2). Balance: 30 - 5 - 5 = 20 before it.
        direction = {
            "id": "d1", "name": "Bold", "rationale": "r", "minimalism": 40, "seed": 7,
            "palette": ["#112233", "#ffcc00"], "motif": "geometric",
        }  # fmt: skip
        artwork = {
            "direction": direction,
            "panelId": "front",
            "role": "front",
            "widthMm": 90,
            "heightMm": 150,
        }
        art = await q.post("/ai/artwork", h, {**artwork, "productName": "Masala", "async": True})
        assert art.status == 202, ok(art)
        art_done = await poll(q, art.data["jobId"], h)
        assert art_done.data["state"] == "completed", ok(art_done)
        assert "<svg" in art_done.data["result"]["svg"]
        assert art_done.data["result"]["creditsRemaining"] == 18

        # A job that fails with an HTTP error keeps its status. Not enough credits: refused before queueing.
        broke = who("u-q3", "org-q3")
        for _ in range(3):
            directions = {"productName": "x", "category": "food", "minimalism": 50}
            assert (await q.post("/ai/directions", broke, directions)).status == 200
        refused = await q.post("/ai/artwork", broke, {**artwork, "productName": "Masala"})
        assert refused.status == 402


async def test_without_redis_url_renders_run_inline_and_jobs_is_not_available(main: Api) -> None:
    h = who("u-inline", "org-inline")
    direction = {
        "id": "d1", "name": "Bold", "rationale": "r", "minimalism": 40, "seed": 7,
        "palette": ["#112233"], "motif": "stripe",
    }  # fmt: skip
    art = await main.post(
        "/ai/artwork",
        h,
        {
            "direction": direction,
            "panelId": "front",
            "role": "front",
            "widthMm": 90,
            "heightMm": 150,
            "productName": "Masala",
        },
    )
    assert art.status == 201, ok(art)
    assert art.data["creditsRemaining"] == 28
    assert (await main.get("/jobs/123", h)).status == 404
    viewer = who("u-inline-v", "org-inline", "Viewer")
    tiny = {
        "direction": direction,
        "panelId": "f",
        "role": "f",
        "widthMm": 1,
        "heightMm": 1,
        "productName": "x",
    }
    assert (await main.post("/ai/artwork", viewer, tiny)).status == 403


# ---------- job progress socket (D68) ----------
# `openSocket` in the TS test is tests/server.py's open_socket: a client that keeps
# every message and can wait for one matching a predicate.


async def test_job_socket_auth_is_required_and_inline_mode_has_no_jobs_to_follow(main: Api) -> None:
    async with open_socket(main.url) as anon:
        await anon.send({"type": "subscribe", "channel": "job:1"})
        assert "authenticate first" in (await anon.next(lambda m: m["type"] == "error"))["message"]
        await anon.send({"type": "auth", "headers": {"x-user-id": "bad id!", "x-org-id": "o"}})
        assert (await anon.closed())[0] == 4401

    # Clients outside a browser can authenticate on the upgrade request itself. A subscribe
    # sent at once is handled after that auth, because messages are processed in order.
    async with open_socket(main.url, who("u-ws-h", "org-ws-h")) as via_headers:
        await via_headers.send({"type": "subscribe", "channel": "job:7"})
        await via_headers.next(lambda m: m["type"] == "error")
        got = via_headers.msgs
        assert [m["type"] for m in got] == ["ready", "error"]
        assert got[0]["orgId"] == "org-ws-h"
        assert "REDIS_URL" in got[1]["message"]

    # Other paths are refused with 404 at once, not left open until the server timeout.
    t0 = time.monotonic()
    with pytest.raises(InvalidStatus) as refused:
        async with connect(main.url.replace("http", "ws", 1) + "/not-ws"):
            pass
    assert refused.value.response.status_code == 404
    assert time.monotonic() - t0 < 5

    async with open_socket(main.url) as s:
        await s.send({"type": "auth", "headers": who("u-ws", "org-ws")})
        assert (await s.next(lambda m: m["type"] == "ready"))["orgId"] == "org-ws"
        await s.send("not json")  # valid JSON (a string), but not an object
        await s.ws.send("{oops")
        json_error = await s.next(lambda m: m["type"] == "error" and "JSON" in m.get("message", ""))
        assert "JSON" in json_error["message"]
        await s.send({"type": "subscribe", "channel": "design:1"})
        assert "job:<id>" in (await s.next(lambda m: m.get("channel") == "design:1"))["message"]
        await s.send({"type": "subscribe", "channel": "job:1"})
        assert "REDIS_URL" in (await s.next(lambda m: m.get("channel") == "job:1"))["message"]


async def test_job_progress_over_websocket_with_the_work_done_by_a_separate_worker(
    stack: Stack, redis_url: str
) -> None:
    queue = {"redis_url": redis_url, "queue_prefix": QPREFIX + "-ws", "queue_wait_ms": 300}
    stop = asyncio.Event()
    worker_task: asyncio.Task[None] | None = None
    final = ("completed", "failed")
    # The API serves HTTP and the socket, and runs no jobs.
    async with stack.server(**queue, queue_worker="off") as api, AsyncExitStack() as sockets:

        async def socket() -> Socket:
            return await sockets.enter_async_context(open_socket(api.url))

        try:
            h = who("u-ws2", "org-ws2")
            # Nothing consumes the queue yet: async answers 202, and a waiting request
            # gives up after QUEUE_WAIT_MS.
            dirs = await api.post(
                "/ai/directions",
                h,
                {"productName": "Chai", "category": "food", "minimalism": 30, "async": True},
            )
            assert dirs.status == 202, ok(dirs)
            assert dirs.data["statusUrl"] == "/jobs/" + dirs.data["jobId"]
            direction = {
                "id": "d1", "name": "Bold", "rationale": "r", "minimalism": 40, "seed": 7,
                "palette": ["#112233"], "motif": "organic",
            }  # fmt: skip
            art = await api.post(
                "/ai/artwork",
                h,
                {
                    "direction": direction,
                    "panelId": "front",
                    "role": "front",
                    "widthMm": 90,
                    "heightMm": 150,
                    "productName": "Chai",
                },
            )
            assert art.status == 202, ok(art)

            s, other = await socket(), await socket()
            await s.send({"type": "auth", "headers": h})
            await other.send({"type": "auth", "headers": who("u-ws3", "org-ws3")})
            await s.next(lambda m: m["type"] == "ready")
            await other.next(lambda m: m["type"] == "ready")
            ch_dirs, ch_art = "job:" + dirs.data["jobId"], "job:" + art.data["jobId"]
            await s.send({"type": "subscribe", "channel": ch_dirs})
            await s.send({"type": "subscribe", "channel": ch_art})
            await other.send({"type": "subscribe", "channel": ch_dirs})
            snapshot = await s.next(lambda m: m["type"] == "snapshot" and m["channel"] == ch_dirs)
            assert snapshot["data"]["state"] == "waiting"
            snapshot = await s.next(lambda m: m["type"] == "snapshot" and m["channel"] == ch_art)
            assert snapshot["data"]["state"] == "waiting"
            # Another org cannot follow the job, and learns nothing about it.
            assert (await other.next(lambda m: m.get("channel") == ch_dirs))["message"] == "job not found"

            # The credit gate checks the balance when a job is queued; the job spends when it runs.
            # A FREE org (30 credits) can queue 4 direction sets (10 each) while nothing runs: the
            # fourth fails in the worker with 402, and the socket reports that status.
            poor = who("u-ws4", "org-ws4")
            poor_ids = []
            for i in range(4):
                body = {
                    "productName": "x",
                    "category": "food",
                    "minimalism": 50,
                    "baseSeed": i,
                    "async": True,
                }
                r = await api.post("/ai/directions", poor, body)
                assert r.status == 202, ok(r)
                poor_ids.append(r.data["jobId"])
            p = await socket()
            await p.send({"type": "auth", "headers": poor})
            await p.next(lambda m: m["type"] == "ready")
            for job_id in poor_ids:
                await p.send({"type": "subscribe", "channel": "job:" + job_id})

            # Start the worker: progress and the result arrive through Redis on the API's socket.
            # (NestFactory.createApplicationContext in the TS test: same process, its own app.)
            worker_task = asyncio.create_task(worker.run(stack.settings(**queue), stop))
            done_dirs = await s.next(lambda m: m.get("channel") == ch_dirs and m["type"] in final)
            assert done_dirs["type"] == "completed", stringify(done_dirs)
            assert len(done_dirs["data"]["result"]["directions"]) == 6

            done_art = await s.next(lambda m: m.get("channel") == ch_art and m["type"] in final)
            assert done_art["type"] == "completed", stringify(done_art)
            assert "<svg" in done_art["data"]["result"]["svg"]
            # 30 credits, minus 10 for directions and 2 for artwork; the jobs may finish in either order.
            remaining = [
                done_dirs["data"]["result"]["creditsRemaining"],
                done_art["data"]["result"]["creditsRemaining"],
            ]
            assert min(remaining) == 18

            # Progress came before the terminal message, in order, ending at the "saving" stage.
            progress = [
                i for i, m in enumerate(s.msgs) if m["type"] == "progress" and m["channel"] == ch_dirs
            ]
            steps = [s.msgs[i]["data"] for i in progress]
            assert [step["stage"] for step in steps] == ["generating", "saving"]
            assert all(i == 0 or step["percent"] > steps[i - 1]["percent"] for i, step in enumerate(steps))
            assert s.msgs.index(done_dirs) > progress[-1]
            assert len([m for m in other.msgs if m["type"] in ("progress", "completed")]) == 0

            # Subscribing after the job finished gives the snapshot and the terminal message at once.
            count = len(s.msgs)
            await s.send({"type": "subscribe", "channel": ch_dirs})
            late = await s.next(lambda m: m["type"] == "completed" and m["channel"] == ch_dirs, after=count)
            assert len(late["data"]["result"]["directions"]) == 6
            assert late["data"]["progress"]["stage"] == "saving"

            ends = [
                await p.next(lambda m, c="job:" + job_id: m.get("channel") == c and m["type"] in final)
                for job_id in poor_ids
            ]
            assert sorted(m["type"] for m in ends) == ["completed", "completed", "completed", "failed"]
            failed = next(m for m in ends if m["type"] == "failed")
            assert failed["data"]["error"]["status"] == 402, stringify(failed)
            assert "insufficient credits" in failed["data"]["error"]["message"]
        finally:
            stop.set()
            if worker_task is not None:
                await worker_task
