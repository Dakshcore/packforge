"""Start the API: `uv run python -m app`. Listens on PORT (default 4000).

This starts only the API. It needs the engine bridge running beside it; in
production `python -m app.launch api` starts both (see app/launch.py).
"""

from typing import Any

import uvicorn

from app.config import get_settings
from app.jobs.socket import MAX_FRAME_BYTES, PING_INTERVAL_S

# The job socket's limits (CONTRACT.md section 7) are server settings in
# uvicorn, not something the app can set: a message over 16 KB closes the
# connection with 1009, and every client is pinged every 30 s and dropped when
# it has not answered within 30 s. Any other way of running the app (another
# ASGI server, `uvicorn` on the command line) must pass the same options.
SOCKET_OPTIONS: dict[str, Any] = {
    "ws_max_size": MAX_FRAME_BYTES,
    "ws_ping_interval": PING_INTERVAL_S,
    "ws_ping_timeout": PING_INTERVAL_S,
}


def main() -> None:
    settings = get_settings()
    # All network interfaces, like the TS API's app.listen(port). With
    # WEB_CONCURRENCY above 1, uvicorn starts that many processes on one port
    # and restarts any that dies; each runs the app's start-up and shut-down.
    uvicorn.run(
        "app.main:create_app",
        factory=True,
        host="0.0.0.0",
        port=settings.port,
        workers=settings.web_concurrency,
        **SOCKET_OPTIONS,
    )


if __name__ == "__main__":
    main()
