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
uv run --env-file ../.env python -m app.db.migrate   # bring the database up to date first
uv run --env-file ../.env python -m app              # http://localhost:4000, docs at /docs
```

`app.db.migrate` works on an empty database, on one the TS API's
`prisma migrate deploy` already set up (it records that point without touching
any table), and on one it set up itself. Plain Alembic commands work too, e.g.
`uv run --env-file ../.env alembic check` (are the models and database the same?).

## Test and lint

```sh
uv run pytest                # database tests are skipped without TEST_DATABASE_URL
TEST_DATABASE_URL=postgresql://packforge:packforge@localhost:5432/packforge_test uv run pytest
TEST_POOLER_DATABASE_URL=<Supabase pooler URL, port 6543> uv run pytest -k pooler   # read-only check
uv run ruff check .          # lint
uv run ruff format .         # auto-format
```

`docker compose up -d db` (from the repo root) starts a Postgres on port 5432;
create the test database once with
`docker compose exec db createdb -U packforge packforge_test`. Database tests
each work in their own throwaway schema inside that database and drop it after.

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
| `app/domain/shared/` | design documents, the version hash, barcode maths, brief schema; `js.py` copies JavaScript behaviour |
| `app/db/` | connection pool, sessions, the 18 table models, ids |
| `app/db/migrations/` | Alembic: one revision per Prisma migration, running Prisma's own SQL (`prisma_sql/`) |
| `app/jobs/` | background jobs (prompt 10) |
| `app/services/` | Clerk, Stripe, Razorpay, S3, prepress clients |
| `app/engine/` | interface to the dieline/rendering engine (prompt 5) |
| `tests/` | pytest suite |
| `tests/fixtures/` | expected results recorded from the TS code |
| `tools/` | scripts that record those fixtures (`node tools/dump_shared_fixtures.mjs`) |
