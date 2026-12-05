"""The billing routes (app/routers/billing.py, CONTRACT.md section 5.2) over HTTP.

Ports these cases of apps/api/test/e2e.test.mjs:
- "only a platform admin can grant credits"
- "AUTH_MODE=clerk verifies session tokens and maps org and role", against the
  real /me, /billing and /projects (tests/test_auth.py checks the same
  tokens against test-only routes)
and adds a test for every other route and error path in 5.2.
"""

import time
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa

from tests.conftest import ApiFactory
from tests.dbtools import run_script
from tests.helpers import who

ADMIN = who("admin1", "org-platform")


# --- 11: /me ---


async def test_me_returns_the_request_context(api: httpx.AsyncClient) -> None:
    response = await api.get("/me", headers=who("u-m", "org-m", "Viewer"))
    assert response.status_code == 200
    assert response.json() == {"userId": "u-m", "orgId": "org-m", "role": "Viewer", "isAdmin": False}
    assert (await api.get("/me", headers=ADMIN)).json() == {
        "userId": "admin1",
        "orgId": "org-platform",
        "role": "Owner",
        "isAdmin": True,
    }
    assert (await api.get("/me")).status_code == 401


# --- 12-13: billing summary and ledger ---


async def test_billing_summary_of_a_new_org(api: httpx.AsyncClient) -> None:
    response = await api.get("/billing", headers=who("u-b", "org-b"))
    assert response.status_code == 200
    body = response.json()
    assert list(body) == [
        "orgId", "planCode", "plan", "subscriptionProvider", "credits", "creditCostPerAction", "creditPacks",
    ]  # fmt: skip
    assert body["orgId"] == "org-b"
    assert body["planCode"] == "FREE"
    assert body["plan"]["name"] == "Free"
    assert body["subscriptionProvider"] is None
    assert body["credits"] == 30
    assert body["creditCostPerAction"] == {"generation": 10, "render": 2, "export": 5}
    assert [pack["code"] for pack in body["creditPacks"]] == ["CREDITS_100", "CREDITS_500"]


async def test_billing_summary_with_an_unknown_plan_code(api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-b2", "org-b2")
    await api.get("/me", headers=h)  # first sight creates the org
    await run_script(
        tables_url, """UPDATE "Org" SET "planCode" = 'GOLD', "subscriptionProvider" = 'stripe'"""
    )
    body = (await api.get("/billing", headers=h)).json()
    assert (body["planCode"], body["plan"], body["subscriptionProvider"]) == ("GOLD", None, "stripe")


async def test_billing_summary_without_an_org_row_is_404(api: httpx.AsyncClient, tables_url: str) -> None:
    # Cannot happen while User.orgId has its foreign key; the test drops it to
    # reach the check the TS code has.
    h = who("u-b3", "org-b3")
    await api.get("/me", headers=h)
    await run_script(
        tables_url,
        """ALTER TABLE "User" DROP CONSTRAINT "User_orgId_fkey";
        DELETE FROM "LedgerEntry"; DELETE FROM "Org";""",
    )
    response = await api.get("/billing", headers=h)
    assert response.json() == {"message": "org not found", "error": "Not Found", "statusCode": 404}


async def test_ledger_is_the_orgs_entries_oldest_first(api: httpx.AsyncClient) -> None:
    h = who("u-l", "org-l")
    early = await api.post("/admin/orgs/org-l/credits", headers=ADMIN, json={"amount": 5})
    assert early.status_code == 404  # the org does not exist until its first request
    await api.get("/me", headers=h)
    assert (await api.post("/admin/orgs/org-l/credits", headers=ADMIN, json={"amount": 5})).status_code == 200
    await api.get("/me", headers=who("u-other", "org-other"))  # another org's entries are not listed
    entries = (await api.get("/billing/ledger", headers=h)).json()
    assert [list(e) for e in entries] == [
        ["id", "reason", "debit", "credit", "balanceAfter", "refId", "createdAt"]
    ] * 2
    assert [(e["reason"], e["debit"], e["credit"], e["balanceAfter"], e["refId"]) for e in entries] == [
        ("subscription_grant", 0, 30, 30, None),
        ("purchase", 0, 5, 35, None),
    ]
    assert entries[0]["createdAt"].endswith("Z")


# --- 14: admin credit grants ---


async def test_only_a_platform_admin_can_grant_credits(api: httpx.AsyncClient) -> None:
    """e2e: "only a platform admin can grant credits"."""
    h = who("u-g", "org-g")
    assert (await api.get("/billing", headers=h)).json()["credits"] == 30
    assert (await api.post("/admin/orgs/org-g/credits", headers=h, json={"amount": 100})).status_code == 403
    granted = await api.post("/admin/orgs/org-g/credits", headers=ADMIN, json={"amount": 100})
    assert granted.status_code == 200, granted.json()
    assert granted.json() == {"orgId": "org-g", "credits": 130}
    assert (
        await api.post("/admin/orgs/org-g/credits", headers=ADMIN, json={"amount": -5})
    ).status_code == 400


async def test_grant_checks_in_order_body_role_org(api: httpx.AsyncClient) -> None:
    h = who("u-g2", "org-g2")
    await api.get("/me", headers=h)
    for amount in (0, 1_000_001, 1.5, "5", None):
        response = await api.post("/admin/orgs/org-g2/credits", headers=h, json={"amount": amount})
        assert response.status_code == 400, amount  # bad input first, even for a non-admin
    bad_reason = await api.post(
        "/admin/orgs/org-g2/credits", headers=h, json={"amount": 5, "reason": "commission"}
    )
    assert [i["path"] for i in bad_reason.json()["issues"]] == ["reason"]
    forbidden = await api.post("/admin/orgs/nope/credits", headers=h, json={"amount": 5})
    assert forbidden.json() == {"message": "platform admin only", "error": "Forbidden", "statusCode": 403}
    missing = await api.post("/admin/orgs/nope/credits", headers=ADMIN, json={"amount": 5})
    assert missing.json() == {"message": "org not found", "error": "Not Found", "statusCode": 404}
    # The limits themselves are allowed; 2.0 counts as an integer, as in JavaScript.
    for amount in (1, 1_000_000, 2.0):
        assert (
            await api.post("/admin/orgs/org-g2/credits", headers=ADMIN, json={"amount": amount})
        ).status_code == 200


async def test_grant_is_audited_under_the_admins_org(api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-g3", "org-g3")
    await api.get("/me", headers=h)
    response = await api.post(
        "/admin/orgs/org-g3/credits", headers=ADMIN, json={"amount": 50, "reason": "subscription_grant"}
    )
    assert response.json() == {"orgId": "org-g3", "credits": 80}
    entries = (await api.get("/billing/ledger", headers=h)).json()
    assert (entries[-1]["reason"], entries[-1]["credit"], entries[-1]["refId"]) == (
        "subscription_grant",
        50,
        None,
    )
    # TS bug kept (PORTING_NOTES.md, prompt 0, note 4): the audit row belongs to
    # the admin's org, so the target org cannot see the grant in its audit log.
    assert (await api.get("/audit", headers=h)).json() == []
    rows = (await api.get("/audit", headers=ADMIN)).json()
    assert [
        (r["orgId"], r["actorId"], r["action"], r["entityType"], r["entityId"], r["data"]) for r in rows
    ] == [
        (
            "org-platform",
            "admin1",
            "credits.grant",
            "Org",
            "org-g3",
            {"amount": 50, "reason": "subscription_grant"},
        )
    ]


# --- 15: funnel ---


async def test_funnel_of_an_empty_org(api: httpx.AsyncClient) -> None:
    response = await api.get("/analytics/funnel", headers=who("u-f", "org-f"))
    assert response.status_code == 200
    assert response.json() == {
        "counts": {"projects": 0, "designs": 0, "exports": 0, "rfqs": 0, "quotes": 0, "orders": 0},
        "conversion": [
            {"stage": "project->design", "pct": 0},
            {"stage": "design->export", "pct": 0},
            {"stage": "export->rfq", "pct": 0},
            {"stage": "rfq->quote", "pct": 0},
            {"stage": "quote->order", "pct": 0},
        ],
    }


async def test_funnel_counts_the_orgs_rows_only(api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-f2", "org-f2")
    await api.get("/me", headers=h)
    await api.get("/me", headers=who("u-f3", "org-f3"))
    # Rows written straight into the tables: projects, designs, RFQs and quotes
    # for org-f2, one of each for org-f3, and a quote on org-f3's RFQ.
    await run_script(
        tables_url,
        """
        INSERT INTO "Project" (id, "orgId", name) VALUES ('p1', 'org-f2', 'a'), ('p2', 'org-f2', 'b'),
            ('p3', 'org-f2', 'c'), ('p4', 'org-f3', 'd');
        INSERT INTO "Design"
            (id, "projectId", "orgId", "templateCode", "headVersion", "headVersionHash", "updatedAt")
            VALUES ('d1', 'p1', 'org-f2', 'STE', 1, 'h', now()), ('d2', 'p4', 'org-f3', 'STE', 1, 'h', now());
        INSERT INTO "Rfq" (id, "orgId", "designId", "designVersionHash", qty, "deadlineIso")
            VALUES ('r1', 'org-f2', 'd1', 'h', 100, '2027-01-01'),
                   ('r2', 'org-f3', 'd2', 'h', 100, '2027-01-01');
        INSERT INTO "Quote" (id, "rfqId", "factoryId", "unitPriceInr", "toolingCostInr", "leadTimeDays",
            "sampleCostInr", terms, status)
            VALUES ('q1', 'r1', 'f1', 1, 1, 1, 1, 't', 'submitted'),
                   ('q2', 'r1', 'f2', 1, 1, 1, 1, 't', 'submitted'),
                   ('q3', 'r2', 'f1', 1, 1, 1, 1, 't', 'submitted');
        """,
    )
    body = (await api.get("/analytics/funnel", headers=h)).json()
    assert body["counts"] == {"projects": 3, "designs": 1, "exports": 0, "rfqs": 1, "quotes": 2, "orders": 0}
    # 1/3 = 33.3%; Math.round-style rounding to one decimal.
    assert body["conversion"][0] == {"stage": "project->design", "pct": 33.3}
    assert body["conversion"][3] == {"stage": "rfq->quote", "pct": 200}


# --- 16: audit log ---


async def test_audit_log_is_newest_first_raw_rows(api: httpx.AsyncClient) -> None:
    h = who("u-au", "org-au")
    assert (await api.post("/projects", headers=h, json={"name": "one"})).status_code == 201
    assert (await api.post("/projects", headers=h, json={"name": "two"})).status_code == 201
    rows = (await api.get("/audit", headers=h)).json()
    assert [list(r) for r in rows] == [
        ["seq", "orgId", "actorId", "action", "entityType", "entityId", "data", "createdAt"]
    ] * 2
    assert rows[0]["seq"] > rows[1]["seq"]
    assert [(r["action"], r["entityType"], r["data"]) for r in rows] == [
        ("project.create", "Project", None),
        ("project.create", "Project", None),
    ]
    assert (await api.get("/audit", headers=who("u-au2", "org-au2"))).json() == []


async def test_audit_log_stops_at_200(api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-au3", "org-au3")
    await api.get("/me", headers=h)
    await run_script(
        tables_url,
        """INSERT INTO "AuditEvent" ("orgId", "actorId", action, "entityType", "entityId")
           SELECT 'org-au3', 'u-au3', 'x.' || n, 'Org', 'org-au3' FROM generate_series(1, 205) AS n""",
    )
    rows = (await api.get("/audit", headers=h)).json()
    assert len(rows) == 200
    assert (rows[0]["action"], rows[-1]["action"]) == ("x.205", "x.6")


# --- e2e: "AUTH_MODE=clerk verifies session tokens and maps org and role" ---

PARTIES = "http://localhost:3000"


class Signer:
    """Signs session tokens like Clerk's with a key made for the test (as tests/test_auth.py does)."""

    def __init__(self) -> None:
        self.key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
        self.public_pem = (
            self.key.public_key()
            .public_bytes(serialization.Encoding.PEM, serialization.PublicFormat.SubjectPublicKeyInfo)
            .decode()
        )
        self.now = int(time.time())

    def token(self, key: rsa.RSAPrivateKey | None = None, **claims: Any) -> str:
        payload = {
            "iss": "https://test.clerk.accounts.dev", "sid": "sess_1", "v": 2, "iat": self.now - 5,
            "nbf": self.now - 5, "exp": self.now + 60, "azp": PARTIES, **claims,
        }  # fmt: skip
        return jwt.encode(
            payload, key or self.key, algorithm="RS256", headers={"kid": "test", "cat": "cl_B7d4PD111AAA"}
        )

    def bearer(self, key: rsa.RSAPrivateKey | None = None, **claims: Any) -> dict[str, str]:
        return {"authorization": "Bearer " + self.token(key, **claims)}


@pytest.fixture(scope="module")
def signer() -> Signer:
    return Signer()


async def test_clerk_mode_against_the_real_routes(api_factory: ApiFactory, signer: Signer) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    clerk = {"auth_mode": "clerk", "clerk_jwt_key": signer.public_pem, "clerk_authorized_parties": PARTIES}
    async with api_factory(**clerk) as api:
        assert (await api.get("/health")).status_code == 200
        assert (await api.get("/me")).status_code == 401
        assert (
            await api.get("/me", headers=who("u-x", "org-x"))
        ).status_code == 401  # dev headers are ignored
        assert (await api.get("/me", headers={"authorization": "Bearer not-a-token"})).status_code == 401
        assert (
            await api.get("/me", headers=signer.bearer(other, sub="user_a"))
        ).status_code == 401  # wrong key
        assert (
            await api.get("/me", headers=signer.bearer(sub="user_a", exp=signer.now - 600))
        ).status_code == 401
        assert (
            await api.get("/me", headers=signer.bearer(sub="user_a", azp="https://evil.example"))
        ).status_code == 401

        admin = await api.get(
            "/me", headers=signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "admin", "slg": "acme"})
        )
        assert admin.status_code == 200, admin.json()
        assert admin.json() == {"userId": "user_a", "orgId": "org_acme", "role": "Owner", "isAdmin": False}
        billing = await api.get(
            "/billing", headers=signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "admin"})
        )
        assert billing.json()["credits"] == 30

        # A role change in Clerk takes effect on the next request.
        member = signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "member"})
        assert (await api.get("/me", headers=member)).json()["role"] == "Editor"
        viewer = signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "some_custom_role"})
        assert (await api.get("/me", headers=viewer)).json()["role"] == "Viewer"
        assert (await api.post("/projects", headers=viewer, json={"name": "nope"})).status_code == 403

        # Version 1 claims, and no active organization (personal workspace).
        v1 = signer.bearer(sub="user_b", v=1, org_id="org_acme", org_role="org:member")
        assert (await api.get("/me", headers=v1)).json() == {
            "userId": "user_b", "orgId": "org_acme", "role": "Editor", "isAdmin": False,
        }  # fmt: skip
        personal = signer.bearer(sub="user_c")
        assert (await api.get("/me", headers=personal)).json() == {
            "userId": "user_c", "orgId": "user_c", "role": "Owner", "isAdmin": False,
        }  # fmt: skip
        # Switching organization moves the user and keeps data apart.
        project = await api.post("/projects", headers=personal, json={"name": "personal"})
        assert project.status_code == 201, project.json()
        acme = signer.bearer(sub="user_c", o={"id": "org_acme", "rol": "admin"})
        assert (await api.get("/projects", headers=acme)).json() == []
        assert len((await api.get("/projects", headers=signer.bearer(sub="user_c"))).json()) == 1

    # No key configured: every token is refused.
    async with api_factory(auth_mode="clerk", clerk_authorized_parties=PARTIES) as api:
        assert (await api.get("/me", headers=signer.bearer(sub="user_a"))).status_code == 401
