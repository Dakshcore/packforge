"""Loading designs and their versions, shared by several routers.

From apps/api/src/designs.controller.ts, where the production and marketplace
controllers also import them from. Both answer 404 (shape A) when the row
does not exist, or (for designs) belongs to another org: callers cannot tell
"not yours" from "not there".
"""

from typing import Any

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import RequestCtx
from app.db.models import Design, DesignVersion
from app.errors import must


async def load_design(session: AsyncSession, ctx: RequestCtx, design_id: str) -> Design:
    """The caller's design `design_id`, or 404 "design not found"."""
    query = select(Design).where(Design.id == design_id, Design.org_id == ctx.org_id).limit(1)
    return must((await session.execute(query)).scalar_one_or_none(), "design")


async def load_doc(session: AsyncSession, design_id: str, version_hash: str) -> dict[str, Any]:
    """The design document stored for one version, or 404 "design version not found".

    Takes no ctx: callers load the design with load_design first, which checks the org.
    """
    query = select(DesignVersion).where(
        DesignVersion.design_id == design_id, DesignVersion.version_hash == version_hash
    )
    version = must((await session.execute(query)).scalar_one_or_none(), "design version")
    return version.doc
