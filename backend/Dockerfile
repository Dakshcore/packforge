# PackForge API (Python) and its job worker: one image, two commands.
#
# Build from the REPOSITORY ROOT, not from backend/:
#   docker build -f backend/Dockerfile -t packforge-backend .
# The engine bridge (services/engine-bridge) and the TypeScript engine it runs
# (packages/*) live outside backend/, so the build context is the whole
# repository. backend/Dockerfile.dockerignore picks out the few files needed.
#
# Commands (see backend/DEPLOY.md):
#   python -m app.launch api       the API (default), with WEB_CONCURRENCY processes
#   python -m app.launch worker    the separate job worker (needs REDIS_URL)
#   python -m app.db.migrate       migrations; run before each deploy
# Both launch commands start the engine bridge beside them (app/launch.py).

# Node only runs the engine bridge, which needs Node 22.18 or newer. Debian's
# own nodejs package is older, so the binary is copied from the official image
# built on the same Debian release (same system libraries).
FROM node:22-bookworm-slim AS node

FROM python:3.12-slim-bookworm

# uv installs the exact versions recorded in uv.lock.
COPY --from=ghcr.io/astral-sh/uv:0.13.13 /uv /bin/uv
COPY --from=node /usr/local/bin/node /usr/local/bin/node
ENV UV_COMPILE_BYTECODE=1 \
    UV_LINK_MODE=copy \
    UV_PYTHON_DOWNLOADS=never \
    PYTHONUNBUFFERED=1

# The same layout as the repository, so the bridge finds packages/ at
# ../../packages from its own file, as it does in a checkout.
WORKDIR /srv/backend
# Dependencies first, so code-only changes reuse this cached layer.
COPY backend/pyproject.toml backend/uv.lock backend/.python-version ./
RUN uv sync --frozen --no-dev --no-install-project

# What the bridge loads: its one file, and the five engine packages' sources.
# package.json is needed too: its "type": "module" tells Node the .ts files are
# ES modules. No npm install: the packages import nothing from node_modules.
COPY services/engine-bridge/server.mts /srv/services/engine-bridge/
COPY packages/shared/package.json /srv/packages/shared/
COPY packages/shared/src /srv/packages/shared/src
COPY packages/dielines/package.json /srv/packages/dielines/
COPY packages/dielines/src /srv/packages/dielines/src
COPY packages/preflight/package.json /srv/packages/preflight/
COPY packages/preflight/src /srv/packages/preflight/src
COPY packages/cost/package.json /srv/packages/cost/
COPY packages/cost/src /srv/packages/cost/src
COPY packages/ai/package.json /srv/packages/ai/
COPY packages/ai/src /srv/packages/ai/src

COPY backend/alembic.ini ./
COPY backend/app ./app
# Compile our own code now: the app runs as a user that cannot write here.
RUN python -m compileall -q app

# NODE_ENV=production, as in the TS image: refuses dev-header logins and the
# factory-registry stub. The name stays NODE_ENV so both APIs read one variable.
# WEB_CONCURRENCY: API processes (uvicorn workers). Each has its own database
# pool; see DEPLOY.md before raising it.
ENV PATH="/srv/backend/.venv/bin:$PATH" \
    NODE_ENV=production \
    WEB_CONCURRENCY=2

RUN useradd --system --no-create-home --uid 10001 packforge
USER packforge

# Reads PORT (default 4000) like the TS API; Railway sets PORT itself.
EXPOSE 4000
CMD ["python", "-m", "app.launch", "api"]
