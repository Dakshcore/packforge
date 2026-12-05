# Deploying the Python API

How the Python API (`backend/`) replaces the TS API (`apps/api`) in production,
how to roll back, and what has to happen on Railway before **2027-01-01**.
Written for Daksh, who owns the Railway and Vercel dashboards.

## What runs where

| Where | What | Configured by |
|---|---|---|
| Railway service `packforge-api` (existing) | the **Python** API, from `backend/Dockerfile` | root `railway.toml` |
| Railway service for the job worker (new, optional) | `python -m app.launch worker`, same image | the dashboard (see "The job worker") |
| Vercel | the web app, unchanged | `API_URL` (see "API_URL on Vercel") |
| Postgres, Redis | unchanged; the Python API reads the same variables | |

`apps/api` is no longer deployed but stays in the repository until the Python
API has run in production for a week, so a rollback is one click.

### The image

One image, built from the **repository root**:

```sh
docker build -f backend/Dockerfile -t packforge-backend .
```

It contains Python with the API, Node (only for the engine bridge), the bridge
(`services/engine-bridge/server.mts`) and the five TypeScript packages it runs.
`backend/Dockerfile.dockerignore` lists exactly those files; nothing else from
the repository (no `.env`, no `node_modules`) gets into the build.

| Command | What it does |
|---|---|
| `python -m app.launch api` | the default. Starts the engine bridge, waits until it listens, then starts the API with `WEB_CONCURRENCY` processes (2 in the image). |
| `python -m app.launch worker` | the same with the job worker instead of the API. Needs `REDIS_URL`. |
| `python -m app.db.migrate` | the migrations; Railway's pre-deploy step. |

Why the bridge is inside: it listens on 127.0.0.1 only and has no
authentication, so every container that calls the TS engine runs its own.
`app/launch.py` starts and stops the pair together. On SIGTERM it stops the
API (or worker) first, so the requests or jobs it finishes can still reach the
engine, then the bridge. If either one dies, the other is stopped and the
container exits, so Railway restarts the whole thing. Its log lines start with
`[launch]`, the bridge's with `[engine-bridge]`.

## The switch (merging prompt 12 to main)

Nothing changes in production until this is merged to `main`. Then
`deploy.yml` runs:

1. **CI** (the gate), now including the backend tests on Postgres **and Redis**,
   and the `backend-image` job, which builds the image and runs the
   migrations, the API and the worker from it.
2. **`railway up --service packforge-api`** builds `backend/Dockerfile`.
3. **Pre-deploy: `python -m app.db.migrate`.** On the production database,
   which Prisma built, the first run prints
   `stamped a Prisma-managed database at <newest migration>, then upgraded to head`.
   That only creates Alembic's `alembic_version` table with one row; no
   PackForge table is touched. Later runs print
   `upgraded an Alembic-managed database to head`. If it prints
   `migration refused: ...`, the deploy stops and the TS API keeps running.
   *Why not a bare `alembic upgrade head`, as prompt 12 said:* on a database
   Prisma built, it would try to create every table again and fail. The
   module runs `alembic upgrade head` itself, after that one-time stamp.
4. Railway starts the new deployment and waits for `GET /health` to answer
   `{"status":"ok","db":"ok"}` (60 s). Then traffic moves to it and the TS
   deployment is stopped.

**Check after the first deploy:** the Railway logs show
`[engine-bridge] engine-bridge listening on http://127.0.0.1:4100`, then
`PackForge API listening on ... (auth: clerk, ...)` twice (two processes).
Sign in on the web app, open a design, run preflight, export a PDF.

**Pick a quiet time.** Jobs that the TS API queued on Redis but had not
started are not run by the Python workers (PORTING_NOTES.md, prompt 10, note 8).
Their users see the job disappear and have to retry.

### Before merging

- If production's `DATABASE_URL` goes through Supabase's pooler (port 6543),
  run `TEST_POOLER_DATABASE_URL=<that URL> uv run pytest tests/test_db_models.py -k real_supabase_pooler`
  first. It is read-only, and the pooler is the one thing in the database layer
  never tested against the real service (PORTING_NOTES.md, "Supabase's pooler").
- Check the database connection budget (see "Settings").
- The Railway service's root directory must be the repository root (it already
  is for the TS API, whose Dockerfile also builds from the root).

## API_URL on Vercel

The web app reaches the API through the `/api/:path*` rewrite to `API_URL`
(`apps/web/next.config.mjs`): `/api/projects` goes to `<API_URL>/projects`.

- **With this PR, `API_URL` does not change.** The Python API takes over the
  existing `packforge-api` service, so it keeps the same Railway URL.
- **If the API moves to another service or domain** (a new Railway service, a
  custom domain): set `API_URL` in Vercel → Project → Settings → Environment
  Variables (Production) to the new origin, e.g.
  `https://packforge-backend-production.up.railway.app`. Use no trailing slash
  and no `/api`. Then **redeploy the web app**: Next.js reads `rewrites()` while
  building, so a deployment that is already running keeps the old URL.
  Check with `curl https://<web domain>/api/health`.
  Also move the Stripe and Razorpay webhook URLs if they point at the old
  domain directly (`/webhooks/stripe`, `/webhooks/razorpay`).
- **The job socket** (`wss://<web domain>/api/ws`) goes through the same
  rewrite. Whether Vercel passes WebSocket upgrades through a rewrite has not
  been checked (PORTING_NOTES.md, prompt 11). If it does not, the web app falls
  back to asking `GET /jobs/:id`, as it did with the TS API.

## Rolling back to the TS API (first week)

1. Railway → `packforge-api` → Deployments → the last TS deployment →
   **Rollback**. That redeploys the TS image.
   The database is fine for it: the Python side only added the
   `alembic_version` table, which Prisma ignores, and `_prisma_migrations` is
   untouched.
2. Stop the next push to `main` from deploying Python again: revert the
   prompt 12 merge commit, which brings back the TS `railway.toml` and
   `deploy.yml`.

To keep the rollback possible all week:

- Schema changes still go through a Prisma migration in `apps/api`, copied into
  `backend/` (PORTING_NOTES.md, "How the migrations work"). Do not add an
  Alembic-only migration until `apps/api` is deleted.
- Jobs queued on the Python side are not run by the TS API either.

## The job worker (optional; needs Redis)

Without `REDIS_URL`, work runs inside the API request, as it did with the TS
API, and no worker is needed (it refuses to start without `REDIS_URL`). With
`REDIS_URL`, every API process also runs jobs unless `QUEUE_WORKER=off`, again
as with the TS API. A separate worker takes that load off the API.

New Railway services cannot use a config file like `railway.toml` (Railway
deprecated those), so the worker is set up in the dashboard:

1. New → Empty Service, in the same project and environment. No public domain
   (it serves no HTTP) and no GitHub source (deploys come from `deploy.yml`).
2. Variables: the same as `packforge-api` (`DATABASE_URL`, `REDIS_URL`,
   `QUEUE_PREFIX`, `QUEUE_CONCURRENCY`, the AI, S3, Sentry and prepress
   variables). Railway's shared variables avoid keeping two copies.
   Add `RAILWAY_DOCKERFILE_PATH=backend/Dockerfile`, or set the Dockerfile
   path under Settings → Build.
3. Settings → Deploy: custom start command `python -m app.launch worker`;
   no healthcheck path; no pre-deploy command (the API's deploy migrates);
   restart policy "On failure".
   Set the draining time (teardown) to about **330 seconds**. On SIGTERM the
   worker finishes the jobs it is running, and an AI call may take up to
   300 s. Railway's documentation does not state the default.
4. GitHub → repository Settings → Variables: `RAILWAY_WORKER_SERVICE` = the
   service's name. From then on `deploy.yml` deploys the worker after the API.
   Until it is set, that step is skipped.
5. Check the worker's logs: `PackForge worker consuming ...`. If they show
   `PackForge API listening` instead, Railway applied the root `railway.toml`
   to the new service. The deployment's details page marks settings that came
   from a file with a file icon. Override the start command and report it.
6. Only then set `QUEUE_WORKER=off` on `packforge-api` and redeploy it. With it
   off and no worker running, queued jobs would never run.

## Settings

The Python API reads the TS API's variable names (CONTRACT.md section 9), so
`packforge-api`'s variables carry over unchanged. Differences:

| Variable | |
|---|---|
| `WEB_CONCURRENCY` | new: API processes. The image sets 2; the setting's own default is 1. |
| `ENGINE_BRIDGE_URL` | new: where the API calls the bridge. Default `http://127.0.0.1:4100`. Must stay on 127.0.0.1: the launcher starts the bridge on that port and refuses another host. |
| `JSON_BODY_LIMIT_BYTES` | new: default 100 KB, as Express. |
| `NODE_ENV` | the image sets `production`, as the TS image did. |
| Prisma pool options in `DATABASE_URL` (`connection_limit`, `pool_timeout`) | ignored. |

**Database connections.** Each API process and the worker keep their own pool
of up to 15 connections (SQLAlchemy's default 5, plus 10 when busy). Two API
processes and a worker can open 45, against the TS API's single Prisma pool
(by default 2 × CPUs + 1). Check the plan's limit in Supabase. If it is tight,
lower `WEB_CONCURRENCY` to 1, or use the pooler.

**Logs.** uvicorn prints one line per request (the TS API printed none).

## Before 2027-01-01: move off railway.toml

Railway has deprecated config files (`railway.toml`) in favour of
Infrastructure as Code (`.railway/railway.ts`), and **stops reading them on
2027-01-01**. After that date, a deploy of `packforge-api` would lose the
Dockerfile path, the pre-deploy migration and the health check. Railway's
documented steps (https://docs.railway.com/infrastructure-as-code#migrating-from-config-as-code):

```sh
railway config migrate             # preview the .railway/railway.ts it would write from railway.toml
railway config migrate --apply     # write it
railway config migrate cutover     # stop the service reading railway.toml
railway config plan                # check, then: railway config apply
```

Do not delete `railway.toml` before the cutover. Prompt 12 could not do this
step: `.railway/` is outside the files it may change, and the TypeScript file
needs `npm install railway` in the workspace. Python authoring
(`.railway/railway.py`) exists but is in beta. `deploy.yml` keeps deploying
with `railway up` afterwards.

## Locally

```sh
docker compose --profile backend up -d --build   # API on :4000 (BACKEND_PORT to change), worker, Redis
```

The backend services use their own database, `packforge_backend`, on the
compose Postgres. They do not use `apps/api`'s `packforge`, because a database
the Python migrations create must never be handed to `prisma migrate deploy`.
They run with `NODE_ENV=development` and `AUTH_MODE=dev-headers`, so the web
app works against them without Clerk keys (`API_URL=http://localhost:4000`).
