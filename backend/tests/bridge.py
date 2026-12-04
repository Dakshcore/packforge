"""Starting services/engine-bridge (the TypeScript engine) for tests.

`start_bridge()` runs it with Node on a free port, exactly as its README says,
and waits for its "listening" line. Needs Node 22.18+ (see
`node_runs_typescript` in tests/test_shared_fixtures.py).
"""

import os
import queue
import re
import subprocess
import threading
import time
from dataclasses import dataclass, field
from urllib.parse import urlsplit

from tests.dbtools import REPO_ROOT

SERVER = REPO_ROOT / "services" / "engine-bridge" / "server.mts"
START_COMMAND = ["node", "--experimental-strip-types", str(SERVER)]


@dataclass
class Bridge:
    process: subprocess.Popen[str]
    url: str
    output: list[str] = field(default_factory=list)

    @property
    def port(self) -> int:
        port = urlsplit(self.url).port
        assert port is not None
        return port

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def bridge_env(**extra: str) -> dict[str, str]:
    """This environment minus anything that configures the bridge or AI, plus `extra`."""
    prefixes = ("ENGINE_BRIDGE_", "AI_", "REPLICATE_", "OPENAI_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(prefixes)}
    env["ENGINE_BRIDGE_PORT"] = "0"  # any free port; the bridge prints which
    env.update(extra)
    return env


def start_bridge(**extra_env: str) -> Bridge:
    process = subprocess.Popen(
        START_COMMAND,
        cwd=REPO_ROOT,
        env=bridge_env(**extra_env),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        # Keeps reading for the bridge's whole life, so its output pipe never fills up.
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line.rstrip("\n"))
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    output: list[str] = []
    deadline = time.monotonic() + 30
    while True:
        try:
            line = lines.get(timeout=max(0.1, deadline - time.monotonic()))
        except queue.Empty:
            process.kill()
            raise RuntimeError("engine bridge did not start within 30 s:\n" + "\n".join(output)) from None
        if line is None:
            raise RuntimeError("engine bridge exited:\n" + "\n".join(output))
        output.append(line)
        match = re.search(r"engine-bridge listening on (http://\S+)", line)
        if match:
            return Bridge(process, match[1], output)
