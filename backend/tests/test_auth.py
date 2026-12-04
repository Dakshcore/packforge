"""Authentication: role mapping, dev headers, Clerk tokens, first sight of an org, role checks.

The HTTP tests mount a few test-only routes (the real routes come in later
prompts): GET /me returns the request context as GET /billing/me does, POST
/things needs an Editor, GET /admin-only needs a platform admin.

The Clerk part ports "AUTH_MODE=clerk verifies session tokens and maps org and
role" from apps/api/test/e2e.test.mjs: the test signs its own tokens and gives
the API the public key as CLERK_JWT_KEY, so no network is needed.
"""

import asyncio
import json
import time
from collections.abc import AsyncIterator
from typing import Any

import httpx
import jwt
import pytest
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from fastapi import APIRouter, FastAPI, Request
from sqlalchemy import func, select

from app import ledger
from app.auth import CurrentCtx, RequestCtx, authenticate, require_admin, require_editor, role_from_clerk
from app.auth.identity import Identity, dev_identity, ensure_user, env_list, node_headers
from app.db.engine import create_engine
from app.db.models import LedgerEntry, Org, User
from app.db.session import create_sessionmaker
from app.errors import HttpError
from app.main import create_app
from app.schema import ApiModel
from tests.helpers import client_for, make_settings

# --- role mapping ---

# Checked against Node with a copy of roleFromClerk from common.ts. JSON text
# in, PackForge role out; None stands for a missing claim.
ROLE_CASES = [
    ('"org:admin"', "Owner"), ('"admin"', "Owner"), ('"owner"', "Owner"), ('"org:owner"', "Owner"),
    ('"org:member"', "Editor"), ('"member"', "Editor"), ('"editor"', "Editor"), ('"org:editor"', "Editor"),
    # Only one "org:" is removed, and matching is exact (case, spaces).
    ('"org:org:admin"', "Viewer"), ('"Admin"', "Viewer"), ('" admin"', "Viewer"), ('"admin "', "Viewer"),
    ('"ORG:admin"', "Viewer"), ('"org:Admin"', "Viewer"),
    # Anything unknown gets read-only access, custom Clerk roles included.
    ('"org:"', "Viewer"), ('""', "Viewer"), ("null", "Viewer"), (None, "Viewer"),
    ('"basic_member"', "Viewer"), ('"org:viewer"', "Viewer"), ('"org:basic_member"', "Viewer"),
    # Not a string: JavaScript's String() first, so a one-item list reads as its item.
    ('["admin"]', "Owner"), ('["org:admin"]', "Owner"), ('["admin","x"]', "Viewer"),
    ('[["member"]]', "Editor"),
    ("[]", "Viewer"), ("[null]", "Viewer"), ("{}", "Viewer"), ("1", "Viewer"), ("0", "Viewer"),
    ("true", "Viewer"), ("false", "Viewer"),
]  # fmt: skip


@pytest.mark.parametrize(("raw", "role"), ROLE_CASES)
def test_role_from_clerk(raw: str | None, role: str) -> None:
    assert role_from_clerk(None if raw is None else json.loads(raw)) == role


def test_env_list_trims_and_drops_empty_items() -> None:
    assert env_list(None) == []
    assert env_list("") == []
    assert env_list(" a , b,, c , ") == ["a", "b", "c"]  # JavaScript's trim also removes U+00A0


# --- headers ---


def test_repeated_headers_are_joined_except_authorization() -> None:
    raw = [
        (b"X-User-Id", b"u1"),
        (b"x-user-id", b"u2"),
        (b"Authorization", b"Bearer first"),
        (b"authorization", b"Bearer second"),
        (b"cookie", b"a=1"),
        (b"cookie", b"b=2"),
        (b"x-name", "café".encode("latin-1")),
    ]
    assert node_headers(raw) == {
        "x-user-id": "u1, u2",
        "authorization": "Bearer first",
        "cookie": "a=1; b=2",
        "x-name": "café",
    }


# --- dev headers ---


def headers(user: str | None = None, org: str | None = None, role: str | None = None) -> dict[str, str]:
    out = {}
    if user is not None:
        out["x-user-id"] = user
    if org is not None:
        out["x-org-id"] = org
    if role is not None:
        out["x-role"] = role
    return out


@pytest.mark.parametrize(
    "given",
    [
        headers(),
        headers(user="u-a"),
        headers(org="org-a"),
        headers(user="", org="org-a"),
        headers(user="u a", org="org-a"),
        headers(user="u.a", org="org-a"),
        headers(user="u-a", org="org/a"),
        headers(user="u" * 65, org="org-a"),
        headers(user="u-a\n", org="org-a"),
        headers(user="u-a, u-b", org="org-a"),  # what a repeated header becomes
        headers(user="ü", org="org-a"),
    ],
)
def test_dev_headers_need_valid_ids(given: dict[str, str]) -> None:
    with pytest.raises(HttpError) as caught:
        dev_identity(given)
    assert caught.value.status == 401
    assert caught.value.body["message"] == "x-user-id and x-org-id headers are required"


@pytest.mark.parametrize("role", ["Boss", "owner", "", " Owner", "Owner, Viewer"])
def test_dev_headers_refuse_unknown_roles(role: str) -> None:
    with pytest.raises(HttpError) as caught:
        dev_identity(headers("u-a", "org-a", role))
    assert caught.value.body == {
        "message": "x-role must be Owner, Editor or Viewer",
        "error": "Unauthorized",
        "statusCode": 401,
    }


def test_dev_headers_default_to_owner_and_accept_64_characters() -> None:
    assert dev_identity(headers("u-a", "org_A-1")) == Identity("u-a", "org_A-1", "Owner", "org_A-1")
    assert dev_identity(headers("u" * 64, "o", "Viewer")).role == "Viewer"


# --- authenticate(): which mode, without a database ---

NOT_CONFIGURED = (
    "authentication is not configured"
    " (set AUTH_MODE=clerk; AUTH_MODE=dev-headers works outside production only)"
)


@pytest.mark.parametrize(
    "settings",
    [
        {},
        {"auth_mode": "none"},
        {"auth_mode": "Clerk"},
        {"auth_mode": "dev-headers", "node_env": "production"},
    ],
)
async def test_unconfigured_or_production_dev_headers_are_refused(settings: dict[str, Any]) -> None:
    configured = make_settings(**settings)
    with pytest.raises(HttpError) as caught:
        await authenticate(None, headers("u-a", "org-a"), configured, None)  # type: ignore[arg-type]
    assert caught.value.status == 401
    assert caught.value.body["message"] == NOT_CONFIGURED


async def test_clerk_mode_without_keys_is_refused() -> None:
    with pytest.raises(HttpError) as caught:
        await authenticate(None, {"authorization": "Bearer x"}, make_settings(auth_mode="clerk"), None)  # type: ignore[arg-type]
    assert caught.value.body["message"] == (
        "authentication is not configured (AUTH_MODE=clerk needs CLERK_SECRET_KEY or CLERK_JWT_KEY)"
    )


# --- over HTTP, with a database ---


class ThingIn(ApiModel):
    name: str


def auth_app(**settings: Any) -> FastAPI:
    app = create_app(make_settings(**settings))
    router = APIRouter()

    @router.get("/me")
    async def me(ctx: CurrentCtx) -> RequestCtx:
        return ctx

    @router.post("/things", status_code=201)
    async def make_thing(ctx: CurrentCtx, body: ThingIn) -> dict[str, str]:
        require_editor(ctx)  # after validation, as in the TS routes
        return {"name": body.name}

    @router.get("/admin-only")
    async def admin_only(ctx: CurrentCtx) -> dict[str, bool]:
        require_admin(ctx)
        return {"ok": True}

    @router.get("/credits")
    async def credits(ctx: CurrentCtx, request: Request) -> dict[str, int]:
        async with request.app.state.sessionmaker() as session:
            return {"credits": await ledger.balance(session, ctx.org_id)}

    app.include_router(router)
    return app


@pytest.fixture
async def dev(tables_url: str) -> AsyncIterator[httpx.AsyncClient]:
    async with client_for(
        auth_app(database_url=tables_url, auth_mode="dev-headers", admin_user_ids="admin1")
    ) as c:
        yield c


async def count(url: str, model: type, **where: Any) -> int:
    engine = create_engine(url)
    try:
        async with create_sessionmaker(engine)() as session:
            query = select(func.count()).select_from(model).filter_by(**where)
            return (await session.execute(query)).scalar_one()
    finally:
        await engine.dispose()


async def test_dev_headers_first_sight_creates_org_with_free_credits(
    dev: httpx.AsyncClient, tables_url: str
) -> None:
    response = await dev.get("/me", headers=headers("u-a", "org-a"))
    assert response.status_code == 200
    assert response.json() == {"userId": "u-a", "orgId": "org-a", "role": "Owner", "isAdmin": False}
    assert (await dev.get("/credits", headers=headers("u-a", "org-a"))).json() == {"credits": 30}
    assert await count(tables_url, Org, id="org-a") == 1
    assert await count(tables_url, LedgerEntry, org_id="org-a", reason="subscription_grant", credit=30) == 1


async def test_health_is_public_but_routes_need_auth(dev: httpx.AsyncClient) -> None:
    assert (await dev.get("/health")).status_code == 200
    missing = await dev.get("/me")
    assert missing.status_code == 401
    assert missing.json() == {
        "message": "x-user-id and x-org-id headers are required",
        "error": "Unauthorized",
        "statusCode": 401,
    }
    assert (await dev.get("/me", headers=headers("u-a", "org-a", "Boss"))).status_code == 401


async def test_dev_headers_keep_the_first_role_and_org(dev: httpx.AsyncClient) -> None:
    assert (await dev.get("/me", headers=headers("u-v", "org-v", "Viewer"))).json()["role"] == "Viewer"
    # Later requests cannot promote themselves: the stored role wins.
    assert (await dev.get("/me", headers=headers("u-v", "org-v", "Owner"))).json()["role"] == "Viewer"
    moved = await dev.get("/me", headers=headers("u-v", "org-other"))
    assert moved.status_code == 403
    assert moved.json() == {
        "message": "user does not belong to this org",
        "error": "Forbidden",
        "statusCode": 403,
    }


async def test_viewers_are_refused_after_validation(dev: httpx.AsyncClient) -> None:
    viewer = headers("u-view", "org-r", "Viewer")
    editor = headers("u-edit", "org-r", "Editor")
    # No credentials and a bad body: authentication comes first (401, not 400).
    assert (await dev.post("/things", json={})).status_code == 401
    # A Viewer with a bad body: validation comes first (400), then the role check (403).
    assert (await dev.post("/things", headers=viewer, json={})).status_code == 400
    refused = await dev.post("/things", headers=viewer, json={"name": "x"})
    assert refused.status_code == 403
    assert refused.json() == {
        "message": "Viewers have read-only access",
        "error": "Forbidden",
        "statusCode": 403,
    }
    assert (await dev.post("/things", headers=editor, json={"name": "x"})).status_code == 201


async def test_platform_admins_come_from_admin_user_ids(dev: httpx.AsyncClient) -> None:
    refused = await dev.get("/admin-only", headers=headers("u-a", "org-a"))
    assert refused.status_code == 403
    assert refused.json()["message"] == "platform admin only"
    admin = headers("admin1", "org-platform")
    assert (await dev.get("/admin-only", headers=admin)).json() == {"ok": True}
    assert (await dev.get("/me", headers=admin)).json()["isAdmin"] is True


async def test_concurrent_first_requests_create_one_org_and_one_grant(tables_url: str) -> None:
    engine = create_engine(tables_url)
    sessions = create_sessionmaker(engine)
    try:
        identities = [Identity(f"u-{n}", "org-race", "Owner", "org-race") for n in range(8)]
        identities += [Identity("u-0", "org-race", "Owner", "org-race")] * 4  # one user, several tabs
        users = await asyncio.gather(*(ensure_user(sessions, i, sync=False) for i in identities))
        assert {(u.org_id, u.role) for u in users} == {("org-race", "Owner")}
    finally:
        await engine.dispose()
    assert await count(tables_url, Org, id="org-race") == 1
    assert await count(tables_url, User, org_id="org-race") == 8
    assert await count(tables_url, LedgerEntry, org_id="org-race") == 1


# --- Clerk mode ---

PARTIES = "http://localhost:3000"


class Signer:
    """Signs session tokens like Clerk's, with a key made for the test."""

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
        header = {"kid": "test", "cat": "cl_B7d4PD111AAA"}
        return jwt.encode(payload, key or self.key, algorithm="RS256", headers=header)

    def bearer(self, **claims: Any) -> dict[str, str]:
        return {"authorization": "Bearer " + self.token(**claims)}


@pytest.fixture(scope="module")
def signer() -> Signer:
    return Signer()


@pytest.fixture
async def clerk(tables_url: str, signer: Signer) -> AsyncIterator[httpx.AsyncClient]:
    app = auth_app(
        database_url=tables_url,
        auth_mode="clerk",
        clerk_jwt_key=signer.public_pem,
        clerk_authorized_parties=PARTIES,
    )
    async with client_for(app) as c:
        yield c


async def test_clerk_tokens_are_checked(clerk: httpx.AsyncClient, signer: Signer) -> None:
    other = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    assert (await clerk.get("/health")).status_code == 200
    missing = await clerk.get("/me")
    assert missing.status_code == 401
    assert missing.json()["message"] == "sign in required"
    assert (await clerk.get("/me", headers=headers("u-x", "org-x"))).json()["message"] == "sign in required"
    bad = [
        {"authorization": "Bearer not-a-token"},
        {"authorization": "Bearer " + signer.token(key=other, sub="user_a")},  # wrong key
        signer.bearer(sub="user_a", exp=signer.now - 600),  # expired
        signer.bearer(sub="user_a", azp="https://evil.example"),  # not an authorized party
    ]
    for given in bad:
        response = await clerk.get("/me", headers=given)
        assert response.status_code == 401
        assert response.json() == {
            "message": "invalid or expired session token",
            "error": "Unauthorized",
            "statusCode": 401,
        }
    # The scheme must be "Bearer " exactly; anything else counts as no token.
    lower = {"authorization": "bearer " + signer.token(sub="user_a")}
    assert (await clerk.get("/me", headers=lower)).json()["message"] == "sign in required"
    assert (await clerk.get("/me", headers={"authorization": "Bearer    "})).json()[
        "message"
    ] == "sign in required"


async def test_clerk_maps_org_and_role(clerk: httpx.AsyncClient, signer: Signer, tables_url: str) -> None:
    admin = await clerk.get(
        "/me", headers=signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "admin", "slg": "acme"})
    )
    assert admin.status_code == 200, admin.text
    assert admin.json() == {"userId": "user_a", "orgId": "org_acme", "role": "Owner", "isAdmin": False}
    credits = await clerk.get(
        "/credits", headers=signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "admin"})
    )
    assert credits.json() == {"credits": 30}

    # A role change in Clerk takes effect on the next request.
    member = signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "member"})
    assert (await clerk.get("/me", headers=member)).json()["role"] == "Editor"
    viewer = signer.bearer(sub="user_a", o={"id": "org_acme", "rol": "some_custom_role"})
    assert (await clerk.get("/me", headers=viewer)).json()["role"] == "Viewer"
    assert (await clerk.post("/things", headers=viewer, json={"name": "nope"})).status_code == 403

    # Version 1 claims, and no active organization (personal workspace).
    v1 = signer.bearer(sub="user_b", v=1, org_id="org_acme", org_role="org:member")
    assert (await clerk.get("/me", headers=v1)).json() == {
        "userId": "user_b",
        "orgId": "org_acme",
        "role": "Editor",
        "isAdmin": False,
    }
    personal = await clerk.get("/me", headers=signer.bearer(sub="user_c"))
    assert personal.json() == {"userId": "user_c", "orgId": "user_c", "role": "Owner", "isAdmin": False}
    # Switching organization moves the user (Clerk is the source of truth).
    moved = await clerk.get("/me", headers=signer.bearer(sub="user_c", o={"id": "org_acme", "rol": "admin"}))
    assert moved.json()["orgId"] == "org_acme"
    assert (await clerk.get("/me", headers=signer.bearer(sub="user_c"))).json()["orgId"] == "user_c"

    # The org name is the slug when the token has one (v2 `slg`, v1 `org_slug`), else the id.
    engine = create_engine(tables_url)
    try:
        async with create_sessionmaker(engine)() as session:
            names = dict((await session.execute(select(Org.id, Org.name))).all())
    finally:
        await engine.dispose()
    assert names == {"org_acme": "acme", "user_c": "user_c"}


@pytest.mark.parametrize(
    ("claims", "expected"),
    [
        # `o` wins over the v1 claims; a non-string o.id falls back to org_id.
        (
            {"o": {"id": "org_v2", "rol": "admin"}, "org_id": "org_v1", "org_role": "org:member"},
            ("org_v2", "Owner"),
        ),
        ({"o": {"id": 5}, "org_id": "org_v1", "org_role": "org:member"}, ("org_v1", "Editor")),
        # o.rol null or missing falls back to org_role.
        ({"o": {"id": "org_v2", "rol": None}, "org_role": "admin"}, ("org_v2", "Owner")),
        ({"o": {"id": "org_v2"}}, ("org_v2", "Viewer")),
        # `o` that is not an object is ignored.
        ({"o": "org_x", "org_id": "org_v1", "org_role": "admin"}, ("org_v1", "Owner")),
        ({"o": None}, ("user_z", "Owner")),
        # An empty org id means no organization: personal workspace, Owner.
        ({"o": {"id": "", "rol": "member"}}, ("user_z", "Owner")),
    ],
)
async def test_clerk_claim_variants(
    clerk: httpx.AsyncClient, signer: Signer, claims: dict[str, Any], expected: tuple[str, str]
) -> None:
    response = await clerk.get("/me", headers=signer.bearer(sub="user_z", **claims))
    assert (response.json()["orgId"], response.json()["role"]) == expected


@pytest.mark.parametrize(
    ("claims", "message"),
    [
        ({"sub": "user_p", "sts": "pending"}, "session is not active yet"),
        ({"sub": ""}, "session token has no usable user or organization id"),
        ({"sub": "user p"}, "session token has no usable user or organization id"),
        ({"sub": "user_p", "o": {"id": "org/x"}}, "session token has no usable user or organization id"),
        ({"sub": "u" * 65}, "session token has no usable user or organization id"),
    ],
)
async def test_clerk_refusals_after_the_token_checks_out(
    clerk: httpx.AsyncClient, signer: Signer, claims: dict[str, Any], message: str
) -> None:
    response = await clerk.get("/me", headers=signer.bearer(**claims))
    assert response.status_code == 401
    assert response.json()["message"] == message


async def test_clerk_ignores_a_second_authorization_header(clerk: httpx.AsyncClient, signer: Signer) -> None:
    good = "Bearer " + signer.token(sub="user_h")
    # Node keeps the first Authorization header and drops the rest.
    first_good = await clerk.get("/me", headers=[("authorization", good), ("authorization", "Bearer junk")])
    assert first_good.status_code == 200
    first_bad = await clerk.get("/me", headers=[("authorization", "Bearer junk"), ("authorization", good)])
    assert first_bad.status_code == 401
