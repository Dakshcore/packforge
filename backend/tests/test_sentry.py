"""Sentry set-up (app/sentry.py, initSentry in apps/api/src/sentry.ts).

sentry_sdk.init is replaced by a recorder: a real init would stay switched on
for the rest of the test run. Which errors get reported (5xx only) is tested
in test_errors.py and, for the job socket, in test_job_socket.py.
"""

from typing import Any

import pytest
import sentry_sdk

from app import sentry
from tests.helpers import make_settings


class Recorder:
    def __init__(self, monkeypatch: pytest.MonkeyPatch, *, already: bool = False) -> None:
        self.calls: list[dict[str, Any]] = []
        self.tags: dict[str, str] = {}
        monkeypatch.setattr(sentry_sdk, "is_initialized", lambda: already)
        monkeypatch.setattr(sentry_sdk, "init", lambda **kwargs: self.calls.append(kwargs))
        recorder = self

        class Scope:
            def set_tag(self, key: str, value: str) -> None:
                recorder.tags[key] = value

        monkeypatch.setattr(sentry_sdk, "get_global_scope", Scope)


def test_off_without_a_dsn(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder(monkeypatch)
    assert sentry.init_sentry(make_settings(), "api") is False
    assert sentry.init_sentry(make_settings(sentry_dsn="   "), "api") is False
    assert recorder.calls == []


def test_starts_once_with_the_ts_settings(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder(monkeypatch)
    settings = make_settings(
        sentry_dsn=" https://key@sentry.example/1 ",
        sentry_environment="staging",
        sentry_release="abc123",
        sentry_traces_sample_rate=0.25,
        node_env="production",
    )
    assert sentry.init_sentry(settings, "worker") is True
    [call] = recorder.calls
    assert call["dsn"] == "https://key@sentry.example/1"
    assert (call["environment"], call["release"], call["traces_sample_rate"]) == ("staging", "abc123", 0.25)
    # Only our handlers report 5xx; the SDK's own FastAPI integration would report them twice.
    assert call["auto_enabling_integrations"] is False
    assert recorder.tags == {"service": "worker"}
    # Crashed jobs are reported once, by the job; arq's own error log is not sent again.
    from sentry_sdk.integrations.logging import _IGNORED_LOGGERS_EVENTS

    assert "arq.worker" in _IGNORED_LOGGERS_EVENTS


@pytest.mark.parametrize(
    ("environment", "node_env", "expected"),
    [(None, "production", "production"), ("", "test", "test"), (None, None, "development")],
)
def test_environment_falls_back_to_node_env_then_development(
    monkeypatch: pytest.MonkeyPatch, environment: str | None, node_env: str | None, expected: str
) -> None:
    recorder = Recorder(monkeypatch)
    settings = make_settings(
        sentry_dsn="https://key@sentry.example/1", sentry_environment=environment, node_env=node_env
    )
    sentry.init_sentry(settings, "api")
    assert recorder.calls[0]["environment"] == expected
    assert recorder.calls[0]["release"] is None  # SENTRY_RELEASE unset


def test_not_started_twice(monkeypatch: pytest.MonkeyPatch) -> None:
    recorder = Recorder(monkeypatch, already=True)
    assert sentry.init_sentry(make_settings(sentry_dsn="https://key@sentry.example/1"), "api") is False
    assert recorder.calls == []
