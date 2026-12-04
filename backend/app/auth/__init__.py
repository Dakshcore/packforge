"""Authentication and roles (the auth parts of apps/api/src/common.ts).

    from app.auth import CurrentCtx, require_editor

    @router.post("/projects")
    async def create_project(ctx: CurrentCtx, body: ProjectIn) -> ...:
        require_editor(ctx)
        ...

- identity.py: authenticate() (AUTH_MODE=clerk or dev-headers), ensure_user(),
  and the CurrentCtx dependency.
- clerk.py: checking Clerk session tokens exactly as @clerk/backend does.
- context.py: RequestCtx and the role checks.
"""

from app.auth.context import ROLES, RequestCtx, Role, require_admin, require_editor
from app.auth.identity import CurrentCtx, authenticate, current_ctx, make_token_verifier, role_from_clerk

__all__ = [
    "ROLES",
    "CurrentCtx",
    "RequestCtx",
    "Role",
    "authenticate",
    "current_ctx",
    "make_token_verifier",
    "require_admin",
    "require_editor",
    "role_from_clerk",
]
