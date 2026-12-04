"""Audit events (audit() in apps/api/src/common.ts): who did what to which entity, in which org.

Write the event in the same transaction as the change it records, so either
both are saved or neither is.
"""

from typing import Any, Final

from sqlalchemy import JSON
from sqlalchemy.ext.asyncio import AsyncSession

from app.auth.context import RequestCtx
from app.db.models import AuditEvent
from app.domain.shared.js import js_clone


class _NoData:
    def __repr__(self) -> str:
        return "NO_DATA"


# "No data argument", which is different from data=None (see audit below).
NO_DATA: Final = _NoData()


async def audit(
    session: AsyncSession,
    ctx: RequestCtx,
    action: str,
    entity_type: str,
    entity_id: str,
    data: Any = NO_DATA,
) -> AuditEvent:
    """Record one event. `data`, when given, is stored as JSON after a JSON round trip.

    The round trip (JSON.parse(JSON.stringify(data)) in the TS code) turns NaN
    into null, 45.0 into 45, and drops nothing else for plain data. Pass plain
    dicts, not Pydantic models.

    Without `data` the column is SQL NULL. With `data=None` it is the JSON
    value `null`, as Prisma stores `json(null)`. Both read back as None in
    Python, but `data IS NULL` in SQL only finds the first.
    """
    row = AuditEvent(
        org_id=ctx.org_id, actor_id=ctx.user_id, action=action, entity_type=entity_type, entity_id=entity_id
    )
    if data is not NO_DATA:
        value = js_clone(data)
        # The column is set up to store Python None as SQL NULL; JSON.NULL asks for JSON null.
        row.data = JSON.NULL if value is None else value
    session.add(row)
    await session.flush()
    return row
