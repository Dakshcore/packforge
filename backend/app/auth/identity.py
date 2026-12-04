"""Authentication: who is calling, from the request headers (authenticate() in apps/api/src/common.ts).

Two modes, chosen by AUTH_MODE:

- `clerk`: the caller sends "Authorization: Bearer <Clerk session token>".
  The token is checked (app/auth/clerk.py), then the user id, the active
  organization and the org role are read from its claims. A user with no
  active organization works in a personal workspace whose org id is their
  user id, as Owner.
- `dev-headers`: the caller simply states x-user-id, x-org-id and (optionally)
  x-role. For local development and tests only: refused when NODE_ENV is
  production, whatever AUTH_MODE says.

Anything else answers 401 to every request that needs a user.

After that, ensure_user() makes sure the org and the user exist in the
database (the first request from a new org creates it on the FREE plan, with
its 30 free credits), and the stored role is what the route sees.
"""

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from fastapi import Depends, Request
from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker

from app import ledger
from app.auth.clerk import ClerkTokenVerifier
from app.auth.context import ROLES, RequestCtx, Role
from app.config import Settings
from app.db.locks import advisory_xact_lock
from app.db.models import Org, User
from app.domain.collab import PLANS
from app.domain.shared.js import js_string, js_trim
from app.errors import HttpError

# User and org ids must look like Clerk ids (user_2abc..., org_2abc...) or
# simple dev ids. Used with fullmatch: the whole string must match.
_ID_RE = re.compile(r"[A-Za-z0-9_-]{1,64}")
_NOT_CONFIGURED = (
    "authentication is not configured"
    " (set AUTH_MODE=clerk; AUTH_MODE=dev-headers works outside production only)"
)
_CLERK_NOT_CONFIGURED = (
    "authentication is not configured (AUTH_MODE=clerk needs CLERK_SECRET_KEY or CLERK_JWT_KEY)"
)


def _is_id(value: str) -> bool:
    return _ID_RE.fullmatch(value) is not None


def env_list(value: str | None) -> list[str]:
    """A comma-separated setting as a list: items trimmed, empty items dropped."""
    return [item for item in (js_trim(part) for part in (value or "").split(",")) if item]


# --- request headers, as Node presents them ---

# Node keeps only the first value of these when a request repeats them
# (IncomingMessage in node:http); every other repeated header is joined.
_FIRST_VALUE_WINS = frozenset(
    {
        "age", "authorization", "content-length", "content-type", "etag", "expires", "from", "host",
        "if-modified-since", "if-unmodified-since", "last-modified", "location", "max-forwards",
        "proxy-authorization", "referer", "retry-after", "server", "user-agent",
    }
)  # fmt: skip


def node_headers(raw: Iterable[tuple[bytes, bytes]]) -> dict[str, str]:
    """Request headers the way the TS code saw them (`req.headers` in Node).

    Names are lower case. A repeated header becomes one value joined with ", "
    (cookies with "; "), except the headers above, where the first one wins.
    So two x-user-id headers give "a, b", which then fails the id check,
    while a second Authorization header is ignored. Bytes are read as
    Latin-1, as Node does.
    """
    headers: dict[str, str] = {}
    for raw_name, raw_value in raw:
        name = raw_name.decode("latin-1").lower()
        value = raw_value.decode("latin-1")
        if name not in headers:
            headers[name] = value
        elif name in _FIRST_VALUE_WINS:
            continue
        else:
            headers[name] += ("; " if name == "cookie" else ", ") + value
    return headers


# --- who the request says it is ---


@dataclass(frozen=True)
class Identity:
    user_id: str
    org_id: str
    role: Role
    org_name: str  # the name a new org gets: its Clerk slug, else its id


def role_from_clerk(raw: Any) -> Role:
    """Map a Clerk organization role onto a PackForge role. Unknown roles get read-only access.

    "org:admin" / "admin" / "owner" -> Owner; "org:member" / "member" / "editor"
    -> Editor; anything else (custom roles, missing, null) -> Viewer. The value
    is turned into text first, as JavaScript's String() would: a list
    ["admin"] reads as "admin" and so maps to Owner.
    """
    text = "" if raw is None else js_string(raw)
    text = text.removeprefix("org:")
    if text in ("admin", "owner"):
        return "Owner"
    if text in ("member", "editor"):
        return "Editor"
    return "Viewer"


def _string_or(value: Any, fallback: Any) -> Any:
    return value if isinstance(value, str) else fallback


async def clerk_identity(
    headers: Mapping[str, str], settings: Settings, verifier: ClerkTokenVerifier
) -> Identity:
    if not settings.clerk_secret_key and not settings.clerk_jwt_key:
        raise HttpError(401, _CLERK_NOT_CONFIGURED)
    header = headers.get("authorization", "")
    token = js_trim(header[7:]) if header.startswith("Bearer ") else ""
    if not token:
        raise HttpError(401, "sign in required")
    try:
        claims = await verifier.verify(token)
    except Exception as exc:
        # Every failure, including Clerk being unreachable, is the same 401.
        raise HttpError(401, "invalid or expired session token") from exc
    if claims.get("sts") == "pending":
        raise HttpError(401, "session is not active yet")
    sub = claims.get("sub")
    user_id = "" if sub is None else js_string(sub)
    # Version 2 tokens carry the active organization in `o` ({id, rol, slg});
    # version 1 tokens used org_id / org_role / org_slug.
    o = claims.get("o")
    if not isinstance(o, dict):
        o = {}  # `claims.o ?? {}`; reading a field off a string or number gives undefined too
    clerk_org = _string_or(o.get("id"), _string_or(claims.get("org_id"), ""))
    # No active organization: a personal workspace keyed by the user id.
    org_id = clerk_org or user_id
    if not _is_id(user_id) or not _is_id(org_id):
        raise HttpError(401, "session token has no usable user or organization id")
    raw_role = o.get("rol")
    if raw_role is None:
        raw_role = claims.get("org_role")
    role: Role = role_from_clerk(raw_role) if clerk_org else "Owner"
    slug = _string_or(o.get("slg"), _string_or(claims.get("org_slug"), ""))
    return Identity(user_id=user_id, org_id=org_id, role=role, org_name=slug or org_id)


def dev_identity(headers: Mapping[str, str]) -> Identity:
    user_id = headers.get("x-user-id", "")
    org_id = headers.get("x-org-id", "")
    if not _is_id(user_id) or not _is_id(org_id):
        raise HttpError(401, "x-user-id and x-org-id headers are required")
    # Owner only when the header is absent; an empty x-role is refused.
    role = headers.get("x-role", "Owner")
    if role not in ROLES:
        raise HttpError(401, "x-role must be Owner, Editor or Viewer")
    return Identity(user_id=user_id, org_id=org_id, role=role, org_name=org_id)  # type: ignore[arg-type]


# --- the database side ---


@dataclass(frozen=True)
class StoredUser:
    org_id: str
    role: str


async def ensure_user(
    sessions: async_sessionmaker[AsyncSession], identity: Identity, sync: bool
) -> StoredUser:
    """The user's stored org and role, creating the org and user on first sight.

    sync=True (Clerk): Clerk is the source of truth, so a changed org or role
    is written back on every request. sync=False (dev headers): the first role
    and org a user was seen with stick; a request naming another org then
    fails in authenticate() with 403.

    A new org starts on the FREE plan with a `subscription_grant` of its
    monthly credits (30). The lock on "org:<id>" makes concurrent first
    requests create the org and grant the credits exactly once.
    """
    async with sessions() as session:
        existing = await session.get(User, identity.user_id)
        if existing and (not sync or (existing.org_id == identity.org_id and existing.role == identity.role)):
            return StoredUser(existing.org_id, existing.role)
    async with sessions() as session, session.begin():
        await advisory_xact_lock(session, "org:" + identity.org_id)
        # Read again under the lock: a concurrent request may have created the user meanwhile.
        again = await session.get(User, identity.user_id)
        if again and not sync:
            return StoredUser(again.org_id, again.role)
        if await session.get(Org, identity.org_id) is None:
            session.add(Org(id=identity.org_id, name=identity.org_name))
            await session.flush()
            free_credits = PLANS["FREE"]["monthlyCredits"]
            await ledger.grant(session, identity.org_id, "subscription_grant", free_credits)
        if again:
            again.org_id = identity.org_id
            again.role = identity.role
        else:
            session.add(User(id=identity.user_id, org_id=identity.org_id, role=identity.role))
        return StoredUser(identity.org_id, identity.role)  # committed as the block closes


async def authenticate(
    sessions: async_sessionmaker[AsyncSession],
    headers: Mapping[str, str],
    settings: Settings,
    verifier: ClerkTokenVerifier,
) -> RequestCtx:
    """Resolve the caller from request headers (lower-case names, see node_headers), or raise 401/403.

    Used for HTTP requests (the `CurrentCtx` dependency) and, from a later
    prompt, the job progress socket, so both accept exactly the same callers.
    """
    mode = settings.auth_mode
    if mode == "clerk":
        identity = await clerk_identity(headers, settings, verifier)
    elif mode == "dev-headers" and not settings.is_production:
        identity = dev_identity(headers)
    else:
        raise HttpError(401, _NOT_CONFIGURED)
    user = await ensure_user(sessions, identity, sync=mode == "clerk")
    if user.org_id != identity.org_id:
        raise HttpError(403, "user does not belong to this org")
    return RequestCtx(
        user_id=identity.user_id,
        org_id=identity.org_id,
        role=user.role,
        is_admin=identity.user_id in env_list(settings.admin_user_ids),
    )


def make_token_verifier(settings: Settings) -> ClerkTokenVerifier:
    """The Clerk token checker for these settings. Holds no connection; create one per app."""
    return ClerkTokenVerifier(
        secret_key=settings.clerk_secret_key,
        jwt_key=settings.clerk_jwt_key,
        authorized_parties=env_list(settings.clerk_authorized_parties),
    )


async def current_ctx(request: Request) -> RequestCtx:
    """FastAPI dependency: the authenticated caller, or 401/403.

    Declaring it on a route makes it run before the body is validated, as the
    NestJS guard runs before the validation pipe: a request that is both
    unauthenticated and invalid gets 401, not 400.
    """
    state = request.app.state
    ctx = await authenticate(
        state.sessionmaker, node_headers(request.scope["headers"]), state.settings, state.token_verifier
    )
    request.state.ctx = ctx
    return ctx


# Use as a route parameter: `async def route(ctx: CurrentCtx, body: SomeModel): ...`
CurrentCtx = Annotated[RequestCtx, Depends(current_ctx)]
