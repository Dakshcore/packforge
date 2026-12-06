"""Prisma-style DATABASE_URLs are translated for SQLAlchemy + asyncpg."""

import asyncio
import time

import pytest
from sqlalchemy import exc, pool, text

from app.db.engine import DEFAULT_CONNECT_TIMEOUT_SECONDS, asyncpg_url, create_engine, pool_options


def test_plain_url_changes_only_the_scheme() -> None:
    url, args = asyncpg_url("postgresql://packforge:secret@db:5432/packforge")
    assert url == "postgresql+asyncpg://packforge:secret@db:5432/packforge"
    assert args == {"timeout": DEFAULT_CONNECT_TIMEOUT_SECONDS}


def test_postgres_scheme_is_accepted() -> None:
    url, _ = asyncpg_url("postgres://u@h/db")
    assert url == "postgresql+asyncpg://u@h/db"


def test_other_schemes_are_refused() -> None:
    with pytest.raises(ValueError, match="postgresql://"):
        asyncpg_url("mysql://u@h/db")


def test_prisma_schema_becomes_search_path() -> None:
    url, args = asyncpg_url("postgresql://u@h/db?schema=api_test")
    assert url == "postgresql+asyncpg://u@h/db"
    assert args["server_settings"] == {"search_path": "api_test"}


def test_pgbouncer_turns_off_prepared_statement_caches() -> None:
    url, args = asyncpg_url("postgresql://u@h:5432/db?pgbouncer=true&connection_limit=1")
    assert url == "postgresql+asyncpg://u@h:5432/db?prepared_statement_cache_size=0"
    assert args["statement_cache_size"] == 0
    # Every prepared statement gets its own name, so two statements handed to
    # the same pooled connection can never clash.
    name = args["prepared_statement_name_func"]
    assert name() != name()
    assert name().startswith("__asyncpg_")


def test_supabase_pooler_port_is_treated_as_pgbouncer() -> None:
    """Port 6543 is Supabase's transaction pooler, even without Prisma's pgbouncer=true."""
    url, args = asyncpg_url("postgresql://u@h:6543/db")
    assert url == "postgresql+asyncpg://u@h:6543/db?prepared_statement_cache_size=0"
    assert args["statement_cache_size"] == 0
    assert "prepared_statement_name_func" in args


def test_direct_connection_keeps_statement_caches() -> None:
    url, args = asyncpg_url("postgresql://u@h:5432/db?pgbouncer=false")
    assert url == "postgresql+asyncpg://u@h:5432/db"
    assert "statement_cache_size" not in args
    assert "prepared_statement_name_func" not in args


def test_sslmode_and_connect_timeout() -> None:
    _, args = asyncpg_url("postgresql://u@h/db?sslmode=require&connect_timeout=10")
    assert args == {"timeout": 10.0, "ssl": "require"}
    _, args = asyncpg_url("postgresql://u@h/db?connect_timeout=0")
    assert args["timeout"] is None


def test_unknown_options_are_passed_through() -> None:
    url, _ = asyncpg_url("postgresql://u@h/db?command_timeout=30")
    assert url == "postgresql+asyncpg://u@h/db?command_timeout=30"


# --- Prisma's pool options: connection_limit and pool_timeout ---


def test_no_pool_options_keeps_sqlalchemys_defaults() -> None:
    assert pool_options("postgresql://u@h/db") == {}
    assert pool_options("postgresql://u@h/db?schema=x&socket_timeout=5") == {}


def test_connection_limit_is_a_hard_cap_per_process() -> None:
    assert pool_options("postgresql://u@h/db?connection_limit=3") == {"pool_size": 3, "max_overflow": 0}


def test_pool_timeout_is_seconds_and_0_means_wait_forever() -> None:
    assert pool_options("postgresql://u@h/db?pool_timeout=7") == {"pool_timeout": 7}
    # SQLAlchemy reads 0 as "fail at once", Prisma as "no limit"; None is SQLAlchemy's "no limit".
    assert pool_options("postgresql://u@h/db?pool_timeout=0") == {"pool_timeout": None}


@pytest.mark.parametrize("value", ["0", "-1", "1.5", "abc", "", "\u00b2"])
def test_a_connection_limit_that_is_not_a_positive_whole_number_is_refused(value: str) -> None:
    # 0 matters most: SQLAlchemy would read a pool size of 0 as "no limit".
    with pytest.raises(ValueError, match="connection_limit must be a whole number of at least 1"):
        pool_options(f"postgresql://u@h/db?connection_limit={value}")


@pytest.mark.parametrize("value", ["-1", "2.5", "abc", "", "\u00b2"])
def test_a_pool_timeout_that_is_not_whole_seconds_is_refused(value: str) -> None:
    with pytest.raises(ValueError, match="pool_timeout must be a whole number of seconds"):
        pool_options(f"postgresql://u@h/db?pool_timeout={value}")


def test_pool_options_never_reach_asyncpg() -> None:
    url, args = asyncpg_url("postgresql://u@h/db?connection_limit=3&pool_timeout=7&socket_timeout=5")
    assert url == "postgresql+asyncpg://u@h/db"
    assert args == {"timeout": DEFAULT_CONNECT_TIMEOUT_SECONDS}


async def test_create_engine_sizes_the_pool_from_the_url() -> None:
    engine = create_engine("postgresql://u@h/db?connection_limit=3&pool_timeout=7")
    try:
        assert engine.pool.size() == 3
        assert engine.pool._max_overflow == 0  # type: ignore[attr-defined]
        assert engine.pool._timeout == 7  # type: ignore[attr-defined]
    finally:
        await engine.dispose()


async def test_explicit_options_win_and_a_chosen_pool_class_ignores_the_url() -> None:
    engine = create_engine("postgresql://u@h/db?connection_limit=3", pool_size=2)
    try:
        assert engine.pool.size() == 2
    finally:
        await engine.dispose()
    # The migrations use NullPool, which refuses a pool size: the URL's must not reach it.
    engine = create_engine("postgresql://u@h/db?connection_limit=3", poolclass=pool.NullPool)
    try:
        assert isinstance(engine.pool, pool.NullPool)
    finally:
        await engine.dispose()


async def test_a_connection_limit_of_1_makes_a_second_caller_wait_then_time_out(database_url: str) -> None:
    """Against a real database: the cap holds, and pool_timeout ends the wait with an error."""
    sep = "&" if "?" in database_url else "?"

    async def hold(engine, seconds: float) -> None:  # type: ignore[no-untyped-def]
        async with engine.connect() as connection:
            await connection.execute(text("select 1"))
            await asyncio.sleep(seconds)

    # No pool_timeout given: the second caller waits for the first one's connection.
    engine = create_engine(f"{database_url}{sep}connection_limit=1")
    try:
        started = time.monotonic()
        await asyncio.gather(hold(engine, 0.5), hold(engine, 0))
        assert time.monotonic() - started >= 0.5
    finally:
        await engine.dispose()

    # pool_timeout=1 and the first caller holds on for 3 s: the second gives up after about 1 s.
    engine = create_engine(f"{database_url}{sep}connection_limit=1&pool_timeout=1")
    try:
        first = asyncio.create_task(hold(engine, 3))
        await asyncio.sleep(0.2)  # let the first caller take the only connection
        started = time.monotonic()
        with pytest.raises(exc.TimeoutError):  # SQLAlchemy's own; the API answers it with a 500
            await hold(engine, 0)
        assert 0.8 <= time.monotonic() - started < 2.5
        await first
    finally:
        await engine.dispose()
