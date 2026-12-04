# PackForge API (Python). Build from the backend folder:
#   docker build -t packforge-backend backend
# Prompt 12 adds production settings (worker processes, migrations, Railway).
FROM python:3.12-slim

# uv installs the exact versions recorded in uv.lock.
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

WORKDIR /app
# Dependencies first, so code-only changes reuse this cached layer.
COPY pyproject.toml uv.lock .python-version ./
RUN uv sync --frozen --no-dev --no-install-project
COPY alembic.ini ./
COPY app ./app

ENV PATH="/app/.venv/bin:$PATH"
# Same as the TS image: production mode refuses dev-header logins and the
# factory-registry stub. The name stays NODE_ENV so both APIs read one variable.
ENV NODE_ENV=production
EXPOSE 4000
# Reads PORT (default 4000) like the TS API. Run `python -m app.db.migrate`
# before starting it (prompt 12 wires that into the deploy).
CMD ["python", "-m", "app"]
