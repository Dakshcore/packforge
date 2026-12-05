"""Loading designs and their versions, shared by several routers.

From apps/api/src/designs.controller.ts, where the production and marketplace
controllers also import them from. Both answer 404 (shape A) when the row
does not exist, or (for designs) belongs to another org: callers cannot tell
"not yours" from "not there".

Also the two other helpers at the top of designs.controller.ts:
`check_materials` and `append_version` (adding a version to a design's history).
"""

from typing import Any

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth import RequestCtx
from app.db.models import Design, DesignVersion
from app.domain.cost import lookup_substrate
from app.domain.shared import DomainError
from app.domain.shared.js import js_clone
from app.errors import HttpError, must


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


def check_materials(substrate: str) -> None:
    """`checkMaterials`: refuse a substrate code the cost tables do not know.

    Raises DomainError("unknown substrate: <code>"); the routes call it inside
    their 422 helper. `lookup_substrate` also accepts the names every
    JavaScript object inherits ("constructor", ...), as `SUBSTRATES[code]`
    does in TS (PORTING_NOTES.md, prompt 4c, oddity 4).
    """
    if lookup_substrate(substrate) is None:
        raise DomainError("unknown substrate: " + substrate)


async def append_version(
    session: AsyncSession, ctx: RequestCtx, design_id: str, expected_head: str, doc: dict[str, Any]
) -> None:
    """Add `doc` as the design's new head version, but only if the head is still `expected_head`.

    `appendVersion` in designs.controller.ts; call it inside a transaction.
    Two people saving on top of the same version at once: the head moves only
    where it still equals `expected_head` (one UPDATE, so the database decides
    who was first), and the loser gets 409 "design head moved; reload and
    retry" (shape A) with nothing saved. Then the version row is inserted.

    The stored `doc` is a JSON round trip of the document (`json(doc)` in TS):
    45.0 is stored as 45, as Prisma would store it.
    """
    moved = await session.execute(
        update(Design)
        .where(Design.id == design_id, Design.org_id == ctx.org_id, Design.head_version_hash == expected_head)
        # updatedAt is set too (the column's onupdate), as Prisma's updateMany does.
        .values(head_version=doc["version"], head_version_hash=doc["versionHash"])
        # Do not try to update Design objects already loaded in this session: callers
        # do not read them after this, and the WHERE clause may not match them.
        .execution_options(synchronize_session=False)
    )
    if moved.rowcount != 1:  # type: ignore[attr-defined]
        raise HttpError(409, "design head moved; reload and retry")
    session.add(
        DesignVersion(
            design_id=design_id,
            version=doc["version"],
            version_hash=doc["versionHash"],
            # `doc.parentVersionHash ?? null`: version 1 has none.
            parent_version_hash=doc.get("parentVersionHash"),
            doc=js_clone(doc),
            created_by_id=ctx.user_id,
        )
    )
    await session.flush()
