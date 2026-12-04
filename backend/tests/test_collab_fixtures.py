"""The committed collab fixtures still match what packages/collab produces.

Re-runs tools/dump_collab_fixtures.mjs into a temporary folder and compares.
Needs Node 22.18+ (it runs the .ts files directly); skipped otherwise, so the
other collab tests still run from the committed files.
"""

import subprocess
from pathlib import Path

import pytest

from tests.dbtools import REPO_ROOT
from tests.helpers import FIXTURES
from tests.test_shared_fixtures import node_runs_typescript

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "dump_collab_fixtures.mjs"


@pytest.mark.skipif(not (REPO_ROOT / "packages" / "collab").exists(), reason="needs the full repository")
@pytest.mark.skipif(not node_runs_typescript(), reason="needs Node 22.18+ to run packages/collab")
def test_fixtures_are_up_to_date(tmp_path: Path) -> None:
    subprocess.run(["node", str(SCRIPT), str(tmp_path)], check=True, capture_output=True, timeout=120)
    fresh = sorted(path.name for path in tmp_path.glob("collab_*.json"))
    assert fresh == sorted(path.name for path in FIXTURES.glob("collab_*.json"))
    for name in fresh:
        assert (tmp_path / name).read_bytes() == (FIXTURES / name).read_bytes(), (
            f"{name} is out of date: run `node backend/tools/dump_collab_fixtures.mjs`"
        )
