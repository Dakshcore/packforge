"""app/launch.py: the API or worker started together with the engine bridge.

Most tests run the launcher as a real process (it handles signals and child
processes, which only show up that way) with two small stand-in scripts in
place of the bridge and of the API/worker. The stand-ins write what happens to
them into a log, so a test can check the order: on SIGTERM the API must stop
before the bridge does, because requests it is finishing may still call the
engine.

The last tests start the real thing: the bridge (Node 22.18+), the API with
two uvicorn processes, and the worker (needs Redis).
"""

import json
import os
import signal
import socket
import subprocess
import sys
import textwrap
import time
from collections.abc import Callable, Iterator
from pathlib import Path
from typing import Any

import httpx
import pytest
from pydantic import ValidationError

from app import __main__ as app_main
from app import launch
from app.config import Settings
from tests.dbtools import REPO_ROOT
from tests.test_shared_fixtures import node_runs_typescript

BACKEND = REPO_ROOT / "backend"
DATABASE_URL = "postgresql://nobody@127.0.0.1:1/never_connected"  # the launcher itself never connects

FAKE_BRIDGE = """
import json, os, signal, sys, time
log = open(sys.argv[1], "a", buffering=1)
mode = sys.argv[2]
def stop(*_):
    log.write("bridge got SIGTERM\\n")
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
log.write(f"bridge pid={os.getpid()}\\n")
with open(sys.argv[1] + ".bridge-env", "w") as f:
    json.dump(dict(os.environ), f)
if mode == "exit-early":
    sys.exit(5)
if mode != "silent":
    print("some start-up noise", flush=True)
    print("engine-bridge listening on http://127.0.0.1:" + os.environ["ENGINE_BRIDGE_PORT"], flush=True)
if mode == "die-after-ready":
    time.sleep(0.5)
    log.write("bridge dying\\n")
    sys.exit(7)
while True:
    time.sleep(1)
"""

FAKE_MAIN = """
import os, signal, sys, time
log = open(sys.argv[1], "a", buffering=1)
mode = sys.argv[2]
def stop(*_):
    log.write("main got SIGTERM\\n")
    time.sleep(0.3)  # finishing its requests; the bridge must still be up
    log.write("main stopped\\n")
    sys.exit(0)
signal.signal(signal.SIGTERM, stop)
log.write(f"main pid={os.getpid()} argv={sys.argv[3:]}\\n")
if mode == "exit-3":
    sys.exit(3)
if mode == "kill-self":
    os.kill(os.getpid(), signal.SIGKILL)
while True:
    time.sleep(1)
"""


def wait_for(check: Callable[[], bool], timeout: float = 20.0, what: str = "condition") -> None:
    deadline = time.monotonic() + timeout
    while not check():
        if time.monotonic() > deadline:
            raise AssertionError(f"timed out waiting for {what}")
        time.sleep(0.05)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def port_open(port: int) -> bool:
    with socket.socket() as s:
        return s.connect_ex(("127.0.0.1", port)) == 0


class Launched:
    """A launcher process, its combined output, and the stand-ins' log."""

    def __init__(self, process: subprocess.Popen[bytes], output: Path, log: Path) -> None:
        self.process = process
        self.output = output
        self.log = log

    def text(self) -> str:
        return self.output.read_text() if self.output.exists() else ""

    def events(self) -> list[str]:
        return self.log.read_text().splitlines() if self.log.exists() else []

    def has(self, prefix: str) -> bool:
        return any(line.startswith(prefix) for line in self.events())

    def bridge_env(self) -> dict[str, str]:
        return json.loads(Path(str(self.log) + ".bridge-env").read_text())

    def wait(self, timeout: float = 20.0) -> int:
        return self.process.wait(timeout)

    def stop(self) -> int:
        self.process.send_signal(signal.SIGTERM)
        return self.wait()

    def kill_leftovers(self) -> None:
        """After a failed test: make sure nothing keeps running."""
        if self.process.poll() is None:
            self.process.kill()
            self.process.wait()
        for line in self.events():
            if " pid=" in line:
                pid = int(line.split("pid=")[1].split()[0])
                try:
                    os.kill(pid, signal.SIGKILL)
                except ProcessLookupError:
                    pass


@pytest.fixture
def launcher(tmp_path: Path) -> Iterator[Callable[..., Launched]]:
    """Start `python -m app.launch <role>` with stand-ins for the bridge and the API/worker."""
    (tmp_path / "bridge.py").write_text(FAKE_BRIDGE)
    (tmp_path / "main.py").write_text(FAKE_MAIN)
    started: list[Launched] = []

    def start(
        role: str = "api", *, bridge: str = "ok", main: str = "ok", start_s: float = 20, **env: str
    ) -> Launched:
        log = tmp_path / f"events-{len(started)}.log"
        output = tmp_path / f"output-{len(started)}.log"
        # The same as `python -m app.launch <role>`, with the two commands swapped.
        code = textwrap.dedent(f"""
            import sys
            from app import launch
            launch.BRIDGE_COMMAND = [
                sys.executable, {str(tmp_path / "bridge.py")!r}, {str(log)!r}, {bridge!r}
            ]
            launch.ROLES = {{
                "api": [{str(tmp_path / "main.py")!r}, {str(log)!r}, {main!r}, "api"],
                "worker": [{str(tmp_path / "main.py")!r}, {str(log)!r}, {main!r}, "worker"],
            }}
            launch.BRIDGE_START_S = {start_s}
            launch.main()
        """)
        environment = {"PATH": os.environ["PATH"], "DATABASE_URL": DATABASE_URL, **env}
        with output.open("wb") as out:
            process = subprocess.Popen(
                [sys.executable, "-c", code, role],
                cwd=BACKEND,
                env=environment,
                stdout=out,
                stderr=subprocess.STDOUT,
            )
        launched = Launched(process, output, log)
        started.append(launched)
        return launched

    yield start
    for launched in started:
        launched.kill_leftovers()


# --- python -m app: uvicorn's options ---


def test_python_m_app_runs_web_concurrency_processes_with_the_socket_limits(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    calls: list[tuple[Any, dict[str, Any]]] = []
    monkeypatch.setattr(app_main.uvicorn, "run", lambda *args, **kwargs: calls.append((args, kwargs)))
    monkeypatch.setenv("DATABASE_URL", DATABASE_URL)
    monkeypatch.setenv("PORT", "4567")
    monkeypatch.setenv("WEB_CONCURRENCY", "3")
    app_main.main()
    [(args, kwargs)] = calls
    # An import string and factory=True: required for more than one process.
    assert args == ("app.main:create_app",)
    assert kwargs == {
        "factory": True,
        "host": "0.0.0.0",
        "port": 4567,
        "workers": 3,
        "ws_max_size": 16 * 1024,
        "ws_ping_interval": 30,
        "ws_ping_timeout": 30,
    }


def test_one_api_process_unless_web_concurrency_says_otherwise() -> None:
    assert Settings(database_url=DATABASE_URL).web_concurrency == 1  # type: ignore[call-arg]


@pytest.mark.parametrize("value", ["0", "-1", "two"])
def test_web_concurrency_must_be_a_positive_whole_number(monkeypatch: pytest.MonkeyPatch, value: str) -> None:
    monkeypatch.setenv("WEB_CONCURRENCY", value)
    with pytest.raises(ValidationError):
        Settings(database_url=DATABASE_URL)  # type: ignore[call-arg]


# --- the pieces ---


def settings_with(**values: str) -> Settings:
    return Settings(database_url=DATABASE_URL, **values)  # type: ignore[arg-type]


@pytest.mark.parametrize(
    ("url", "port"),
    [
        ("http://127.0.0.1:4100", 4100),
        ("http://localhost:4200", 4200),
        ("http://[::1]:4300", 4300),
        ("http://127.0.0.1", 80),
    ],
)
def test_the_bridge_is_started_on_the_port_the_api_calls(url: str, port: int) -> None:
    assert launch.bridge_port(settings_with(engine_bridge_url=url)) == port


@pytest.mark.parametrize(
    "url", ["http://engine.internal:4100", "http://0.0.0.0:4100", "http://10.0.0.5:4100"]
)
def test_a_bridge_url_off_this_machine_is_refused(url: str) -> None:
    """The launcher starts the bridge here; a remote URL would mean the API never calls it."""
    with pytest.raises(SystemExit, match="must point at this machine"):
        launch.bridge_port(settings_with(engine_bridge_url=url))


def test_the_bridge_gets_no_secrets(monkeypatch: pytest.MonkeyPatch) -> None:
    for name, value in {
        "PATH": "/usr/bin",
        "NODE_ENV": "production",
        "DATABASE_URL": "postgresql://user:password@db/packforge",
        "STRIPE_SECRET_KEY": "sk_test_x",
        "OPENAI_API_KEY": "test",
        "ENGINE_BRIDGE_MAX_BODY_BYTES": "1000",
    }.items():
        monkeypatch.setenv(name, value)
    monkeypatch.delenv("TZ", raising=False)
    env = launch.bridge_env(4321)
    assert env["ENGINE_BRIDGE_PORT"] == "4321"
    assert env["PATH"] == "/usr/bin"
    assert env["NODE_ENV"] == "production"
    assert env["ENGINE_BRIDGE_MAX_BODY_BYTES"] == "1000"
    assert set(env) <= {*launch.BRIDGE_PASSTHROUGH, "ENGINE_BRIDGE_PORT"}
    assert "TZ" not in env  # copied only when set


@pytest.mark.parametrize(("returncode", "code"), [(0, 0), (3, 3), (-9, 137), (-15, 143)])
def test_exit_codes_follow_the_shell_convention(returncode: int, code: int) -> None:
    assert launch.exit_code(returncode) == code


# --- the launcher as a process, with stand-ins ---


def test_starts_the_bridge_first_and_stops_it_last(launcher: Callable[..., Launched]) -> None:
    run = launcher("api", ENGINE_BRIDGE_URL="http://127.0.0.1:4555", STRIPE_SECRET_KEY="sk_test_x")
    wait_for(lambda: run.has("main pid="), what="the API to start")
    assert run.stop() == 0
    events = [line for line in run.events() if "pid=" not in line]
    assert events == ["main got SIGTERM", "main stopped", "bridge got SIGTERM"]
    # The API/worker command for the role, and the bridge on the API's port.
    assert any(line.endswith("argv=['api']") for line in run.events())
    env = run.bridge_env()
    assert env["ENGINE_BRIDGE_PORT"] == "4555"
    assert "STRIPE_SECRET_KEY" not in env and "DATABASE_URL" not in env
    # The bridge's output reaches the logs, marked as the bridge's.
    assert "[engine-bridge] some start-up noise" in run.text()
    assert "[engine-bridge] engine-bridge listening on http://127.0.0.1:4555" in run.text()


def test_ctrl_c_stops_it_the_same_way(launcher: Callable[..., Launched]) -> None:
    run = launcher("worker", REDIS_URL="redis://127.0.0.1:1")
    wait_for(lambda: run.has("main pid="), what="the worker to start")
    run.process.send_signal(signal.SIGINT)
    assert run.wait() == 0
    assert [line for line in run.events() if "pid=" not in line] == [
        "main got SIGTERM",
        "main stopped",
        "bridge got SIGTERM",
    ]
    assert any(line.endswith("argv=['worker']") for line in run.events())


def test_no_api_when_the_bridge_stops_during_start_up(launcher: Callable[..., Launched]) -> None:
    run = launcher(bridge="exit-early")
    assert run.wait() == 1
    assert not run.has("main pid=")
    assert "the engine bridge stopped; not starting the api" in run.text()


def test_does_not_start_the_api_when_the_bridge_never_gets_ready(launcher: Callable[..., Launched]) -> None:
    run = launcher(bridge="silent", start_s=0.5)
    assert run.wait() == 1
    assert not run.has("main pid=")
    assert "the engine bridge did not start within 0.5 s; not starting the api" in run.text()
    assert run.events()[-1] == "bridge got SIGTERM"


def test_sigterm_while_the_bridge_starts_stops_cleanly(launcher: Callable[..., Launched]) -> None:
    run = launcher(bridge="silent")
    wait_for(lambda: run.has("bridge pid="), what="the bridge to start")
    assert run.stop() == 0
    assert not run.has("main pid=")
    assert run.events()[-1] == "bridge got SIGTERM"


def test_when_the_api_stops_the_bridge_stops_and_the_exit_code_is_the_apis(
    launcher: Callable[..., Launched],
) -> None:
    run = launcher(main="exit-3")
    assert run.wait() == 3
    assert run.events()[-1] == "bridge got SIGTERM"
    assert "the api stopped (exit code 3); stopping the engine bridge" in run.text()


def test_an_api_killed_by_a_signal_gives_128_plus_the_signal(launcher: Callable[..., Launched]) -> None:
    run = launcher(main="kill-self")
    assert run.wait() == 128 + signal.SIGKILL
    assert run.events()[-1] == "bridge got SIGTERM"


def test_when_the_bridge_dies_the_api_is_stopped_too(launcher: Callable[..., Launched]) -> None:
    """Better a restart of the whole container than an API whose engine calls all fail."""
    run = launcher(bridge="die-after-ready")
    assert run.wait() == 1
    events = [line for line in run.events() if "pid=" not in line]
    assert events == ["bridge dying", "main got SIGTERM", "main stopped"]
    assert "the engine bridge stopped (exit code 7); stopping the api" in run.text()


def test_the_worker_refuses_bad_settings_before_the_bridge_starts(launcher: Callable[..., Launched]) -> None:
    no_queue = launcher("worker")
    assert no_queue.wait() == 1
    assert "the worker needs REDIS_URL" in no_queue.text()
    turned_off = launcher("worker", REDIS_URL="redis://127.0.0.1:1", QUEUE_WORKER="off")
    assert turned_off.wait() == 1
    assert "QUEUE_WORKER=off disables the worker" in turned_off.text()
    assert no_queue.events() == [] and turned_off.events() == []  # nothing was started


def test_a_remote_bridge_url_is_refused_before_anything_starts(launcher: Callable[..., Launched]) -> None:
    run = launcher(ENGINE_BRIDGE_URL="http://engine.internal:4100")
    assert run.wait() == 1
    assert "ENGINE_BRIDGE_URL must point at this machine" in run.text()
    assert run.events() == []


@pytest.mark.parametrize("args", [[], ["web"], ["api", "worker"]])
def test_usage(args: list[str]) -> None:
    result = subprocess.run(
        [sys.executable, "-m", "app.launch", *args],
        cwd=BACKEND,
        env={"PATH": os.environ["PATH"], "DATABASE_URL": DATABASE_URL},
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert result.returncode == 1
    assert "usage: python -m app.launch api|worker" in result.stderr


# --- the real bridge, API and worker ---


def real_launch(role: str, output: Path, **env: str) -> subprocess.Popen[bytes]:
    if not node_runs_typescript():
        pytest.skip("needs Node 22.18+ to run the engine bridge")
    with output.open("wb") as out:
        return subprocess.Popen(
            [sys.executable, "-m", "app.launch", role],
            cwd=BACKEND,
            env={"PATH": os.environ["PATH"], "NODE_ENV": "production", **env},
            stdout=out,
            stderr=subprocess.STDOUT,
        )


def finish(process: subprocess.Popen[bytes]) -> int:
    process.send_signal(signal.SIGTERM)
    try:
        return process.wait(30)
    finally:
        if process.poll() is None:
            process.kill()
            process.wait()


def test_the_real_api_with_two_processes_and_the_bridge(database_url: str, tmp_path: Path) -> None:
    """What the Docker image runs: production mode, WEB_CONCURRENCY=2, the bridge beside it."""
    api_port, bridge_port = free_port(), free_port()
    output = tmp_path / "api.log"
    process = real_launch(
        "api",
        output,
        DATABASE_URL=database_url,
        PORT=str(api_port),
        ENGINE_BRIDGE_URL=f"http://127.0.0.1:{bridge_port}",
        WEB_CONCURRENCY="2",
    )
    try:
        wait_for(lambda: port_open(api_port) or process.poll() is not None, timeout=60, what="the API")
        assert process.poll() is None, output.read_text()
        base = f"http://127.0.0.1:{api_port}"
        assert httpx.get(base + "/health").json() == {"status": "ok", "db": "ok"}
        # Answered by the TypeScript engine through the bridge.
        templates = httpx.get(base + "/templates").json()
        assert {t["code"] for t in templates} >= {"STE", "RTE"}
        # Production mode: dev-header logins are refused.
        dev_headers = {"x-user-id": "u", "x-org-id": "o", "x-role": "Owner"}
        refused = httpx.get(base + "/projects", headers=dev_headers)
        assert refused.status_code == 401
    finally:
        code = finish(process)
    text = output.read_text()
    assert code == 0, text
    assert text.count("Application startup complete.") == 2  # two API processes
    assert text.count("Application shutdown complete.") == 2  # both shut down cleanly
    assert not port_open(api_port) and not port_open(bridge_port)


def test_the_real_worker_with_the_bridge(database_url: str, redis_url: str, tmp_path: Path) -> None:
    bridge_port = free_port()
    output = tmp_path / "worker.log"
    process = real_launch(
        "worker",
        output,
        DATABASE_URL=database_url,
        REDIS_URL=redis_url,
        QUEUE_PREFIX="launch-test-" + os.urandom(4).hex(),
        ENGINE_BRIDGE_URL=f"http://127.0.0.1:{bridge_port}",
    )
    try:
        wait_for(
            lambda: "PackForge worker consuming" in output.read_text() or process.poll() is not None,
            timeout=60,
            what="the worker",
        )
        assert process.poll() is None, output.read_text()
        assert port_open(bridge_port)
    finally:
        code = finish(process)
    assert code == 0, output.read_text()
    assert not port_open(bridge_port)
