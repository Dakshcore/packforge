"""Prisma-style DATABASE_URLs are translated for SQLAlchemy + asyncpg."""

import pytest

from app.db.engine import DEFAULT_CONNECT_TIMEOUT_SECONDS, asyncpg_url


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
