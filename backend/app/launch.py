"""Start the API or the job worker together with the engine bridge it needs.

    python -m app.launch api       # the API; what the Docker image runs
    python -m app.launch worker    # the separate job worker

Why a launcher: the API and the worker call the TypeScript engine through
services/engine-bridge, a small Node server that listens on 127.0.0.1 only and
has no authentication (see its README). So every container that runs the API
or a worker runs its own bridge, and the two have to start and stop together:

1. Start the bridge on the port in ENGINE_BRIDGE_URL and wait for its
   "listening" line (at most 30 s), so the API never takes a request the
   engine cannot answer yet.
2. Start the API (`python -m app`) or the worker (`python -m app.worker`).
3. If either stops on its own, stop the other and exit, so the platform
   restarts the whole container instead of running half of it.
4. On SIGTERM (a deploy or a scale-down) or Ctrl-C, stop the API or worker
   first: it finishes the requests or jobs it has, and those may still need
   the engine. Then stop the bridge.

The exit code is the API's or worker's, or 1 when the bridge failed.

The bridge gets none of the API's secrets: its environment holds only PATH,
NODE_ENV and its own two variables. It never needed more (the API sends the AI
settings with each AI call).
"""

import asyncio
import os
import signal
import sys
from asyncio.subprocess import Process
from pathlib import Path
from urllib.parse import urlsplit

from app.config import Settings, get_settings

REPO_ROOT = Path(__file__).resolve().parents[2]
BRIDGE_SERVER = REPO_ROOT / "services" / "engine-bridge" / "server.mts"
BRIDGE_COMMAND = ["node", "--experimental-strip-types", str(BRIDGE_SERVER)]
# What each role runs, with this same Python.
ROLES = {"api": ["-m", "app"], "worker": ["-m", "app.worker"]}

BRIDGE_START_S = 30  # the bridge prints its "listening" line within this
BRIDGE_STOP_S = 15  # it finishes open requests for at most 10 s on SIGTERM
MAIN_STOP_S = 30  # after the bridge died: how long the API or worker gets to stop
READY_LINE = b"engine-bridge listening on "
LOOPBACK = {"127.0.0.1", "localhost", "::1"}
# Copied from this environment into the bridge's, when set.
BRIDGE_PASSTHROUGH = ("PATH", "HOME", "LANG", "TZ", "NODE_ENV", "ENGINE_BRIDGE_MAX_BODY_BYTES")


def bridge_port(settings: Settings) -> int:
    """The port to start the bridge on: the one the API will call (ENGINE_BRIDGE_URL)."""
    url = urlsplit(settings.engine_bridge_url)
    if url.hostname not in LOOPBACK:
        raise SystemExit(
            "ENGINE_BRIDGE_URL must point at this machine (http://127.0.0.1:<port>): the launcher"
            f" starts the bridge here, and the bridge must never be reachable from outside."
            f" Got {settings.engine_bridge_url}"
        )
    return url.port or 80


def bridge_env(port: int) -> dict[str, str]:
    env = {name: os.environ[name] for name in BRIDGE_PASSTHROUGH if name in os.environ}
    env["ENGINE_BRIDGE_PORT"] = str(port)
    return env


def exit_code(returncode: int) -> int:
    """A child's return code as a process exit code (killed by signal N becomes 128 + N, as in a shell)."""
    return returncode if returncode >= 0 else 128 - returncode


def say(message: str) -> None:
    print(f"[launch] {message}", file=sys.stderr, flush=True)


async def _pump_bridge_output(bridge: Process, ready: asyncio.Event) -> None:
    """Pass the bridge's output on (so it reaches the platform's logs) and spot its ready line.

    The pipe must be read all the time: a full pipe would stop the bridge.
    """
    assert bridge.stdout is not None
    async for line in bridge.stdout:
        sys.stdout.buffer.write(b"[engine-bridge] " + line)
        sys.stdout.flush()
        if line.startswith(READY_LINE):
            ready.set()


async def _first(*aws: asyncio.Future[object] | asyncio.Task[object], within: float | None = None) -> None:
    """Wait until any of these is done, or `within` seconds have passed."""
    await asyncio.wait(aws, timeout=within, return_when=asyncio.FIRST_COMPLETED)


async def _stop(process: Process, grace_s: float | None) -> int:
    """SIGTERM, then SIGKILL if it has not stopped after `grace_s` seconds (None: wait for it)."""
    if process.returncode is None:
        process.terminate()
        try:
            await asyncio.wait_for(process.wait(), grace_s)
        except TimeoutError:
            process.kill()
            await process.wait()
    assert process.returncode is not None
    return process.returncode


async def run(role: str) -> int:
    settings = get_settings()  # a missing DATABASE_URL stops here, before anything starts
    port = bridge_port(settings)
    if role == "worker":
        # The worker's own refusals (no REDIS_URL, QUEUE_WORKER=off), before Node starts.
        from app.worker import check_settings

        check_settings(settings)
    loop = asyncio.get_running_loop()
    stopping = asyncio.Event()
    for sig in (signal.SIGTERM, signal.SIGINT):
        loop.add_signal_handler(sig, stopping.set)
    stop_requested = asyncio.ensure_future(stopping.wait())

    # Own sessions: a Ctrl-C in a terminal reaches only this launcher, which
    # then stops the children in the right order.
    bridge = await asyncio.create_subprocess_exec(
        *BRIDGE_COMMAND,
        cwd=REPO_ROOT,
        env=bridge_env(port),
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        start_new_session=True,
    )
    ready = asyncio.Event()
    pump = asyncio.create_task(_pump_bridge_output(bridge, ready))
    bridge_exited = asyncio.ensure_future(bridge.wait())
    main: Process | None = None
    try:
        bridge_ready = asyncio.ensure_future(ready.wait())
        await _first(bridge_ready, bridge_exited, stop_requested, within=BRIDGE_START_S)
        bridge_ready.cancel()
        if stopping.is_set():
            return 0
        if not ready.is_set():
            why = "stopped" if bridge_exited.done() else f"did not start within {BRIDGE_START_S} s"
            say(f"the engine bridge {why}; not starting the {role}")
            return 1

        main = await asyncio.create_subprocess_exec(sys.executable, *ROLES[role], start_new_session=True)
        main_exited = asyncio.ensure_future(main.wait())
        await _first(main_exited, bridge_exited, stop_requested)
        if main_exited.done():
            say(f"the {role} stopped (exit code {main.returncode}); stopping the engine bridge")
            return exit_code(main.returncode or 0)
        if stopping.is_set():
            # The API or worker finishes what it is doing; the bridge stays up meanwhile.
            return exit_code(await _stop(main, None))
        say(f"the engine bridge stopped (exit code {bridge.returncode}); stopping the {role}")
        await _stop(main, MAIN_STOP_S)
        return 1
    finally:
        if main is not None and main.returncode is None:
            await _stop(main, MAIN_STOP_S)
        await _stop(bridge, BRIDGE_STOP_S)
        await pump
        stop_requested.cancel()


def main() -> None:
    role = sys.argv[1] if len(sys.argv) == 2 else ""
    if role not in ROLES:
        raise SystemExit("usage: python -m app.launch api|worker")
    sys.exit(asyncio.run(run(role)))


if __name__ == "__main__":
    main()
