"""The Python token checker agrees with @clerk/backend's verifyToken, token by token.

tests/fixtures/clerk_tokens.json holds tokens and the verdicts the real Clerk
library gave them (written by tools/dump_clerk_fixtures.mjs, with the clock
pinned and a fake JWKS server). Each test replays them through
app/auth/clerk.py with the same clock and the same fake server.

The last test re-runs the script, when Node and @clerk/backend are available,
and checks that the library still decides the same way. The keys are new on
every run, so it compares verdicts, not bytes.
"""

import json
import os
import shutil
import subprocess
from pathlib import Path
from typing import Any

import httpx
import pytest

from app.auth.clerk import ClerkTokenError, ClerkTokenVerifier, clear_jwks_cache
from app.domain.shared.js import js_clone
from tests.dbtools import REPO_ROOT
from tests.helpers import load_fixture

FIXTURE = load_fixture("clerk_tokens.json")
SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "dump_clerk_fixtures.mjs"
API_URL = "https://api.clerk.test"


class Clock:
    def __init__(self, now_ms: float) -> None:
        self.now_ms = now_ms

    def __call__(self) -> float:
        return self.now_ms


def make_verifier(config: dict[str, Any], clock: Clock, transport: httpx.AsyncBaseTransport | None = None):
    return ClerkTokenVerifier(
        secret_key=config.get("secretKey"),
        jwt_key=config.get("jwtKey"),
        authorized_parties=config.get("authorizedParties", []),
        api_url=API_URL,
        transport=transport,
        clock_ms=clock,
        retry_delay_ms=0,
    )


async def outcome(verifier: ClerkTokenVerifier, token: str) -> dict[str, Any]:
    try:
        payload = await verifier.verify(token)
    except ClerkTokenError as error:
        return {"ok": False, "reason": error.reason}
    # The fixture holds JSON.stringify(payload), so compare what that would
    # print: Infinity becomes null, 2**53 + 1 becomes 2**53 (JavaScript's
    # numbers are 64-bit floats; Python keeps the exact integer).
    return {"ok": True, "payload": js_clone(payload)}


def expected(case: dict[str, Any]) -> dict[str, Any]:
    if case["ok"]:
        return {"ok": True, "payload": json.loads(case["payload"])}
    return {"ok": False, "reason": case["reason"]}


@pytest.fixture(autouse=True)
def _fresh_jwks_cache() -> None:
    clear_jwks_cache()


@pytest.mark.parametrize("case", FIXTURE["cases"], ids=lambda case: case["name"])
async def test_token_verdicts_match_clerk(case: dict[str, Any]) -> None:
    verifier = make_verifier(FIXTURE["configs"][case["config"]], Clock(FIXTURE["nowMs"]))
    assert await outcome(verifier, case["token"]) == expected(case)


class FakeClerk:
    """Clerk's JWKS endpoint: answers with `response` and remembers each request."""

    def __init__(self) -> None:
        self.response: dict[str, Any] = {"status": 200, "body": {"keys": []}}
        self.requests: list[httpx.Request] = []

    def serve(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(self.response["status"], json=self.response["body"])


async def test_scenarios_fetch_keys_like_clerk() -> None:
    """Key fetching and caching: same verdicts, same number of requests, same request headers."""
    clock = Clock(FIXTURE["nowMs"])
    for scenario in FIXTURE["scenarios"]:
        clear_jwks_cache()
        server = FakeClerk()
        verifier = make_verifier(scenario["config"], clock, httpx.MockTransport(server.serve))
        requests = server.requests
        for step in scenario["steps"]:
            clock.now_ms += step["advanceMs"]
            server.response = step["response"]
            before = len(requests)
            label = f"{scenario['name']}: {step['name']}"
            assert await outcome(verifier, step["token"]) == expected(step), label
            fetched = requests[before:]
            assert len(fetched) == len(step["fetches"]), label
            for request, recorded in zip(fetched, step["fetches"], strict=True):
                assert str(request.url) == recorded["url"].replace("https://api.clerk.com", API_URL)
                for name in ("Authorization", "Clerk-API-Version", "Content-Type"):
                    assert request.headers[name] == recorded["headers"][name], (label, name)


def clerk_node_modules() -> str | None:
    """Where @clerk/backend can be loaded from: CLERK_NODE_MODULES, or the repo's own install."""
    if os.environ.get("CLERK_NODE_MODULES"):
        return os.environ["CLERK_NODE_MODULES"]
    if (REPO_ROOT / "apps" / "api" / "node_modules" / "@clerk" / "backend").exists():
        return ""
    return None


@pytest.mark.skipif(shutil.which("node") is None, reason="needs Node")
@pytest.mark.skipif(clerk_node_modules() is None, reason="needs @clerk/backend (or CLERK_NODE_MODULES)")
def test_fixture_is_up_to_date(tmp_path: Path) -> None:
    env = {**os.environ, "CLERK_NODE_MODULES": clerk_node_modules() or ""}
    command = ["node", str(SCRIPT), str(tmp_path)]
    subprocess.run(command, check=True, capture_output=True, timeout=120, env=env)
    fresh = json.loads((tmp_path / "clerk_tokens.json").read_text(encoding="utf-8"))
    assert fresh["clerkBackendVersion"] == FIXTURE["clerkBackendVersion"]

    def verdicts(data: dict[str, Any]) -> list[Any]:
        cases = [(c["name"], c["ok"], c.get("reason")) for c in data["cases"]]
        steps = [
            (s["name"], t["name"], t["ok"], t.get("reason"), len(t["fetches"]))
            for s in data["scenarios"]
            for t in s["steps"]
        ]
        return cases + steps

    assert verdicts(fresh) == verdicts(FIXTURE), "run `node backend/tools/dump_clerk_fixtures.mjs`"
