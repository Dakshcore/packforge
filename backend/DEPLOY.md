# Deploying the Python API

How the Python API (`backend/`) replaces the TS API (`apps/api`) in production,
how to roll back, and what has to happen on Railway before **2027-01-01**.
Written for Daksh, who owns the Railway and Vercel dashboards.

**Status: not switched yet.** Merging the backend (`backend/`, its CI jobs,
the compose profile, the engine bridge) changes nothing in production: the
root `railway.toml` and `.github/workflows/deploy.yml` still build and deploy
the TS API from `apps/api/Dockerfile`. The switch is its own pull request,
branch `feat/switch-api-to-python`, which changes only those two files. The
rest of this guide describes production after the switch.

## What runs where (after the switch)

| Where | What | Configured by |
|---|---|---|
| Railway service `packforge-api` (existing) | the **Python** API, from `backend/Dockerfile` | root `railway.toml` |
| Railway service for the job worker (optional, **later**: only after the move off `railway.toml`) | `python -m app.launch worker`, same image | see "The job worker" |
| Vercel | the web app, unchanged | `API_URL` (see "API_URL on Vercel") |
| Postgres, Redis | unchanged; the Python API reads the same variables | |

After the switch, `apps/api` is no longer deployed, but it stays in the
repository until the Python API has run in production for a week, so a
rollback is one click.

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

## The switch (its own pull request)

Production keeps the TS API until the switch pull request (branch
`feat/switch-api-to-python`; it changes only `railway.toml` and `deploy.yml`)
is merged to `main`. Then `deploy.yml` runs:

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
   `railway up --ci` waits for all of this and fails the GitHub job if the
   build, the migration or the health check fails (Railway's `railway up`
   reference: exit code 0 only when the deployment succeeds).

**How old deployments stop.** On every deploy, once the new deployment is
live, Railway sends the old one SIGTERM, then SIGKILL after `drainingSeconds`.
Railway's default is 0, an immediate kill, which is what the TS API always
got. The switched `railway.toml` sets 330 s: on SIGTERM the API stops taking requests,
finishes the ones it has and any jobs it is running (an AI call may take up to
300 s), then exits by itself, so an idle API still stops at once.

**Check after the first deploy:** the Railway logs show
`[engine-bridge] engine-bridge listening on http://127.0.0.1:4100`, then
`PackForge API listening on ... (auth: clerk, ...)` twice (two processes).
Sign in on the web app, open a design, run preflight, export a PDF.

**Pick a quiet time.** Jobs that the TS API queued on Redis but had not
started are not run by the Python workers (PORTING_NOTES.md, prompt 10, note 8).
Their users see the job disappear and have to retry.

### Before merging

- The backend pull request is merged, and so is the `ci.yml` fix that lets a
  push to `main` deploy at all (branch `fix/ci-deploy-and-prepress`). Before
  that fix, the push-triggered CI run and `deploy.yml`'s gate shared one
  concurrency group, and the gate was cancelled, so nothing was deployed.
- Find out which kind of `DATABASE_URL` production uses. For "long-running
  containers" Supabase recommends the **direct connection**
  (`db.<ref>.supabase.co:5432`). It is IPv6 only, so on Railway the service
  needs outbound IPv6. Without IPv6, use the pooler in **session mode** (port
  5432 on the `pooler.supabase.com` host). Transaction mode (port 6543) is
  meant for serverless and autoscaling. The Python API handles all three
  (https://supabase.com/docs/guides/troubleshooting/using-sqlalchemy-with-supabase-FUqebT,
  read 2026-12-06).
- If it uses port 6543, run
  `TEST_POOLER_DATABASE_URL=<that URL> uv run pytest tests/test_db_models.py -k real_supabase_pooler`
  first. It is read-only, and transaction mode is the one thing in the
  database layer never tested against the real service (PORTING_NOTES.md,
  "Supabase's pooler").
- Check the database connection budget (see "Settings").
- The Railway service's root directory must be the repository root (it already
  is for the TS API, whose Dockerfile also builds from the root).

## API_URL on Vercel

The web app reaches the API through the `/api/:path*` rewrite to `API_URL`
(`apps/web/next.config.mjs`): `/api/projects` goes to `<API_URL>/projects`.

- **With the switch, `API_URL` does not change.** The Python API takes over the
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
  rewrite. Vercel's documentation does not say whether a rewrite to an outside
  address passes WebSocket upgrades on. Its WebSocket support covers
  connections that end in a Vercel Function, and a Vercel GitHub discussion
  (#5560) reports a `wss://` rewrite being ignored, with no answer. **Expect it
  not to work.** The web app then falls back to asking `GET /jobs/:id`, as it
  did with the TS API, so jobs still finish, with coarser progress. Check on a
  preview deployment. Making it work would mean the browser opening the socket
  on the API's own domain: a web app change, plus allowing that origin.

## Rolling back to the TS API (first week)

1. Railway → `packforge-api` → Deployments → the last TS deployment →
   **Rollback**. That redeploys the TS image.
   The database is fine for it: the Python side only added the
   `alembic_version` table, which Prisma ignores, and `_prisma_migrations` is
   untouched.
2. Stop the next push to `main` from deploying Python again: revert the
   switch's commit on `main`, through a pull request. Pull requests are
   squash-merged, so the switch is one commit that changes only
   `railway.toml` and `deploy.yml`; reverting it leaves `backend/` in place.
   Merging the revert redeploys the TS API from `main`.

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

**Create it only after the move off `railway.toml`** (see "Before
2027-01-01"). Railway's documentation says a service with no config-file
path still reads a `railway.toml` at the repository root until that file is
gone or the 2027-01-01 cutoff. A new worker service created now would get the
API's start command, pre-deploy migration and health check from it. It also
says new services cannot use config files at all. The two statements
contradict each other, so don't rely on either.

Until then, run without it: with `REDIS_URL` set and `QUEUE_WORKER` left on
(the default), the API processes run the jobs themselves, as the TS API did.

Once `railway.toml` is gone, define the worker in `.railway/` next to the API
or set it up in the dashboard:

1. New → Empty Service, in the same project and environment. No public domain
   (it serves no HTTP) and no GitHub source (deploys come from `deploy.yml`).
2. Variables: the same as `packforge-api` (`DATABASE_URL`, `REDIS_URL`,
   `QUEUE_PREFIX`, `QUEUE_CONCURRENCY`, the AI, S3, Sentry and prepress
   variables). Railway's shared variables avoid keeping two copies.
   Add `RAILWAY_DOCKERFILE_PATH=backend/Dockerfile` (Railway's variables
   reference; its default is `Dockerfile`).
3. Settings → Deploy: custom start command `python -m app.launch worker`;
   no healthcheck path; no pre-deploy command (the API's deploy migrates);
   restart policy "On failure".
   Set the draining time to about **330 seconds**
   (`RAILWAY_DEPLOYMENT_DRAINING_SECONDS=330`). Railway's default is 0, an
   immediate kill. On SIGTERM the worker finishes the jobs it is running, and
   an AI call may take up to 300 s.
4. GitHub → repository Settings → Variables: `RAILWAY_WORKER_SERVICE` = the
   service's name. From then on `deploy.yml` deploys the worker after the API.
   Until it is set, that step is skipped. The worker is never deployed against
   a schema the API has not migrated yet: `railway up --ci` for the API waits
   until the API's deployment, including its pre-deploy migration, has
   succeeded, and stops the job if it fails.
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
| `DIELINE_ENGINE` | new: `python` (default) draws dielines with the Python port in `app/engine/dielines`; `bridge` sends them to the TypeScript engine as before. Only for switching back if the port is ever found to disagree with the TS engine; preflight and AI use the bridge either way. |
| `JSON_BODY_LIMIT_BYTES` | new: default 100 KB, as Express. |
| `NODE_ENV` | the image sets `production`, as the TS image did. |
| `connection_limit`, `pool_timeout` in `DATABASE_URL` | read as Prisma reads them, but **per process**: see below. `socket_timeout` is ignored. |

**Database connections.** Each API process and the worker keep their own pool:

- **Without `connection_limit` in `DATABASE_URL`:** up to 15 connections each
  (SQLAlchemy's 5, plus 10 when busy).
- **With `connection_limit=N`:** exactly N at most each, a hard cap. So
  `connection_limit=5` with two API processes and a worker means 15 in all.
  The TS API had one process, so the same URL meant 5.
- **`pool_timeout=S`:** a request waits S seconds for a free connection, then
  fails with a 500, as with Prisma.

During a deploy the old deployment drains while the new one runs, so for up to
`drainingSeconds` both pools count.

Supabase's limits for direct connections, by compute size, are Nano and Micro
60, Small 90, Medium 120, Large 160
(https://supabase.com/docs/guides/platform/compute-and-disk, read 2026-12-06).
Supabase's own services use some of them. Its SQLAlchemy guide suggests that
apps not using its REST client, which PackForge doesn't, use at most about 80%
(link under "Before merging"). Through the shared pooler, the pooler's client
limit counts instead (200 on Nano and Micro, 400 on Small).

On Nano or Micro with the direct connection, set `connection_limit` in
`DATABASE_URL` (for example 5), or `WEB_CONCURRENCY=1`.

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

**Order: the switch to Python first, then this.** Railway does not read
`.railway/` when it deploys. Its settings are applied with `railway config
apply` (or Railway's GitHub Action). If this move came first, the switch would
need a hand-run `apply` at merge time as well as the merge. Doing it after the
switch converts the Python settings, including `drainingSeconds`. Check they
all came across in `railway config plan`. Then delete `railway.toml`, and only
then create the job worker.

## Locally

```sh
docker compose --profile backend up -d --build   # API on :4000 (BACKEND_PORT to change), worker, Redis
```

The backend services use their own database, `packforge_backend`, on the
compose Postgres. They do not use `apps/api`'s `packforge`, because a database
the Python migrations create must never be handed to `prisma migrate deploy`.
They run with `NODE_ENV=development` and `AUTH_MODE=dev-headers`, so the web
app works against them without Clerk keys (`API_URL=http://localhost:4000`).
