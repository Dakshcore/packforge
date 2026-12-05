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

The engine (dielines, exports, preflight, AI) is still the TypeScript code. The
API reaches it through a small Node server on the same machine, at
`ENGINE_BRIDGE_URL` (default `http://127.0.0.1:4100`). Start it from the repo
root with Node 22.18+, no `npm install` needed:

```sh
node --experimental-strip-types services/engine-bridge/server.mts
```

`services/engine-bridge/README.md` lists its endpoints.

With `REDIS_URL` set, exports, artwork renders and direction sets run as jobs
on Redis (`app/jobs`). Each API process also runs a worker unless
`QUEUE_WORKER=off`; a separate worker process takes the same environment:

```sh
docker compose up -d redis                                   # from the repo root; Redis on port 6380
uv run --env-file ../.env python -m app.worker               # needs REDIS_URL
```

Start the API with `python -m app` (or pass the options in `SOCKET_OPTIONS`,
`app/__main__.py`): the job socket's 16 KB message limit and 30-second pings
are uvicorn settings. `WEB_CONCURRENCY` (default 1) sets how many API
processes it starts.

`python -m app.launch api` (or `worker`) starts the engine bridge and then the
API (or worker), and stops them together; it is what the Docker image runs.
The image builds from the repository root
(`docker build -f backend/Dockerfile -t packforge-backend .`), and
`docker compose --profile backend up -d --build` runs the API, a worker and
Redis locally. Production (Railway), the switch from the TS API, rollback and
the Vercel `API_URL`: [DEPLOY.md](DEPLOY.md).

## Test and lint

```sh
uv run pytest                # database tests are skipped without TEST_DATABASE_URL
TEST_DATABASE_URL=postgresql://packforge:packforge@localhost:5432/packforge_test uv run pytest
TEST_POOLER_DATABASE_URL=<Supabase pooler URL, port 6543> uv run pytest -k pooler   # read-only check
TEST_REDIS_URL=redis://localhost:6380 uv run pytest tests/test_jobs_redis.py   # the job queue (that URL is the default)
uv run pytest tests/test_e2e.py   # apps/api/test/e2e.test.mjs, ported: the whole API on a real port
uv run ruff check .          # lint
uv run ruff format .         # auto-format
```

`docker compose up -d db` (from the repo root) starts a Postgres on port 5432;
create the test database once with
`docker compose exec db createdb -U packforge packforge_test`. Database tests
each work in their own throwaway schema inside that database and drop it after,
except `tests/test_e2e.py`: like the TS e2e test it shares one schema,
`api_test_py`, across its tests, rebuilds it at the start of a run and leaves
it afterwards for inspection.

CI runs both commands against Postgres 16 (`.github/workflows/ci.yml`, job `backend`).

The job queue tests (`tests/test_jobs_redis.py`, and two in `tests/test_e2e.py`)
need Redis and skip when nothing answers at `TEST_REDIS_URL` (`docker compose up -d redis`, or any local
Redis 6.2+ / Valkey). They bring their own S3 stand-in (`tests/s3stub.py`).

Tests that need Node 22.18+ skip without it: the engine bridge tests (they
start `services/engine-bridge` themselves) and the checks that the recorded
fixtures in `tests/fixtures/` are still what the TS code produces.

The Clerk fixture check also needs the `@clerk/backend` package: it is found
after `pnpm install` in the repo, or point `CLERK_NODE_MODULES` at a folder
where it is installed (the version in `pnpm-lock.yaml`):

```sh
mkdir /tmp/clerk && (cd /tmp/clerk && npm install --ignore-scripts @clerk/backend@3.35.1)
CLERK_NODE_MODULES=/tmp/clerk uv run pytest tests/test_clerk_fixtures.py
```

## Layout

| Path | What lives there |
|---|---|
| `app/main.py` | `create_app()`: builds the app, startup checks |
| `app/config.py` | settings from environment variables |
| `app/errors.py` | the three TS error shapes and the handlers that produce them; `invalid` / `transition` / `must` |
| `app/auth/` | authentication (`CurrentCtx`, Clerk tokens, dev headers), first sight of an org, role checks |
| `app/ledger.py` | the credit ledger in the database: `spend`, `grant`, `balance` |
| `app/audit.py` | audit events |
| `app/middleware.py` | Express-compatible request body parsing |
| `app/schema.py` | `ApiModel` (camelCase JSON), `ApiIn` (request bodies: camelCase names only) and `Timestamp` (JS date format) |
| `app/zod.py` | request field types that accept and refuse what the TS API's zod schemas do |
| `app/routers/` | one module per TS controller |
| `app/routers/support.py` | helpers the routers share: `transaction()`, `invalid_async()`, `FiniteRecord` |
| `app/design_store.py` | loading a design and its versions, `append_version`; used by the design, production and marketplace routes |
| `app/work/` | the paid work that can run as a job: `directions.py` (AI directions), `exports.py` (build, record and charge an export), `render.py` (AI panel artwork); `run_inline` runs it inside the request when there is no queue |
| `app/domain/` | business rules ported from `packages/*` (no database, no HTTP) |
| `app/domain/shared/` | design documents, the version hash, barcode maths, brief schema; `js.py` copies JavaScript behaviour |
| `app/domain/collab/` | plans, credit packs and the ledger, payments, comments, approvals, diff and reorder, analytics, marketplace commission |
| `app/domain/marketplace/` | factory verification, matching, RFQ / quote / sample / order / escrow state machines |
| `app/domain/rules/` | compliance rule packs (Legal Metrology, FSSAI, EPR, GS1) and the approval gate |
| `app/domain/cost/` | substrates, the cost model, sustainability score, material swap |
| `app/db/` | connection pool, sessions, the 18 table models, ids, advisory locks |
| `app/db/migrations/` | Alembic: one revision per Prisma migration, running Prisma's own SQL (`prisma_sql/`) |
| `app/jobs/` | the job queue on Redis with arq (`queue.py`: `Jobs.run`, `Jobs.status`, job events) and the `/ws` progress socket (`socket.py`); `respond` gives a route's result or 202 |
| `app/worker.py` | the standalone job worker, `python -m app.worker` |
| `app/sentry.py` | `init_sentry`: error reporting when `SENTRY_DSN` is set |
| `app/__main__.py` | `python -m app`: uvicorn with the socket's limits (`SOCKET_OPTIONS`) and `WEB_CONCURRENCY` processes |
| `app/launch.py` | `python -m app.launch api\|worker`: the engine bridge and the API or worker, started and stopped together (the Docker image's command) |
| `app/services/` | clients for outside services: Stripe and Razorpay (`payments.py`: checkout, webhook signatures, reading gateway events), S3 for export files (`storage.py`), prepress (`prepress.py`), and `registry.py`, the GSTIN/Udyam lookup for factory verification |
| `app/engine/` | `EngineClient`: dielines, exports, preflight and AI, for now through the TS engine bridge |
| `Dockerfile`, `Dockerfile.dockerignore` | the production image (API, worker, engine bridge); build context is the repository root |
| `DEPLOY.md` | production on Railway, the switch from the TS API, rollback, `API_URL` on Vercel |
| `tests/` | pytest suite |
| `tests/fixtures/` | expected results recorded from the TS code |
| `tools/` | scripts that record those fixtures (`node tools/dump_<package>_fixtures.mjs`; `dump_clerk_fixtures.mjs` records `@clerk/backend`), and `web_live_check.mjs`, a walk through the web app against a running API with no mocks (see its header) |
| `../services/engine-bridge/` | temporary Node server that runs the TS engine (dielines, preflight, AI) for `app/engine` |
