"""Small helpers the catalog, billing and design routers share (prompt 7).

transaction(session)    prisma.$transaction(async tx => ...) for the request's session
invalid_async(call)     invalid(() => ...) from common.ts, for calls that must be awaited
FiniteRecord            zod's z.record(z.number().finite())
"""

from collections.abc import AsyncIterator, Awaitable
from contextlib import asynccontextmanager
from typing import Annotated, Any

from pydantic import AfterValidator
from sqlalchemy.ext.asyncio import AsyncSession

from app.engine import EngineUnavailable
from app.errors import ApiError, HttpError
from app.zod import ZFinite


@asynccontextmanager
async def transaction(session: AsyncSession) -> AsyncIterator[AsyncSession]:
    """One database transaction: everything inside is saved together or not at all.

    The TS routes read with `this.db` (each query on its own) and write inside
    `this.db.$transaction(async tx => ...)`. A SQLAlchemy session instead starts
    a transaction by itself on its first query and keeps it open, so a route
    that has already read something is "in a transaction" when it reaches its
    writes, and `session.begin()` would refuse to start another. So the reads'
    transaction is ended first (it changed nothing, so committing it saves
    nothing), and the writes get a transaction of their own, as in TS. Advisory
    locks taken inside are held until the block ends.
    """
    await session.commit()
    async with session.begin():
        yield session


async def invalid_async[T](call: Awaitable[T]) -> T:
    """`invalid(() => ...)` for work that has to be awaited: any failure is bad input, 422 (shape A).

    The TS helper catches everything except an HttpException and answers 422
    with the error's message; `app.errors.invalid` does the same for plain
    functions. Engine calls are async here (they go to the engine bridge), so
    they need this version. Two kinds of error pass through unchanged:
    - ApiError: it already has its status, as in TS;
    - EngineUnavailable: the bridge could not be asked at all. The TS API had no
      bridge, so this is never the caller's fault; it stays a 500 (PORTING_NOTES.md,
      prompt 5).
    """
    try:
        return await call
    except (ApiError, EngineUnavailable):
        raise
    except Exception as exc:
        raise HttpError(422, str(exc)) from exc


def _drop_proto_key(record: dict[str, Any]) -> dict[str, Any]:
    # zod's z.record checks every key, then leaves "__proto__" out of the object
    # it returns (JavaScript would otherwise change the object's prototype).
    # Measured with zod 3.25.76: {"__proto__": 5, "L": 1} parses to {"L": 1}.
    record.pop("__proto__", None)
    return record


# z.record(z.number().finite()): string keys, finite numbers, keys in the order
# they were sent. Ints stay ints (90, not 90.0); the design hash depends on how
# numbers are printed, and js_stringify prints 90 and 90.0 alike anyway.
FiniteRecord = Annotated[dict[str, ZFinite], AfterValidator(_drop_proto_key)]
