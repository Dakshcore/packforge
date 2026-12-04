"""Start the API: `uv run python -m app`. Listens on PORT (default 4000)."""

import uvicorn

from app.config import get_settings


def main() -> None:
    settings = get_settings()
    # All network interfaces, like the TS API's app.listen(port).
    uvicorn.run("app.main:create_app", factory=True, host="0.0.0.0", port=settings.port)


if __name__ == "__main__":
    main()
