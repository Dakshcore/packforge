"""Database sessions for routes.

A route that needs the database declares a session parameter:

    async def create_project(session: Annotated[AsyncSession, Depends(get_session)]):
        async with session.begin():        # one transaction; commits at the end
            session.add(Project(...))

Each request gets its own session, closed when the request ends.
"""

from collections.abc import AsyncIterator

from fastapi import Request
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker


def create_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    # expire_on_commit=False: objects stay readable after commit, so a route can
    # build its response from them. Async code cannot reload them silently.
    return async_sessionmaker(engine, expire_on_commit=False)


async def get_session(request: Request) -> AsyncIterator[AsyncSession]:
    """FastAPI dependency: a session for this request."""
    async with request.app.state.sessionmaker() as session:
        yield session
