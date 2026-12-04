"""The committed engine fixtures still match what the TypeScript engine produces.

Re-runs tools/dump_engine_fixtures.mjs into a temporary folder and compares.
Needs Node 22.18+ (it runs the .ts files directly); skipped otherwise.
"""

import subprocess
from pathlib import Path

import pytest

from tests.dbtools import REPO_ROOT
from tests.helpers import FIXTURES
from tests.test_shared_fixtures import node_runs_typescript

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "dump_engine_fixtures.mjs"


@pytest.mark.skipif(not (REPO_ROOT / "packages" / "dielines").exists(), reason="needs the full repository")
@pytest.mark.skipif(not node_runs_typescript(), reason="needs Node 22.18+ to run the engine packages")
def test_fixtures_are_up_to_date(tmp_path: Path) -> None:
    subprocess.run(["node", str(SCRIPT), str(tmp_path)], check=True, capture_output=True, timeout=60)
    fresh = sorted(path.name for path in tmp_path.glob("engine_*.json"))
    assert fresh == sorted(path.name for path in FIXTURES.glob("engine_*.json"))
    for name in fresh:
        assert (tmp_path / name).read_bytes() == (FIXTURES / name).read_bytes(), (
            f"{name} is out of date: run `node backend/tools/dump_engine_fixtures.mjs`"
        )
