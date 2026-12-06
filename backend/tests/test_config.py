"""Settings use the TS API's environment variable names."""

import re
from pathlib import Path

import pytest

from app.config import Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parents[2]

# Variables in .env.example that only the web app or its build reads.
WEB_ONLY = {"SENTRY_AUTH_TOKEN", "SENTRY_ORG", "SENTRY_PROJECT"}
# Variables the TS API reads that .env.example does not list (CONTRACT.md section 9).
NOT_IN_ENV_EXAMPLE = {"NODE_ENV", "PREPRESS_TIMEOUT_MS"}
# Variables only the Python API reads.
PYTHON_ONLY = {"JSON_BODY_LIMIT_BYTES", "ENGINE_BRIDGE_URL", "DIELINE_ENGINE", "WEB_CONCURRENCY"}


def test_every_api_variable_in_env_example_is_a_setting() -> None:
    text = (REPO_ROOT / ".env.example").read_text()
    names = set(re.findall(r"^([A-Z][A-Z0-9_]*)=", text, flags=re.MULTILINE))
    api_names = {n for n in names if not n.startswith("NEXT_PUBLIC_")} - WEB_ONLY
    setting_names = {name.upper() for name in Settings.model_fields}
    assert api_names - setting_names == set()
    assert setting_names - api_names == NOT_IN_ENV_EXAMPLE | PYTHON_ONLY


def test_reads_the_ts_variable_names(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/db")
    monkeypatch.setenv("QUEUE_WAIT_MS", "500")
    monkeypatch.setenv("AUTH_MODE", "dev-headers")
    monkeypatch.setenv("SENTRY_TRACES_SAMPLE_RATE", "0.25")
    settings = get_settings()
    assert settings.database_url == "postgresql://u@h/db"
    assert settings.queue_wait_ms == 500
    assert settings.auth_mode == "dev-headers"
    assert settings.sentry_traces_sample_rate == 0.25


def test_defaults_match_the_ts_api(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/db")
    s = get_settings()
    assert (s.port, s.queue_concurrency, s.queue_wait_ms, s.queue_prefix) == (4000, 2, 30_000, "bull")
    assert (s.prepress_profile, s.prepress_timeout_ms) == ("generic-fogra39", 120_000)
    assert (s.s3_region, s.s3_url_ttl_seconds, s.registry_lookup, s.ai_provider) == (
        "us-east-1",
        900,
        "none",
        "mock",
    )
    assert s.billing_return_url == "http://localhost:3000/billing"
    assert s.json_body_limit_bytes == 102_400  # Express's "100kb"


def test_empty_variables_count_as_unset(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("DATABASE_URL", "postgresql://u@h/db")
    for name in ("PORT", "AUTH_MODE", "AI_PROVIDER", "STRIPE_SECRET_KEY"):
        monkeypatch.setenv(name, "")
    s = get_settings()
    assert (s.port, s.auth_mode, s.ai_provider, s.stripe_secret_key) == (4000, None, "mock", None)


def test_database_url_is_required() -> None:
    with pytest.raises(ValueError, match="database_url"):
        Settings()  # type: ignore[call-arg]


def test_is_production() -> None:
    assert Settings(database_url="postgresql://x", node_env="production").is_production
    assert not Settings(database_url="postgresql://x", node_env="development").is_production
    assert not Settings(database_url="postgresql://x").is_production


@pytest.mark.parametrize(
    ("values", "problem"),
    [
        ({}, None),
        ({"ai_provider": "remote", "openai_api_key": "k"}, None),
        ({"ai_provider": "remote", "replicate_api_token": "t"}, None),
        ({"ai_provider": "remote"}, "AI_PROVIDER=remote needs REPLICATE_API_TOKEN or OPENAI_API_KEY"),
        ({"ai_provider": "openai"}, "AI_PROVIDER must be mock or remote, got openai"),
    ],
)
def test_ai_provider_check(values: dict, problem: str | None) -> None:
    assert Settings(database_url="postgresql://x", **values).ai_provider_problem() == problem
