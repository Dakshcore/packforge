"""The committed payments fixture still matches what apps/api/src/payments.ts produces.

Re-runs tools/dump_payments_fixtures.mjs into a temporary folder and compares.
Needs Node 22.18+ (it runs the .ts file directly); skipped otherwise, so
tests/test_payments.py still runs from the committed file.
"""

import subprocess
from pathlib import Path

import pytest

from tests.dbtools import REPO_ROOT
from tests.helpers import FIXTURES
from tests.test_shared_fixtures import node_runs_typescript

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "dump_payments_fixtures.mjs"


@pytest.mark.skipif(not (REPO_ROOT / "apps" / "api" / "src").exists(), reason="needs the full repository")
@pytest.mark.skipif(not node_runs_typescript(), reason="needs Node 22.18+ to run apps/api/src/payments.ts")
def test_fixture_is_up_to_date(tmp_path: Path) -> None:
    subprocess.run(["node", str(SCRIPT), str(tmp_path)], check=True, capture_output=True, timeout=120)
    assert (tmp_path / "payments.json").read_bytes() == (FIXTURES / "payments.json").read_bytes(), (
        "payments.json is out of date: run `node backend/tools/dump_payments_fixtures.mjs`"
    )
