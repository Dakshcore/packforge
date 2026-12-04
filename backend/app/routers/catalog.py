"""Catalog routes (catalog.controller.ts): health now; templates, substrates,
plans, dielines, cost and AI directions come in prompt 7."""

from typing import Annotated

from fastapi import APIRouter, Depends
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine

from app.db.engine import get_engine

router = APIRouter()


@router.get("/health")
async def health(engine: Annotated[AsyncEngine, Depends(get_engine)]) -> dict[str, str]:
    """Public. 200 {"status": "ok", "db": "ok"} when Postgres answers.

    If the database is unreachable, the query raises and the general error
    handler answers 500 {"statusCode": 500, "message": "Internal server error"},
    which is what the TS API does.
    """
    async with engine.connect() as connection:
        await connection.execute(text("SELECT 1"))
    return {"status": "ok", "db": "ok"}
