"""Who is calling: the request context every authenticated route receives, and the role checks."""

from typing import Literal

from pydantic import ConfigDict

from app.errors import HttpError
from app.schema import ApiModel

Role = Literal["Owner", "Editor", "Viewer"]
ROLES: tuple[Role, ...] = ("Owner", "Editor", "Viewer")


class RequestCtx(ApiModel):
    """The caller, as authenticate() resolved it. GET /billing/me returns it as is:
    {"userId", "orgId", "role", "isAdmin"}, in that order.

    `role` is the role stored for the user in the database, which can differ
    from what the request said (dev headers keep the first role seen).
    `is_admin` means a platform admin (ADMIN_USER_IDS), not an org Owner.
    """

    model_config = ConfigDict(frozen=True)

    user_id: str
    org_id: str
    # A Role in practice, but typed as str: it comes from the database's text
    # column, and the TS API passes whatever is stored through unchecked.
    role: str
    is_admin: bool


def require_editor(ctx: RequestCtx) -> None:
    """Refuse Viewers (403). Call it inside the route, after the body is validated, as the TS routes do."""
    if ctx.role == "Viewer":
        raise HttpError(403, "Viewers have read-only access")


def require_admin(ctx: RequestCtx) -> None:
    """Refuse anyone not listed in ADMIN_USER_IDS (403)."""
    if not ctx.is_admin:
        raise HttpError(403, "platform admin only")
