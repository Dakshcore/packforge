# PackForge API (Python)

The FastAPI rewrite of `apps/api`. It must answer every request exactly as the
TypeScript API does, so the web app only has to change `API_URL`.

- `CONTRACT.md`: what every route accepts and returns. This is the spec.
- `PORTING_NOTES.md`: known oddities, deliberate differences, and how TypeScript
  ideas map to the Python code. Read it before porting a route.

## Setup

Install [uv](https://docs.astral.sh/uv/) (for example `pacman -S uv`, or
`curl -LsSf https://astral.sh/uv/install.sh | sh`). Then, in this folder:

```sh
uv sync                      # creates .venv with Python 3.12 and every dependency
```

## Run

The API reads the same environment variables as the TS API (root `.env.example`).
Only `DATABASE_URL` is required.

```sh
uv run --env-file ../.env python -m app     # http://localhost:4000, docs at /docs
```

## Test and lint

```sh
uv run pytest                # database tests are skipped without TEST_DATABASE_URL
TEST_DATABASE_URL=postgresql://packforge:packforge@localhost:5432/packforge_test uv run pytest
uv run ruff check .          # lint
uv run ruff format .         # auto-format
```

`docker compose up -d db` (from the repo root) starts a Postgres on port 5432;
create the test database once with
`docker compose exec db createdb -U packforge packforge_test`.

CI runs both commands against Postgres 16 (`.github/workflows/ci.yml`, job `backend`).

## Layout

| Path | What lives there |
|---|---|
| `app/main.py` | `create_app()`: builds the app, startup checks |
| `app/config.py` | settings from environment variables |
| `app/errors.py` | the three TS error shapes and the handlers that produce them |
| `app/middleware.py` | Express-compatible request body parsing |
| `app/schema.py` | `ApiModel` (camelCase JSON) and `Timestamp` (JS date format) |
| `app/routers/` | one module per TS controller |
| `app/domain/` | business rules ported from `packages/*` (no database, no HTTP) |
| `app/db/` | database engine; models and migrations from prompt 2 |
| `app/jobs/` | background jobs (prompt 10) |
| `app/services/` | Clerk, Stripe, Razorpay, S3, prepress clients |
| `app/engine/` | interface to the dieline/rendering engine (prompt 5) |
| `tests/` | pytest suite |
