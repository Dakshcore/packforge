"""The committed fixtures still match what packages/shared produces.

Re-runs tools/dump_shared_fixtures.mjs into a temporary folder and compares.
Needs Node 22.18+ (it runs the .ts files directly); skipped otherwise, so the
other shared tests still run from the committed files.
"""

import re
import shutil
import subprocess
from pathlib import Path

import pytest

from tests.dbtools import REPO_ROOT
from tests.helpers import FIXTURES

SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "dump_shared_fixtures.mjs"


def node_runs_typescript() -> bool:
    node = shutil.which("node")
    if node is None:
        return False
    version = subprocess.run([node, "--version"], capture_output=True, text=True, check=False).stdout
    match = re.match(r"v(\d+)\.(\d+)", version)
    return match is not None and (int(match[1]), int(match[2])) >= (22, 18)


@pytest.mark.skipif(not (REPO_ROOT / "packages" / "shared").exists(), reason="needs the full repository")
@pytest.mark.skipif(not node_runs_typescript(), reason="needs Node 22.18+ to run packages/shared")
def test_fixtures_are_up_to_date(tmp_path: Path) -> None:
    subprocess.run(["node", str(SCRIPT), str(tmp_path)], check=True, capture_output=True, timeout=60)
    fresh = sorted(path.name for path in tmp_path.glob("shared_*.json"))
    assert fresh == sorted(path.name for path in FIXTURES.glob("shared_*.json"))
    for name in fresh:
        assert (tmp_path / name).read_bytes() == (FIXTURES / name).read_bytes(), (
            f"{name} is out of date: run `node backend/tools/dump_shared_fixtures.mjs`"
        )
