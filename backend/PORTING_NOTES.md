# Porting notes

Running log for the FastAPI rewrite. Each prompt adds what it noticed. Rule: port
behaviour as-is and record oddities here; fixes happen in separate, later PRs so
the parity tests stay meaningful.

Format: what the TypeScript API does, why it matters, and what to do in Python.

## Found while writing CONTRACT.md (prompt 0)

1. **The same error comes back in different shapes.** NestJS's built-in
   exceptions give `{message, error, statusCode}` (shape A), while
   `new HttpException("text", code)` gives `{statusCode, message}` (shape B).
   Some routes use one for "missing" and the other for "not yours", with the same
   message: `rfq not found`, `quote not found`, `sample not found`, `order not found`.
   Some 409s are shape B (duplicate GSTIN, duplicate quote, duplicate sample).
   Approvals answer a Viewer with 403 shape B; every other 403 is shape A.
   *Python:* reproduce each shape exactly as CONTRACT.md says. The frontend only
   reads `message`, so standardising later is safe, but do it as its own PR.

2. **Errors raised inside a job always come back as shape B**, inline or queued
   (`Jobs.process` stores `{status, message}` and `unwrap` re-raises it).

3. **POST routes answer 201 even when nothing is created**, for example
   `POST /comments/:id/resolve`. That's NestJS's default. *Python:* set
   `status_code=201` on every POST route the contract marks 201.

4. **Admin actions are audited under the admin's org, not the target's.** Credit
   grants (`credits.grant`) and factory verification (`factory.verify`) write the
   audit row with the admin's `orgId`, so the affected org never sees them in
   `GET /audit`. Port as-is; likely worth fixing later.

5. **Exports contain only the dieline.** `runExport` builds the file from
   `templateCode` + `params`; artwork and text in the document are ignored. The
   FREE-plan watermark is only applied to SVG, so DXF/CF2/PDF exports from FREE
   orgs have `watermarkRequired: true, watermarked: false`. Engine-phase work.

6. **AI provider checks are inconsistent.** `POST /ai/directions` checks the
   provider configuration before queueing, but a misconfigured provider throws a
   plain error, so the caller gets a generic 500. `POST /ai/artwork` checks
   nothing up front, so the job fails with a 500.

7. **Races that hit unique constraints become 500s.**
   - Two simultaneous factory sign-ups with the same GSTIN: the existence check is
     not locked, so the second insert fails.
   - Two simultaneous sample requests for one quote: no lock either.

   *Python:* port as-is (a unique-violation error becomes a 500). Consider a 409
   later.

8. **Request bodies are limited to about 100 KB** (Express default, never raised).
   A design version with Replicate artwork embedded as base64 data URIs will
   exceed it. The editor doesn't save to the API yet, so nobody has hit it.
   *Python:* FastAPI has no built-in body limit; choose one deliberately
   (configurable) and tell Daksh. Do not silently copy 100 KB.

9. **Oversized bodies and bad charsets are reported to Sentry as 500s.**
   (Corrected in prompt 1: this note first said invalid JSON. Checked against the
   NestJS 11 source: invalid JSON becomes a normal 400 and is not reported.) The
   Sentry filter treats any error that is not a NestJS exception as status 500.
   Express's 413 "request entity too large" and 415 "unsupported charset" are not
   NestJS exceptions, so Sentry records a server error while the client gets the
   4xx. *Python:* reports only responses that really are 5xx.

10. **Dev-headers mode fixes a user's role and org the first time they're seen.**
    Later `x-role` headers are ignored; a different `x-org-id` gets 403. Tests that
    switch roles must use a different `x-user-id` per role.

11. **Viewers can post comments.** `POST /designs/:id/comments` has no role check.
    Probably intended (reviewers comment); confirm with Daksh.

12. **`GET /designs/:id/diff` without `from` or `to` answers 404 "design version
    not found"** instead of 400.

13. **Factory registration numbers are visible to every member.** `GET /factories`
    and `POST /match` return verified factories' full records, including `gstin`
    and `udyamReg`, to any signed-in user of any org.

14. **An export's file is uploaded to S3 before the credits are spent.** If the
    spend is then refused, the uploaded object is left with no `Export` row. The TS
    code says so in a comment; keep the order (the alternative is a paid export
    with no file).

15. **Razorpay's event id header is not covered by the signature.** This is handled
    by the unique `(provider, paymentRef)` key, so a replay under a new event id
    still can't pay twice. The Python version must keep that second unique key.

## Known domain bugs to carry over unchanged (from the code review)

- **EPR classifier** (`packages/rules/src/india-food.ts:39`): the substring regex
  `/pe|pp|pet|…/` matches "paper", so any substrate name containing "paper" is
  classed as flexible plastic. "PET bottle" and "HDPE jar" come out as flexible,
  not rigid.
- **FSSAI** (`india-food.ts:23-25`): missing nutrition panel and missing allergen
  declaration are `WARN`, so they don't block approval.
- **STE dieline** (engine, later): four tuck lids instead of two, and no tuck
  tongues on any tuck template. Since the engine port, the geometry lives in
  both `packages/dielines` and `app/engine/dielines`: fix both together
  ("The dieline engine in Python", "Changing a template").

## Things CONTRACT.md could not confirm from the code alone

- ~~The exact response body for invalid JSON and for oversized bodies.~~ Settled
  in prompt 1 from the NestJS 11 and body-parser 2 source: 400 shape A and 413
  shape B. Prompt 11 should still compare them against the running TS API.
- The exact zod wording for each validation issue. The frontend doesn't show it,
  so it isn't a parity requirement.

## Prompt 1: skeleton, error handling, request bodies

### How TypeScript ideas map to the Python code

- **NestJS exceptions → three Python classes** (`app/errors.py`).
  - `HttpError` is shape A. It only accepts the six statuses the TS API ever
    raises in shape A, so a typo such as `HttpError(402, ...)` fails loudly.
    402, 501, 502 and 503 are always shape B: use `PlainHttpError`.
  - `PlainHttpError` is shape B.
  - `BodyHttpError` is shape C.
  - Never raise FastAPI's `HTTPException`: its body is `{"detail": ...}`.
- **The zod validation pipe → Pydantic models + one handler.** Routes declare
  their body as a normal FastAPI parameter (`body: ProjectIn`) whose model extends
  `app.schema.ApiModel` (camelCase JSON, unknown fields dropped). The handler in
  `errors.py` turns FastAPI's 422 into the TS 400 `validation failed` body.
- **Guard → pipe → handler order.** In NestJS, authentication (a guard) runs
  before body validation (a pipe). In FastAPI, dependencies run before the body is
  validated, so declaring authentication as a dependency (prompt 6) gives the
  same order: 401 before 400. Role checks such as "Viewers have read-only access"
  must stay inside the route function, after validation, as in the TS code.
- **Express middleware → `ExpressCompatMiddleware`** (`app/middleware.py`). It
  reads the JSON body before routing, the way Express does, and keeps the raw
  bytes in `request.state.raw_body` for webhook signatures (prompt 9).
- **Dates:** use the `Timestamp` type from `app/schema.py` for every datetime in
  a response. FastAPI's default output has microseconds and no `Z`. A plain dict
  containing a `datetime` will come out in the wrong format.

### Differences from the TS API (deliberate, or not worth copying)

1. **Form-encoded bodies.** NestJS also parses `application/x-www-form-urlencoded`
   bodies (nested `a[b]=c` syntax included). Python ignores them and the route
   sees `{}`. The web app only sends JSON.
2. **Compressed request bodies.** Express inflates gzip/deflate/br bodies. Python
   answers 415 `unsupported content encoding "gzip"`. No client compresses
   request bodies.
3. **Case-insensitive URLs.** Express matches `/HEALTH` to `/health`; FastAPI
   does not (404). One trailing slash is accepted, as in Express.
4. **HEAD requests.** Express answers HEAD for every GET route; Python answers
   404 "Cannot HEAD /x". Add it if a load balancer ever health-checks with HEAD.
5. **Bad percent-encoding in a URL** (`/designs/%FF`). Express answers 400
   "Failed to decode param". Python decodes it to a replacement character, and
   the route then reports the item as not found (404).
6. **JSON parser messages** differ in wording (Python's `json` vs V8's
   `JSON.parse`). Status and shape match. Python's parser also stops at about
   10,000 levels of nesting and answers 400 beyond that; a 100 KB body can nest
   about 51,000 levels.
7. **Pydantic converts some values that zod rejects:** the string `"5"` becomes
   5, `"true"` becomes True, 1 becomes True. Zod refuses all three. Prompts 3–4
   should define JS-like field types (for example strict booleans and numbers
   that refuse strings) in `app/schema.py` and test them.
8. **NaN in responses.** JavaScript writes NaN or Infinity as `null` in JSON;
   Starlette refuses them and the request fails with 500. Domain code that can
   produce NaN must handle it before responding.
9. **`/docs` and `/openapi.json`** exist when NODE_ENV is not `production`
   (FastAPI's interactive docs). The TS API has neither.
10. **Response headers.** Express also sends `ETag` and `X-Powered-By: Express`
    headers; Python sends neither. No client reads them.
11. **Settings are read once at startup**, not on every request as the TS code
    does with `process.env`. An empty variable counts as unset. A non-numeric
    value for a numeric setting (`PORT=abc`) stops the API at startup; the TS API
    would quietly use NaN.
12. **New setting `JSON_BODY_LIMIT_BYTES`** (default 102400, Express's "100kb").
    The default copies today's limit on purpose, so nothing changes during the
    switch. Raising it is a product decision: the editor will need more once it
    saves designs with embedded AI artwork (prompt 0, note 8). Tell Daksh when it
    changes.
13. **Sentry** is not initialised yet (prompt 10 ports `sentry.ts`). The error
    handlers already call `sentry_sdk.capture_exception` for 5xx; that does
    nothing until Sentry is initialised.

### Library problems found

- **FastAPI 0.165.1 + opentelemetry-api 1.46.0 crash every request** with
  `TypeError: get_logger() takes 1 positional argument...`. FastAPI depends on
  opentelemetry-api with no upper version limit, and 1.46 moved the module FastAPI
  inspects, so FastAPI wrongly concludes OpenTelemetry is configured.
  `create_app` turns FastAPI's telemetry off (`telemetry={...: False}`); we use
  Sentry, not OpenTelemetry. Remove the matching warning filter in
  `pyproject.toml` once FastAPI is updated.
- **astral-sh/setup-uv has no `v10` tag**, only exact versions, so CI pins
  `v10.4.2`.

### For prompt 2 (database)

`app/db/engine.py` translates Prisma-style DATABASE_URL options so `/health` can
connect:
- `schema` → `search_path`;
- `sslmode` → `ssl`;
- `connect_timeout`;
- `pgbouncer=true` → asyncpg's and SQLAlchemy's prepared-statement caches turned off;
- Prisma pool options are dropped. (Since changed: `connection_limit` and
  `pool_timeout` now size the pool; see "Deploy fixes after prompt 12" at the end.)

None of this has been tried against Supabase's pooler. SQLAlchemy's docs say
transaction-mode pgbouncer may also need unique prepared-statement names
(`prepared_statement_name_func`). Prompt 2 must test with the real pooler URL.
*(Prompt 2 added the unique names; the real pooler is still untested. See
"Supabase's pooler" below.)*

## Prompt 2: database models and migrations

### How Prisma ideas map to the Python code

| Prisma (apps/api/prisma/schema.prisma) | Python (app/db/) |
|---|---|
| `model Org { ... }` | `class Org(Base)` in `models.py`, table name `"Org"` |
| field `planCode` | attribute `plan_code`, column `"planCode"`: `mapped_column("planCode", ...)` |
| `@default(cuid())` | `default=cuid` (`ids.py`). Prisma generates ids in the app, not the database, so Python must too. Same format (`c` + 24 base-36 characters), own code: no new dependency. Nothing reads meaning out of ids. |
| `@default(now())` | `default=utc_now_ms` (Python, UTC, cut to milliseconds). The database default `CURRENT_TIMESTAMP` stays on the table for parity but is never relied on (see below). |
| `@updatedAt` | `default=utc_now_ms, onupdate=utc_now_ms`. Like Prisma, set by the app on every update; the column has no database default. |
| `@unique`, `@@unique([a, b])` | `Index("Table_a_b_key", ..., unique=True)`. Prisma creates unique *indexes*, not unique constraints, and the names must match. |
| `@@index([a])` | `Index("Table_a_idx", ...)` |
| relation fields (`org Org @relation(...)`) | `relationship(..., lazy="raise")`. Prisma's `include: {...}` becomes `options(selectinload(...))`. Touching an unloaded relation raises instead of quietly running a query, which async code cannot do. |
| `Json` / `Json?` | `JSONB`. Python `None` is stored as SQL NULL (`none_as_null=True`). To store the JSON value `null`, write `sqlalchemy.JSON.NULL`. |
| `String[]` | `ARRAY(Text)`, default `[]`. |
| `Float` / `Int` / `Boolean` / `DateTime` | `float` / `int` / `bool` / naive `datetime` in UTC |
| a returned Prisma row | `row.to_row()`: Prisma's field names and order, dates as `"…Z"` strings |
| `prisma.$transaction(async tx => ...)` | `async with session.begin(): ...` (`session.py` gives each request a session) |
| `prisma migrate deploy` | `python -m app.db.migrate` (`migrate.py`) |

### How the migrations work, and who owns the schema

- **One Alembic revision per Prisma migration.** The revision id is the Prisma
  migration's folder name, and it runs a byte-for-byte copy of Prisma's own
  `migration.sql` (`app/db/migrations/prisma_sql/`). A database Alembic builds is
  therefore identical to one Prisma builds; a test compares them in Postgres's
  own catalog.
- **Why not one "baseline" revision?** The prompt asked for a baseline. Mirroring
  each Prisma migration does the same job and also handles a database that is one
  Prisma migration behind: it is stamped at the last Prisma migration it has, and
  Alembic applies the rest.
- **Stamping.** `python -m app.db.migrate` reads Prisma's history table
  (`_prisma_migrations`). If Prisma already applied migrations, it records the
  same point in Alembic's table (`alembic_version`) without touching any table,
  then applies anything newer. It refuses, rather than guessing, when a Prisma
  migration failed half-way, when Prisma applied a migration with no Alembic
  copy, or when tables exist with no history at all.
- **Prisma stays the schema owner until the switch-over (prompt 12 decides when
  that ends).** While both APIs share the database, a schema change is made as
  before: a Prisma migration in `apps/api`. Then, in `backend/`:
  1. copy its `migration.sql` to `app/db/migrations/prisma_sql/<name>.sql`;
  2. copy `versions/20261204120000_payments_storage.py` to `versions/<name>.py`,
     set `revision`/`down_revision` and write its `downgrade()`;
  3. add `<name>` to `PRISMA_MIRRORED` in `app/db/migrate.py`;
  4. change `models.py` until `uv run pytest` passes.
  `test_every_prisma_migration_is_copied_byte_for_byte` fails until steps 1–3 are done.
- **A database Alembic created has no `_prisma_migrations` table**, so
  `prisma migrate deploy` must never be pointed at it: Prisma would try to run
  `init` again and fail on "relation already exists". Production stays
  Prisma-built during the switch, and the Python side only stamps it.
- Run migrations as their own command before starting the API, never from inside
  the running app: `migrate()` and Alembic's commands start their own event loop
  (the tests call them through `asyncio.to_thread` for that reason).

### Oddities in the existing schema (kept as-is)

1. **Timestamp defaults use the database's time zone.** The columns are
   `TIMESTAMP(3)` without a time zone and hold UTC, but their default
   `CURRENT_TIMESTAMP` gives the database session's local time. On Supabase (UTC)
   this makes no difference; on a Postgres set to another zone (the one used
   while writing this was Asia/Kolkata), any row inserted by raw SQL that relies
   on the default gets a local time. The Python models always fill timestamps
   themselves, in UTC. Not checked: whether Prisma 6 fills `createdAt` itself or
   relies on the default (`node_modules` was not installed). It makes no
   difference on Supabase.
2. **`Design.updatedAt` has no database default.** Raw SQL inserts into
   `"Design"` must set it.
3. **Only five foreign keys exist** (User→Org, Project→Org, Design→Project,
   DesignVersion→Design, Quote→Rfq). Every other id column (`Comment.designId`,
   `Rfq.designId`, `Quote.factoryId`, `ProductionOrder.quoteId`, ...) is plain
   text, so rows can point at things that do not exist.
4. **`LedgerEntry`, `AuditEvent`, `ApprovalEvent` and `WebhookEvent` use `seq` (a
   SERIAL) as the primary key.** `LedgerEntry` also has an `id` (a cuid) that is
   unique but not the key.
5. **List columns (`TEXT[]`) allow NULL** in the database, although Prisma always
   writes a list. Rows written by other tools could hold NULL; the models read
   that back as `None`.
6. **Column positions differ from schema.prisma** for `Org.subscriptionProvider`,
   `Org.subscriptionRef` and `Export.storageKey`: the second migration appended
   them after `createdAt`. The models follow schema.prisma's order, which is also
   the key order of Prisma's JSON (and so of `to_row()`). Position never affects
   queries. Tables built from the models (tests only) put them in schema.prisma's
   order; the catalog comparison ignores position.
7. **`json()` in apps/api/src/common.ts** (`JSON.parse(JSON.stringify(v))`) is how
   the TS API writes JSON columns. *(Measured in prompt 3 with Prisma 6.19.3; the
   guess first written here was wrong.)*
   - `json(null)` is accepted: Prisma stores the JSON value `null`, **not** SQL
     NULL. So `POST /projects` with `"brief": null` returns 200 and the row has
     `brief = 'null'::jsonb` (`brief IS NULL` is false). The Python port must
     write `sqlalchemy.JSON.NULL` there; plain `None` would store SQL NULL.
   - `json(undefined)` throws a SyntaxError (`"undefined" is not valid JSON`).
     `POST /projects` never reaches it, but other callers (the webhook `detail`,
     prompt 9) might: that would be a 500.

### Supabase's pooler

- A URL on port 6543 (Supabase's transaction pooler), or with Prisma's
  `pgbouncer=true`, now gets: asyncpg's statement cache off, SQLAlchemy's
  statement cache off, and a unique name for every prepared statement. This is
  the setup SQLAlchemy's documentation gives for PgBouncer in transaction mode.
- **Not tested against a real pooler.** PgBouncer is not installed on this
  machine and Docker is not available. A test checks that these settings work on
  a direct connection. `test_real_supabase_pooler` runs 100 queries through the
  real pooler when `TEST_POOLER_DATABASE_URL` is set; it is read-only, so it is
  safe to point at production. Run it before the switch-over.
- **`?schema=` on a pooler URL may be refused.** It becomes a `search_path`
  startup setting; PgBouncer rejects startup settings it is not configured to
  ignore, and Supavisor (Supabase's pooler) is unverified. The production
  `DATABASE_URL` is not in the repository; ask Daksh what it looks like.
- Migrations are safest over the direct connection (port 5432). Stamping a
  Prisma-built database only creates `alembic_version` and inserts one row.

### Library notes

- **Alembic autogenerate does not see every difference.** Deliberately breaking
  the models showed it reports changed precision, nullability, defaults, types,
  foreign-key actions and indexes, but **not** `TEXT[]` changed to `TEXT`. So
  `tests/test_db_schema.py` also compares tables built from the models with
  tables built by Prisma's SQL, column by column and constraint by constraint, in
  Postgres's own catalog.
- In `__table_args__`, `Index("name", "orgId")` takes **database** column names,
  not Python attribute names.
- With `mapped_column("planCode", ...)`, the column's `.key` is `"planCode"`, not
  the attribute name; `to_row()` asks the mapper for the attribute instead.
- asyncpg runs one statement per call when parameters are involved, so the
  migrations split Prisma's SQL at each `;` ending a line. Safe for Prisma's
  generated DDL; a test checks the statement counts (44 and 5).
- `alembic init` writes an `alembic.ini` into the current folder; the one here
  was written by hand.

### Differences from the prompt

- `docker compose up -d db` was not possible (no Docker on this machine). The
  tests ran against a local Postgres 18. CI runs them on Postgres 16.
- Each database test works in its own throwaway Postgres *schema* instead of its
  own database, so the tests need no permission to create databases.

## Prompt 3: shared types and the version hash

`packages/shared` is ported to `app/domain/shared/`, one Python module per TS
file, plus `js.py` for the JavaScript behaviour the code depends on.

### How TypeScript ideas map to the Python code

| TypeScript | Python | Why it is not the obvious Python |
|---|---|---|
| `canonicalHash(v)` = `fnv1a(JSON.stringify(v))` | `canonical_hash(v)` in `hash.py` | see "The version hash" below |
| `JSON.stringify(v)` | `js_stringify(v)` in `js.py` | `json.dumps` writes `45.0` as `45.0`, NaN as `NaN`, and ignores JavaScript's key order |
| `String(n)`, `"text " + n` | `js_number_to_string(n)` | `str(45.0)` is `"45.0"`, `str(1e16)` is `"1e+16"`; JavaScript prints `"45"` and `"10000000000000000"` |
| `JSON.parse(JSON.stringify(x))` (deep copy) | `js_clone(x)` | also turns `45.0` into `45` and `-0.0` into `0`, as JavaScript does |
| `s.length` | `js_length(s)` | JavaScript counts UTF-16 units: an emoji is 2 |
| `Math.round(x)` | `js_math_round(x)` | Python's `round(2.5)` is 2; `Math.round(2.5)` is 3 |
| `throw new Error(msg)` | `raise DomainError(msg)` | one class, so prompt 6's `invalid()`/`transition()` can turn it into 422/409 with the same message |
| `interface DesignDocument`, `Brief`, ... | Pydantic models with camelCase aliases | numbers use `JsNumber` (int or float, never bool), so `90` stays `90` instead of becoming `90.0` |
| two `interface Brief` declarations | one `Brief` model | TypeScript merges same-named interfaces ("declaration merging") |
| `doc.materials.gsm = 400` | `doc["materials"]["gsm"] = 400` | design documents are dicts, not models (below) |
| `key in obj` | `key in obj` **or** an inherited name | JavaScript objects inherit `constructor`, `toString`, ... |

### The version hash: what it depends on

`canonicalHash` is not canonical. It hashes `JSON.stringify` output, which keeps
keys in the order they were added; nothing is sorted. The same document with its
keys in another order gets a different hash (`test_key_order_changes_the_hash`).
FNV-1a then runs over UTF-16 units, not bytes.

So the Python side must build documents with keys in exactly the order the TS
side had them. That order comes from three places:

1. **New designs** (`createDesign`): `create_design_document` writes keys in the
   TS order.
2. **Documents read back from the database** (`saveVersion`, `reorder` load the
   head version, change it and hash it again). Postgres's jsonb stores object keys
   shortest first, then by bytes, and prints them in that order. **Measured:**
   Prisma 6.19.3 passes that order through to JavaScript unchanged, and JavaScript
   then moves integer-like keys (`"2"`, `"10"`) to the front, as it does for every
   object. Python's asyncpg + `json.loads` gives the same jsonb order, and
   `js_stringify` moves integer-like keys first. A test stores a document in
   Postgres, reads it back and checks the hash against the TS result.
3. **Parts of a request copied into a document** (`panels`, `params`, `materials`
   in `POST /designs/:id/versions`). **Measured** with zod 3.25.76: `z.object`
   returns keys in *schema* order and drops unknown keys; `z.record` keeps the
   input order (integer-like keys first). Prompt 7 must build these parts the
   same way: Pydantic models with fields declared in zod's order, dumped by
   alias, and records passed through as received.

Therefore documents travel as plain dicts. A Pydantic model dump would reorder
the keys and change the hash; `js_stringify` refuses models to prevent that.

### Numbers

JavaScript has one number type (a 64-bit float) and prints it its own way.
`js_number_to_string` follows the ECMAScript rules and is tested against 1,600+
doubles printed by Node: special values, random bit patterns and short decimals.
Python ints beyond 2**53 are rounded to a float first, as JavaScript would read
them.

**For prompt 7 and later:** the same difference shows in API *responses*.
FastAPI writes a float `45.0` as `45.0` where Express writes `45`. Browsers read
both as the same number, so that is harmless. But Python writes NaN and Infinity
as `NaN`/`Infinity`, which is not valid JSON and breaks `JSON.parse` in the
browser, while Express writes `null`. Either make sure no route returns them, or
render responses with `js_stringify`. Not changed here.

### Oddities kept as-is

1. **The hash depends on key order** (above). Two versions with the same content
   can get different hashes depending on whether the document was just created or
   read back from the database. Harmless: hashes only link versions together.
2. **The hash is 32 bits.** Two different versions of one design can collide (a
   50% chance somewhere around 77,000 versions of one design). A collision hits
   the `(designId, versionHash)` unique key: a 500 in both APIs.
3. **`ean13Checksum` reads JavaScript whitespace as the digit 0** (space, tab,
   no-break space, ideographic space, ...), because `Number(" ")` is 0. In practice
   only `isValidEan13` calls it, after a check that allows digits only, so it
   cannot happen through the API.
4. **`validateBarcodeSpec` throws for a UPC-A value that is not 12 digits**
   ("UPC-A must be 12 digits") instead of reporting it. Callers (rules, prompt 4c;
   preflight) must let it propagate the way the TS code does.
5. **Any `symbology` string is accepted** (the API's zod schema says
   `z.string()`); symbologies other than EAN13, UPCA and QR are not checked.
6. **The validator never reports inherited property names as unexpected**
   (`constructor`, `toString`, `__proto__`, `valueOf`, ...). A brief with
   `"constructor": 1` passes `additionalProperties: false`.
7. **String bounds count UTF-16 units:** a product name of 61 emoji (122 units)
   fails `maxLength: 120`.
8. **`detectBriefConflicts` treats `"fillVolumeMl": null` as present** and
   compares it as 0 (web app only).

### Fixtures from the TypeScript code

- `tools/dump_shared_fixtures.mjs` runs `packages/shared` directly (Node 22.18+
  understands `.ts` files; no `npm install` needed) and writes
  `tests/fixtures/shared_*.json`. Inputs are stored as JSON *text*, which each
  side parses itself, as happens with request bodies and database rows.
- Re-run it after any change to `packages/shared`:
  `node backend/tools/dump_shared_fixtures.mjs`.
  `tests/test_shared_fixtures.py` re-runs it and fails if the committed files
  are out of date. It is skipped when Node is older than 22.18, which may be the
  case on CI's runner.
- The Prisma and zod measurements above used Prisma 6.19.3 and zod 3.25.76 (the
  versions in pnpm-lock.yaml) installed in a scratch folder, against the local
  Postgres. Nothing from them is committed.

### Performance

`canonical_hash` takes about 110 ms per megabyte of document text in pure Python
(Node: about 1 ms). Documents with large inline SVGs make saves slower. If that
matters, `fnv1a` is the one function to move into a small compiled extension.

## Prompt 4a: collab

`packages/collab` is ported to `app/domain/collab/`, one Python module per TS
file (`analytics`, `billing`, `color`, `comments`, `reorder`), plus `_js.py`
for the JavaScript behaviour only collab needs (the helpers several packages
need moved to `app/domain/shared/js.py` at the merge; see "Merging 4a, 4b, 4c and 5"). Pure
functions: no database, no HTTP. `color` is ported too although no API route
uses it (only the CLI demo), so the whole package is available.

### How TypeScript ideas map to the Python code

| TypeScript | Python | Why it is not the obvious Python |
|---|---|---|
| `interface Plan`, `LedgerEntry`, `Comment`, `DocDiff`, ... | `TypedDict`s with the TS (camelCase) field names; the values are plain dicts | Most of these are returned as JSON as they are (`GET /plans`, `GET /designs/:id/diff`, ...), so keys must come in the TS order and an optional field must be *absent*, not null. A dict does both; a Pydantic model would be a second copy of every value. TypedDicts check nothing at run time; the routes' request models (prompts 7–9) validate input. |
| `refId?: string`, `note?: string` | `NotRequired[...]`: the key is left out | JavaScript has `undefined` and `null`; Python has only None. Here a missing key is `undefined` (JSON.stringify and Prisma both skip it) and None is `null`. |
| `anchor.x === undefined` | `"x" not in anchor` | An anchor with `"x": None` passes, as `null !== undefined` in JavaScript. |
| `PLANS[code]`, `CREDIT_PACKS[code]`, `CAN_APPROVE[role]` | `js_get(table, key)` | Every JavaScript object also "has" `constructor`, `toString`, `__proto__`, ... (oddity 1). `js_get` returns the own entry, an `InheritedValue` stand-in for those names, or None. |
| `throw new Error(msg)` | `raise DomainError(msg)` | As in prompt 3; the table below gives the status each one becomes. |
| `"have " + bal`, `"paid " + amountPaise` | `js_number_to_string(...)` | `str(45.0)` is "45.0" and `str(nan)` is "nan"; JavaScript prints "45" and "NaN". |
| `"for " + pack.code` (code may be undefined) | `js_string(pack.get("code", UNDEFINED))` | String(undefined) is "undefined", String(null) is "null". |
| `body.trim()` | `js_trim(body)` | `str.strip()` also removes U+001C–U+001F and U+0085, and keeps U+FEFF; JavaScript does the opposite. A body of "\x1c" is a valid comment in TS. Checked for all 65,536 UTF-16 units. |
| `a !== b` in diff and reorder | `js_strict_equals(a, b)` | Python says `True == 1`; JavaScript says `true !== 1`. Objects are equal only if identical. 90 and 90.0 are equal in both. |
| `Object.keys(a.params)` | `js_keys(a_params)` (shared) | Integer-like keys ("2", "10") come first in JavaScript. Matters for documents read back from Postgres. |
| `arr.find(x => x.id === id)` | `_find(...)` | Same "first match wins" when ids repeat. |
| `[...new Set(hits)]` | `list(dict.fromkeys(hits))` | Keeps first-seen order, like a Set. |
| `Math.round(x) / 10` returned as JSON | `js_json_number(js_math_round(x) / 10)` | Math.round rounds halves up (6.25% → 6.3; Python's round gives 6.2). `js_json_number` turns a whole float into an int so FastAPI writes `80` like Express, not `80.0`. Used for `pct`, `commission_inr` and the colour values. |
| `Math.max(a, b)`, `Math.min(a, b)` | `js_math_max`, `js_math_min` | Python's `max(0, nan)` is 0; `Math.max(0, NaN)` is NaN. |
| `{ ...base, mentions, status }` | `{**base, "mentions": ..., "status": "open"}` | Same meaning: a shallow copy; a key already in `base` keeps its position and gets the new value. |
| `/@[a-zA-Z0-9_-]+/g` with `match` | `re.findall(r"@[a-zA-Z0-9_-]+", ...)` | Identical (ASCII-only class). |
| `currency.toUpperCase()` | `currency.upper()` | Both use Unicode's full case mapping; the fixture checks "inr", "Inr", "ınr" (dotless i: accepted), "İNR" and fullwidth "ｉｎｒ" (refused). |
| Arithmetic (`price * qty * pct`, the luminance sum) | The same expression in the same order | Both languages use 64-bit floats, so the same order gives the same result; checked on about 1,000 generated inputs. |

**Scope of "bugs included".** Behaviour is reproduced for every value that can
reach a function at run time: request bodies, webhook payloads and database
rows (the TS code only casts these with `as`). Values the TypeScript compiler
itself rejects at a call site in apps/api (for example
`spendCredits(..., "purchase", ...)`, or a design text element without `text`)
are not emulated: Python raises KeyError or TypeError there instead of
computing with `undefined` or NaN.

### What each error becomes in the API (for prompts 6–9)

| Function | Message | TS caller | Status |
|---|---|---|---|
| `spend_credits` | `insufficient credits: have <bal>, need <cost> for <reason>` | `common.ts` `spend()` catches it | 402 shape B |
| `grant_credits` | `grant must be positive` | `common.ts` `grant()` via `invalid()` | 422 shape A (unreachable: every caller passes a positive amount) |
| `commission_inr` | `commission pct outside 0-20 guardrail` | marketplace award, no wrapper | would be 500; unreachable (pct is always the default 5) |
| `checkout_item` | `choose exactly one of packCode or planCode`, `unknown credit pack: <code>`, `not a paid plan: <code>` | `POST /billing/checkout` via `invalid()` | 422 shape A |
| `apply_payment` | `credit packs are sold in INR, got <currency>`, `paid <n> paise for <code>, price is <price>`, plus the `checkout_item` messages | webhook route catches it | **200**, recorded as `rejected`: `{received, eventId, outcome: "rejected", reason: <message>}` |
| `post_comment` | `comment body required`, `2D pin needs panelId + position`, `3D anchor needs a point` | `invalid()` | 422 shape A |
| `resolve_comment` | `already resolved` | `transition()` | 409 shape A |
| `record_approval` | `Viewers cannot approve designs` | caught, `HttpException(msg, 403)` | 403 shape B |
| `reorder_from_snapshot` | `version hash mismatch: pinned <pin> but snapshot is <hash>` | `transition()` | 409 shape A |

`jobs.controller.ts` `canPay()` builds the same "insufficient credits" text
itself (from `balance()`, not through collab). Build it with
`js_number_to_string` too, so both 402s read the same.

### Signatures the routes will call

```python
PLANS: dict[str, Plan]               # GET /plans, GET /billing (PLANS.get(code)), project limit, export watermark
COST_PER_ACTION: dict[str, int]      # GET /plans, GET /billing, canPay()
CREDIT_PACKS: dict[str, CreditPack]  # GET /billing: list(CREDIT_PACKS.values())
balance_of(entries, org_id) -> int
spend_credits(entries, org_id, reason, ref_id, next_id) -> list[LedgerEntry]   # the API takes [-1]
grant_credits(entries, org_id, reason, amount, next_id, ref_id=None) -> list[LedgerEntry]
commission_inr(unit_price_inr, qty, pct=5) -> int | float
checkout_item(pack_code=None, plan_code=None) -> {"kind": "pack", "pack": ...} | {"kind": "plan", "plan": ...}
apply_payment(org={"planCode", "subscriptionRef"}, ev=PaymentEvent) -> BillingEffect
conversion_rates(counts) -> [{"stage", "pct"}] * 5
diff_documents(a_doc, b_doc) -> DocDiff
reorder_from_snapshot(snapshot_doc, {"pinnedVersionHash": ...}) -> the new document (dict)
post_comment({"id", "designVersionHash", "authorId", "body", "anchor", "createdAtIso"}) -> Comment
resolve_comment(comment, user_id) -> Comment
record_approval(trail, event) -> list[ApprovalEvent]   # the API calls record_approval([], ev) for the role check only
latest_decision(trail, version_hash) -> str | None
```

Do not modify `PLANS`, `CREDIT_PACKS` or `COST_PER_ACTION`; they are shared
plain dicts. Pass None where the TS code passes `undefined` (a request field
that was not sent). Pass the comment anchor with only the keys the request had
(`model_dump(exclude_unset=True)`), because the check is `"x" not in anchor`.

**Key order of returned objects** (all as in the TS source):
- plan: `code, name, monthlyInr, monthlyCredits, maxProjects, seats, whiteLabel,
  watermarkExports`; `PLANS`: `FREE, PRO, BUSINESS`; `COST_PER_ACTION`:
  `generation, render, export`; credit pack: `code, name, credits, inr`
  (`CREDITS_100`, then `CREDITS_500`).
- ledger entry: `id, orgId, reason, debit, credit, balanceAfter, refId` (`refId`
  always present after a spend, only when non-empty after a grant).
- billing effect: `planCode, subscriptionRef`, then `grant {reason, amount, refId}`
  or `ignored`.
- conversion rates: five `{stage, pct}`, in funnel order.
- diff: `materialChanged, paramsChanged, textChanges [{panelId, textId, field, from, to}]`.
- comment: the input's keys in their order, then `mentions, status`.
- reorder: the snapshot's keys in their order (prompt 3: the hash depends on it).

### Oddities kept as-is

1. **Names every JavaScript object inherits count as existing packs and plans.**
   In JavaScript, `CREDIT_PACKS["constructor"]` is the `Object` function, which
   is truthy, so `checkoutItem("constructor")` does not throw. The same goes for
   `toString`, `valueOf`, `hasOwnProperty`, `__proto__` and the other
   Object.prototype names (the fixture lists all twelve). Any field read off it
   is `undefined`, except `.name` (`"Object"`, `"toString"`, ...).
   - So in TS, `POST /billing/checkout` with `{"provider": "stripe", "packCode":
     "constructor"}` reaches the gateway: 501 if it is not configured; otherwise
     Stripe gets `unit_amount=NaN`, product name `PackForge Object` and metadata
     `packCode=undefined`, and refuses (502). Razorpay gets `"amount": null`
     (502), or for a plan, 501 `Razorpay plan for undefined
     (RAZORPAY_PLAN_undefined) is not configured; no payment was started`.
   - In Python, `checkout_item` returns an `InheritedValue`: a dict that holds
     only `name`; every other field is missing, i.e. undefined. **Prompt 9**
     must reproduce the rest: `undefined * 100` is NaN, `String(NaN)` is "NaN",
     `String(undefined)` is "undefined", JSON.stringify writes NaN as `null` and
     drops undefined fields, and URLSearchParams writes undefined as "undefined".
   - A signed webhook naming such a pack is rejected with
     `paid 49900 paise for undefined, price is NaN`. One naming such a plan gives
     an effect without `planCode` and a grant without `amount`; TS then computes
     a NaN balance, Prisma refuses the ledger insert and the webhook answers 500
     (rolled back). The Python route will fail on the missing key: also 500,
     also rolled back. Our own checkout never produces such metadata.
   - `record_approval` would let a role named `constructor` approve. Roles come
     from `authenticate()` and are always Owner, Editor or Viewer.
2. **An empty `packCode` or `planCode` in a webhook event** gets the checkout
   message `choose exactly one of packCode or planCode`, not `unknown credit
   pack: `. (`payments.ts` turns a missing value into `""`.)
3. **Any event kind other than `credit_pack` and `plan_paid` is handled as
   `plan_ended`.** The webhook parsers only produce the three kinds.
4. **The currency check upper-cases first**: `inr`, `Inr` and `ınr` (Turkish
   dotless i) all count as INR; `INR ` (trailing space) does not.
5. **The amount must equal the price as a number**: `49900.0` equals `49900`. A
   missing amount (NaN from `num()`) is rejected with `paid NaN paise ...`.
6. **A `plan_ended` for another subscription is "ignored" even on a FREE org**
   (its `subscriptionRef` is null, which never equals the event's string).
7. **Ledger details.** `balance_of` takes the last entry *in list order*, not by
   `seq` (the API passes one row, so it makes no difference). A spend always
   stores `refId`, even `""`; a grant drops an empty `refId`. `grant_credits`
   accepts fractional amounts (0.5); the admin route only allows integers and
   the column is an Int.
8. **Commission** is rounded to the paisa with Math.round: halves round up
   (`commission_inr(0.5, 1, 1)` is 0.01) and -0.5 rounds to 0. The guardrail
   can't fire through the API (pct is always the default 5). Huge values become
   Infinity in both languages.
9. **Comments.** A 2D pin needs `panelId` and `x`, but `y` is never checked. An
   empty `point3d` list would pass (arrays are truthy), but the request schema
   requires three numbers. Mentions are ASCII only (`@josé` mentions `jos`) and
   are not checked against real users. `resolve_comment` ignores who resolved
   the comment and resolves any status other than exactly `"resolved"`.
10. **Approvals.** Any role other than Owner and Editor gets the message
    "Viewers cannot approve designs".
11. **Diff.** Params that only the newer document has are not reported;
    graphics, finishes and a text's role, font, size and colour are not
    compared; only `substrate` and `gsm` count for `materialChanged`. Panels and
    texts are matched by id, first match wins. A text moved to another panel
    shows as `deleted` plus `added`. A panel without texts produces nothing.
12. **Reorder's hash check practically never fails through the API.** The route
    loads the snapshot *by* the pinned hash, so a wrong pin is a 404 (`design
    version not found`) first. The 409 needs a stored document whose own
    `versionHash` field differs from its row's `versionHash` column. `qty` and
    `note` are not used by `reorder_from_snapshot` (the route audits `qty`).
13. **Funnel percentages can exceed 100** (several quotes per RFQ, several
    exports per design), and a stage after an empty one is 0, not null.

### Fixtures from the TypeScript code

- `tools/dump_collab_fixtures.mjs` runs `packages/collab` (and, through it,
  `packages/shared`) under Node and writes `tests/fixtures/collab_*.json`:
  - `collab_js.json`: the Object.prototype names, every UTF-16 unit `trim()`
    removes, `String()`, `===`, `Math.max`/`Math.min`, JSON.stringify of numbers;
  - `collab_billing.json`: the constants (JSON text, so key order is checked),
    a 21-step ledger run over three orgs, spends from a single row, 321
    commissions (300 generated), 40 checkout cases (every inherited name
    included) and 42 payment events;
  - `collab_comments.json`: 22 mention bodies, 31 comment/anchor cases
    (whitespace characters included), resolve, approvals for every role and
    inherited name, latest decision;
  - `collab_reorder.json`: reorder of created and database-ordered (jsonb)
    snapshots, and 144 diffs (24 written by hand, 120 generated);
  - `collab_analytics.json` (307 funnels) and `collab_color.json` (about 480
    colour cases); most are generated.
- Generated inputs use a fixed-seed generator, so the files are reproducible.
  Results are stored as JSON.stringify text and compared with `js_stringify`
  and, for values that reach responses, with `json.dumps` too.
- Re-run after any change to `packages/collab` or `packages/shared`:
  `node backend/tools/dump_collab_fixtures.mjs`. `tests/test_collab_fixtures.py`
  re-runs it and fails if the committed files are out of date (skipped when
  Node is older than 22.18).
- Checked that the fixtures catch the JavaScript differences: replacing
  `js_trim` with `str.strip`, `js_keys` with plain dict order, or
  `js_math_round` with `round` each makes fixture tests fail.

### Unsure

- **`toUpperCase` vs `str.upper`**: both follow Unicode's full case mapping, but
  Node's ICU and Python 3.12 may ship different Unicode versions. It only
  matters for exotic characters compared against "INR".
- **`InheritedValue` is a dict holding `name`.** Right for every field the TS
  API reads, but if a route ever wrote one into JSON, JavaScript would leave the
  key out (functions are skipped) where Python writes `{"name": ...}`. No route
  does today.
- **Very small numbers in responses**: `js_json_number` makes FastAPI's output match
  Express for whole numbers and ordinary decimals, but below 0.0001 Python
  writes `1e-05` where JavaScript writes `0.00001` (same value). No collab value
  that reaches a response gets that small.

## Prompt 4b: marketplace

`packages/marketplace` is ported to `app/domain/marketplace/`, one Python module
per TS file (`types`, `verification`, `matching`, `workflow`, `seed`), plus:

- `_js.py`: JavaScript behaviour only the marketplace needs (math functions that
  return NaN instead of raising, comparator sorting). `Math.max/min`, division
  by zero and `trim()` moved to `shared/js.py` at the merge.

`commissionInr` lives in `packages/collab/src/billing.ts` in TS. This port first
had its own copy in `commission.py`; at the merge it was folded into
`app.domain.collab.commission_inr`, which the marketplace routes import (see
"Merging 4a, 4b, 4c and 5").

`packages/marketplace/package.json` lists `@packforge/shared` and
`@packforge/dielines` as dependencies, but the source imports neither: it only
imports its own files. Nothing from dielines was needed.

### How TypeScript ideas map to the Python code

| TypeScript | Python | Why it is not the obvious Python |
|---|---|---|
| `interface Factory {...}`, `Rfq`, `Quote`, ... | `class Factory(TypedDict)` with the camelCase keys | A TS interface vanishes at runtime; so does a TypedDict. Values stay plain dicts: key order is kept (the award route returns `{...rfq, id}` as JSON), nothing is validated or converted, copies are shallow. A Pydantic model would reorder keys and check types the TS code never checks. |
| `{...rfq, status: "awarded"}` | `{**rfq, "status": "awarded"}` | Same rule in both: a key that exists keeps its place, a new key goes last. |
| `Omit<Quote, "status">` | `QuoteDraft` (`Quote` extends it) | |
| `[...new Set([...a, ...b])]` | `list(dict.fromkeys([*a, *b]))` | removes repeats, keeps first-seen order |
| `/^...$/.test(s)` | `GSTIN_RE.fullmatch(s)` | Python's `$` also matches before a final `\n`; the patterns are stored without `^...$` |
| `Math.sin`, `Math.cos`, `Math.asin`, `Math.sqrt` | `js_sin`, `js_cos`, `js_asin`, `js_sqrt` | `math.sin(inf)`, `math.asin(1.5)`, `math.sqrt(-1)` raise ValueError; JavaScript returns NaN |
| `Math.sin(x) ** 2` | `sin_x * sin_x` | V8 computes exactly `x * x`; Python's `**` calls C's `pow()`, which is not guaranteed to |
| `Math.max(0, x)`, `Math.min(1, x)` | `js_math_max`, `js_math_min` | `max(0, nan)` is 0 in Python; `Math.max(0, NaN)` is NaN |
| `d / near.radiusKm` | `js_div(d, radius)` | dividing by 0 raises in Python; gives Infinity or NaN in JavaScript |
| numbers in comparisons and arithmetic | `js_double(x)` first | a Python int above 2^53 is exact; JavaScript has already rounded it (`9007199254740993` is `9007199254740992`) |
| `"MOQ " + f.minQty`, `"(score " + m.score + ")"` | `js_number_to_string(...)` | a database float 720.0 must print "720" |
| `Math.round(x)` | `js_math_round(x)` (shared) | halves go up |
| `address.trim()` | `js_trim(address)` | `str.strip()` removes U+001C..U+001F and U+0085 and keeps U+FEFF; JavaScript does the opposite |
| `out.sort((a, b) => b.score - a.score)` | `js_sort(out, lambda a, b: b["score"] - a["score"])` | `sorted()` wants a key; `functools.cmp_to_key` adapts the comparator. NaN results: see below. |
| `if (req.near)` | `near is not None and js_truthy(near)` | an empty object `{}` is true in JavaScript |
| `MILESTONE_ORDER[n]` past the end | `"undefined"` spelled out | JavaScript prints `undefined`; Python would raise IndexError |
| `throw new Error(msg)` | `raise DomainError(msg)` | exactly the TS message |

### Math.sin/cos and sorting: what was measured

Measured with Node 26.13 (V8 14.6), the only Node on this machine, against
Python 3.12 with glibc 2.44 on x86-64.

- **The math functions differ in the last bit.** Over 200,000 random inputs,
  `Math.sin` differed from Python's `math.sin` for 3.0% of inputs in -2..2,
  `Math.cos` for 2.8%, `Math.asin` for 6.0% of inputs in -1..1 (none below
  0.001), `Math.sqrt` never. V8 uses its own implementations; Python uses the
  C library, and glibc picks an FMA-based version on CPUs that support it, so
  Python's last bits can also depend on the server's CPU.
- **Distances: the last bits differ, the kilometres don't.** Over 600,000 random
  pairs, the unrounded haversine differed in 5.4% of cases, mostly by 1-2 units
  in the last place, at most 49 (long distances, where asin is steep): below
  1e-10 km. After `Math.round`, no distance differed. The closest any
  unrounded distance came to a half kilometre was 9.4e-7 km, about 10,000 times
  more than the differences. A visible difference (one km in a reason text,
  and from there geoFit, the score and maybe the order) needs a distance
  within about 1e-10 km of x.5 km: roughly 1 in 10 billion factory/request
  pairs. Not hidden or worked around: matching V8 bit for bit would mean
  porting its math library. Production runs Node 22, which was not measured.
- **Sorting with NaN scores is not fully portable.** A NaN score makes the
  comparator return NaN; both languages treat that as "equal" (the spec says
  NaN counts as 0; Python only asks `compare(a, b) < 0`). But NaN is then equal
  to everything while other scores are ordered, so the result depends on which
  pairs the algorithm compares:
  - Node 22 (V8 12.4, the TS API's image `node:22-alpine`): classic TimSort.
    Its source (`array-sort.tq`) makes the same comparisons as CPython 3.12
    for fewer than 64 entries (one run, then binary insertion). For more, the
    merge order differs (CPython 3.12 uses "powersort"). Not measured.
  - Node 26 (V8 14.6): up to 7 entries are sorted by plain binary insertion
    without looking for a run, and longer lists by PowerSort. Against CPython
    3.12, 30 random lists per size with 5-50% NaN: 3 of 30 differed at 5
    entries, none at 10 to 1,000, 1 of 30 at 3,000.
  - CPython 3.13 changed how runs are found (gh-116554), which can also change
    NaN orders; the Dockerfile pins 3.12.
  - Through the API, NaN scores need `near` coordinates of ±Infinity (`1e400`
    in the JSON; then every score is NaN, every pair is "equal" and the input
    order is kept, the same everywhere) or a `near` point exactly antipodal to
    a factory where rounding pushes the haversine's `s` above 1. Only the
    second mixes NaN and numbers, and it needs crafted coordinates. The TS API
    itself will sort such inputs differently once Node is upgraded past 22.
  - The fixtures record mixed NaN/number lists only with 8 to 63 entries, where
    Node 22, Node 26 and CPython 3.12 agree, so the freshness test should pass
    on any of them.

### Oddities kept as-is

1. **Ineligible factories are returned and can outrank eligible ones.** Results
   are sorted by score only. The web page (`designs/[id]/rfq`) filters on
   `eligible`, so it copes.
2. **Every real factory has rating 0.** The column defaults to 0 and nothing in
   the API sets it, so 15% of the score is always 0 and the best score is 0.85.
3. **`near` is not range-checked.** The API's schema allows any number for
   `near.lat`/`lng`. Out-of-range latitudes still give a number (the formula
   works for any angle); ±Infinity gives a NaN distance, the reason
   `"NaNkm from your location"` and a NaN score, which Express writes as `null`.
   Python's JSON encoder refuses NaN (prompt 1, note 8): prompt 8 must handle it.
4. **Without `near`, every factory gets geoFit 0.5.** With `near`, a factory
   farther than half the radius gets less than 0.5, so asking for proximity can
   lower its score below "no location given". The distance is rounded to whole
   km before geoFit is computed.
5. **Duplicate finishes in the request count twice**: `["foil", "foil"]` gives
   the reason `"in-house foil+foil"` and a finish share of 2/2.
6. **Separators differ**: `"missing certs: FSC,BRC"` (comma, no space), finishes
   joined with `+`, and the explanation joins reasons with `", "`.
7. **`Math.min(1, capHits / 7)` never caps anything**: capHits is at most 7.
8. **The matching comment says the API uses PostGIS**; it scans every verified
   factory in memory (D34).
9. **`adminVerify` ignores its `adminId` argument**, and the GSTIN check
   validates the checksum character's format, not its value.
10. **`awardQuote` checks neither the RFQ's status nor `quote.rfqId`.** The
    award route checks the status itself, inside its `transition(...)`, with a
    message that is not in the package: `"rfq already <status>"` (409). Prompt 8
    must keep that check in the route.
11. **Milestones don't need funded escrow.** `advanceMilestone` never looks at
    `escrowStatus`, so a factory can complete every milestone before the buyer
    funds; the buyer can then fund and release at once. CONTRACT.md (route 59)
    lists `"escrow not funded"` among the milestones route's errors; only the
    release route raises it. CONTRACT.md should be corrected.
12. **`releaseEscrow` checks the sixth entry** (`milestonesCompleted[5]`), not
    the last one.
13. **Only the unit price is checked on a quote** (`unitPriceInr <= 0` refuses).
    NaN would pass (JSON can't carry it); `1e400` (Infinity) passes zod and the
    domain, and then the award's commission is Infinity too (`null` in the TS
    response). What Prisma stores for Infinity was not checked.
14. **No more invitations once quoting has started**: `inviteFactories` allows
    only "draft" and "invited". Re-inviting an invited factory is allowed and
    does not duplicate it.
15. **Placeholder ids**: `awardQuote` names the order `"po-<quote id>"` and
    `requestSample` the sample `"smp-<quote id>"`; the API ignores both and
    stores database ids.
16. **The sample address is checked with JavaScript's trim() and stored
    untrimmed.** `"﻿"` alone is refused, `"\u001c"` alone is accepted
    (Python's `strip()` would do the opposite; `js_trim` matches JavaScript).
17. **Commission** is `Math.round(unitPrice × qty × pct) / 100`: halves of a
    paisa round up, tooling and sample costs are not included, and a NaN `pct`
    passes the 0-20 guardrail. The API always uses 5%.
18. **`"milestones must follow order; next is undefined"`** happens only with a
    corrupted list of more than six milestones; the API can't produce one.

### Fixtures from the TypeScript code

- `tools/dump_marketplace_fixtures.mjs` runs `packages/marketplace` (and
  `commissionInr` from `packages/collab`) through `packforge_modules.mjs`, and
  writes:
  - `tests/fixtures/marketplace_matching.json`: a pool of 200 random factories
    (mostly in India, some anywhere, some on the poles or the date line);
    1,514 haversine pairs; 157 match cases with 2,729 results in total: the TS
    tests' requests, random requests against 0 to 200 factories, tie-heavy
    lists without `near`, number spellings (`720.0`), edge `near` values
    (Infinity, 2^53+1, latitude 100, radius 0, antipodes) and NaN scores.
  - `tests/fixtures/marketplace_verification.json`: 140 GSTIN × Udyam
    combinations, `adminVerify`, the seed factories and the constants.
  - `tests/fixtures/marketplace_workflow.json`: 660 calls covering every state
    of every machine (plus a "bogus" state) against every transition, both RFQ
    key orders, and 22 commission cases.
- Compared exactly: distances and scores as `String(x)`, result order (as input
  positions), every reason and disqualification, whole response bodies as
  JSON text for short lists, every state-machine result as JSON text (key
  order included) and every error message.
- Inputs are JSON text. The script writes `1e400`, `9007199254740993` and
  `-0.0` into the text where needed, since `JSON.stringify` can't.
- `tests/test_marketplace_matching.py` also re-runs 60 cases with the database's
  float spellings (720.0 for 720), which must not change anything.
- Re-run after any change to `packages/marketplace`:
  `node backend/tools/dump_marketplace_fixtures.mjs`.
  `tests/test_marketplace_fixtures.py` re-runs it and fails if the committed
  files are stale (skipped below Node 22.18).

### Unsure

- Production runs the TS API on Node 22; every measurement above used Node 26.
  Whether Node 22's `Math.sin`/`cos` differ from Python in the same way, and
  how Node 22 orders long lists with NaN scores, was not measured.
- Whether `commission_inr` should live here or in the collab port.
- The domain types are TypedDicts, not the Pydantic models prompt 3 used for
  shared types (reasons in the table above). Routes still define Pydantic
  request models; these types only describe the dicts passed around.

### For prompt 8 (marketplace routes)

- **409 (`transition`)**: any `DomainError` from `admin_verify`,
  `invite_factories`, `submit_quote`, `award_quote`, `fund_escrow`,
  `advance_milestone`, `release_escrow`, `request_sample`, `ship_sample`,
  `deliver_sample`, plus the route's own `"rfq already <status>"`.
  `validate_registration` returns a list; the onboarding route turns a
  non-empty list into 422 `{"message": "registration format invalid", "issues": [...]}`.
- **Pass dicts built in the TS key order** (`toFactory`, `toRfq`, `toQuote`,
  `toOrder`, `toSample` in `marketplace.controller.ts`): `toRfq` puts
  `targetUnitPriceInr` last and leaves it out when null; `toSample` puts
  `trackingCode` last and leaves it out when empty; `toFactory` leaves out an
  empty `description`. The award response is
  `{"rfq": {**award["rfq"], "id": rfq_row.id}, "order": {**to_order(saved), "commissionInr": c}}`.
- **POST /match** returns `[{**m, "explanation": explain_match(m)} for m in match_factories(...)]`,
  keys `factory, score, eligible, reasons, disqualifications, explanation`.
  Scores can be NaN and commissions Infinity; render them as `null` like
  Express does.

## Prompt 4c: rules and cost

`packages/rules` is ported to `app/domain/rules/` and `packages/cost` to
`app/domain/cost/`, one Python module per TS file (`legal-metrology.ts` →
`legal_metrology.py`, `india-food.ts` → `india_food.py`). Their JavaScript helpers
(`js_trim`, `js_div`, `js_double`, `js_math_min/max`, `OBJECT_PROTOTYPE_KEYS`)
started in a `_js.py` per package and moved to `shared/js.py` at the merge.

### How TypeScript ideas map to the Python code

| TypeScript | Python | Why it is not the obvious Python |
|---|---|---|
| `ComplianceInput`, `CostInput`, materialSwap's `base` | Pydantic models `ComplianceInput`, `CostInput`, `SwapBaseline` | only read, so field order does not matter; numbers are `JsNumber` (no bools, ints stay ints) |
| returned objects (`ComplianceReport`, `Finding`, `CostTier`, `SustainabilityResult`, ...) | plain dicts, described by TypedDicts with camelCase keys | key order is part of the JSON response; see "Key order" below |
| `{ ...r, approvedByUserId, approvedAt }` | `{**report, "approvedByUserId": ..., "approvedAt": ...}` | same rule in both: a key `r` already has keeps its position and gets the new value |
| `if (r.approvedAt)` | `js_truthy(report.get("approvedAt"))` | `""`, `0`, `false`, `null` are not approved; `"0"`, `{}`, `[]` are |
| `SUBSTRATES[code]` (and `if (!SUBSTRATES[code])`) | `lookup_substrate(code)` (and `is None`) | a JavaScript object also finds inherited names such as `"constructor"`; oddity 4 |
| `FINISH_SETUP_INR[f] ?? 0` in a `reduce` | `_finish_price(table, f)` in a loop | inherited names again; oddity 5 |
| `instantiate(code, params).graph` + `printedAreaMm2(graph)` | `await engine.printed_area_mm2(code, params)` | the dieline engine is its own component (prompt 5), so `estimate_cost` is `async` and takes the engine; see below |
| `x ?? 8` | `8 if x is None else x` | `x or 8` would also replace 0 |
| every number | `js_double(x)` (a float) before any arithmetic | JavaScript has only 64-bit floats; Python ints are exact at any size. With floats every step rounds as in JavaScript |
| `a / qty` | `js_div(a, qty)` | Python raises ZeroDivisionError; JavaScript gives Infinity or NaN |
| `Math.max(0, Math.min(100, x))` | `js_math_max(0, js_math_min(100, x))` | Python's `min(100, nan)` is 100; JavaScript's is NaN |
| `Math.round(x * 100) / 100` | `js_math_round(x * 100) / 100` | halves round up: 0.005 → 0.01, where Python's `round` gives 0.0 |
| `"Font " + t.fontSizeMm + "mm"` | `js_number_to_string(...)` | 1.0 must print as `1` |
| `s.trim()` | `js_trim(s)` (`shared/js.py`) | Python's `strip()` also removes characters 0x1C-0x1F and 0x85, and keeps the byte order mark 0xFEFF; JavaScript does the opposite |
| `/\d/`, `/\d{14}/` | `re.search(r"[0-9]")`, `r"[0-9]{14}"` | Python's `\d` also matches Devanagari, Arabic-Indic and fullwidth digits |
| `/^MRP/i.test(...)` | `re.match(r"[Mm][Rr][Pp]", ...)` | JavaScript's `/i` without the `u` flag pairs exactly these letters; spelling them out avoids Python's different case folding |
| `/metalli[sz]ed\|(^\|[^a-z])met[_-]\|.../.test(s)` (EPR) | the same patterns with `re.search` | ASCII-only patterns without flags or `$`, none is a `/g` regex (so `.test()` keeps no state): they accept exactly the same strings |
| `s.toLowerCase()` (EPR) | `s.lower()` | they agree on every character whose lowercase contains a-z, `_` or `-`, which is all the EPR patterns can see (a test checks every code point against Node) |
| `texts.find(t => t.role === r)` | `next((t for t in texts if t.role == r), None)` | first match only, as in TS |
| `parts.flatMap(p => p.findings)` | `[f for p in parts for f in p["findings"]]` | same order |

### The dieline engine interface

`app/domain/cost/model.py` defines the one method the cost model needs:

    class CostEngine(Protocol):
        async def printed_area_mm2(self, template_code: str, params: dict[str, float]) -> float: ...

It must return packages/cost's `printedAreaMm2(instantiate(templateCode, params).graph)`:
the summed absolute polygon area of the panels whose role is `body`, `base` or
`lid`. Where `instantiate` throws (`"Unknown dieline template: NOPE"`, `"Param H
must be a positive number"`, `"LABEL requires wrapWidth or diameter"`), it must
raise `DomainError` with the same message. Prompt 5's `EngineClient` provides it;
nothing in `app/engine/` was written here. Sanity value: STE with
`{L: 90, W: 40, H: 150}` is 39000.

`estimate_cost(cost_input, engine)` keeps the TS order of checks: an unknown
substrate is reported before the engine is called. The pure TS function
`printedAreaMm2(graph)` is also ported (`printed_area_mm2(graph)`, on the graph's
JSON), in case the engine side wants it; it is tested on every template's real
panels.

### For the routes (prompts 7 and 8)

- **Errors.** The TS routes wrap these calls in `invalid()` (DomainError → 422
  shape A, same message) or `transition()` (→ 409):
  - `POST /cost/estimate`: `invalid(estimate_cost)`: `"unknown substrate: X"` and
    the engine's messages → 422.
  - `POST /cost/sustainability`: `invalid(sustainability_score)` → 422
    `"unknown substrate: X"`.
  - `POST /cost/material-swap`: the route itself raises `"unknown substrate"` (no
    code) when `lookup_substrate` returns None for either code, then calls
    `material_swap`; all inside `invalid()` → 422.
  - Design create/save (`checkMaterials`): `lookup_substrate(code) is None` →
    `DomainError("unknown substrate: " + code)` inside `invalid()` → 422.
  - `POST /designs/:id/compliance`: `invalid(evaluate_compliance)` → 422. The only
    message it can raise is `"UPC-A must be 12 digits"` (oddity 3). The
    dieline-area step runs inside the same `invalid()` in TS.
  - `POST /compliance/:id/approve`: `transition(approve_compliance)` → 409
    `"compliance report already approved (immutable)"` or `"cannot approve: <n>
    BLOCKER finding(s) unresolved"`. Build its input like the TS route:
    `{**stored_report, **({"approvedAt": iso_ms(row.approved_at), "approvedByUserId":
    "" if row.approved_by_user_id is None else row.approved_by_user_id} if
    row.approved_at else {})}`, and pass `iso_ms(now)` as `at_iso`.
- **Signatures.** `evaluate_compliance(ComplianceInput) -> dict`,
  `approve_compliance(dict, user_id, at_iso) -> dict`,
  `await estimate_cost(CostInput, engine) -> list[dict]`,
  `sustainability_score(substrate, colors) -> dict`,
  `material_swap(SwapBaseline(substrate=..., unit_price_inr=..., colors=...), candidate) -> dict`,
  `substrates_json()` for `GET /substrates`.
- **Key order.** Returned dicts are built in the TS literal order:
  - report `{jurisdiction, category, rulesetVersion, findings, drafted}`;
  - finding `{rule, severity, elementId?, message}` (elementId before message);
  - tier `{qty, unitPriceInr, overTarget, breakdown}` (overTarget before breakdown);
  - sustainability `{score, parts: {recyclability, monoBonus, recycledBonus, plasticFreeBonus, inkPenalty}, suggestions}`;
  - swap `{substrate, estUnitPriceInr, deltaInr, deltaScore}`.

  `approve_compliance` keeps whatever order the stored report has. Read back from
  jsonb that is `{drafted, category, findings, jurisdiction, rulesetVersion}`, with
  findings as `{rule, message, severity, elementId}`; the TS approve route answers
  in that order too.
- **NaN, Infinity and -0 in results** (oddities 4-6). JavaScript writes NaN and
  Infinity as `null` and -0 as `0`; FastAPI's default JSON response refuses NaN
  (a 500) and writes -0.0. Render these responses with
  `app.domain.shared.js.js_stringify`, which does all three as JavaScript does
  (and writes 45.0 as 45).

### Oddities kept as-is

1. **EPR classifier (known bug).** `/pe|pp|pet|plastic|film|pouch/` matches
   substrings, so "paper" counts as flexible plastic ("pe"), and so do "PET
   bottle" and "HDPE jar" (the rigid pattern is only tried after the flexible
   one). Other results of the same design: "Glass bottle" is "Category I - Rigid
   plastic", "Polypropylene", "multi-layer" and "METALLISZED" are "paper". Through
   the API the substrate is always a `SUBSTRATES` code (design routes check it), so
   today only `MONO_PE` (Category II) and `MET_PET` (Category III) are plastic and
   the bug is latent until free-text substrate names appear. Pinned by
   `test_known_bug_epr_classes_paper_as_flexible_plastic`.
2. **FSSAI nutrition panel and allergens (known bug).** Both are `WARN`, so a food
   pack without them can be approved, although the nutrition message says
   "required". Pinned by `test_known_bug_fssai_nutrition_and_allergens_do_not_block_approval`.
3. **A bad UPC-A value aborts the whole evaluation.** `validateBarcodeSpec` throws
   `"UPC-A must be 12 digits"` (prompt 3, oddity 4) instead of reporting it, and
   nothing in packages/rules catches it. The compliance route runs
   `evaluateCompliance` inside `invalid()`, so the client gets 422 shape A with
   that message, and no report is stored. Other barcode problems are BLOCKER
   findings (`"Barcode: checksum invalid for UPCA"`, ...).
4. **Inherited JavaScript names are valid substrate codes.** `SUBSTRATES[code]` on
   a JavaScript object also finds the 12 names every object inherits
   (`constructor`, `toString`, `valueOf`, `hasOwnProperty`, `__proto__`, ...). So
   `checkMaterials("constructor")` passes (a design can be created with that
   substrate), and the cost routes answer 200 with nulls instead of 422:
   `POST /cost/sustainability {"substrate": "constructor", "colors": 4}` gives
   `{"score": null, "parts": {"recyclability": null, "monoBonus": 0, ...}, ...}`;
   `POST /cost/estimate` gives `unitPriceInr`, `substrateInr`, `wastageInr` and
   `marginInr` null and `overTarget` false; material swap gives nulls.
   `lookup_substrate` returns `INHERITED_SUBSTRATE` (NaN numbers, False flags) for
   these names, which reproduces every TS result exactly.
5. **Inherited names as finishes.** `FINISH_SETUP_INR["constructor"]` is a
   function; adding it to the running total turns the total into text
   (`"0function Object() { [native code] }"`). The tier then has `finishingInr`,
   `marginInr` and `unitPriceInr` null and `overTarget` false. `_finish_price`
   returns NaN for these names, which gives the same results.
6. **Division by zero.** A quantity of 0 gives Infinity (or NaN for 0/0) in the TS
   code. Not reachable through the API (zod requires positive integers);
   `js_div` keeps the TS results for direct callers.
7. **`setupAmortizedInr = (finishSetup > 0 ? 0 : 0) + 500 / qty`.** Both branches
   are 0, so finishes never change the setup cost.
8. **The breakdown does not add up to the unit price.** `wastageInr` is reported
   but not added (substrateInr already includes the waste), and every item is
   rounded on its own while `unitPriceInr` is rounded from the unrounded total.
9. **FSSAI licence check:** 14 ASCII digits in a row anywhere in the text. 15 or
   more digits pass, `"1001 2345 6789 01"` fails, Devanagari digits fail.
10. **MRP check:** only the first `mrp` text, only its first three letters after
    trimming, any case. `"MRPx"` passes, `"M.R.P. 10"` and `"Rs. 299 MRP"` fail.
11. **Net quantity check:** only the first `net-quantity` text; any ASCII digit
    passes (`"0"` passes, `"hundred grams"` fails).
12. **Letter height:** a text on a panel id that is not in the dieline gets area 0
    and so the smallest floor (1 mm). A NaN area gets the largest (4 mm).
13. **`jurisdiction` is only copied into the report**; the Indian rules always
    run. `netQuantityG` and `fillVolumeMl` are accepted and never read. The drafted
    declarations are fixed texts (`"MRP Rs. ___ (incl. of all taxes)"`), drafted
    even when the pack already has them.
14. **Approval counts only `severity === "BLOCKER"`** exactly, and treats a falsy
    `approvedAt` (`""`, `0`, `false`, `null`) as not approved. Only reachable if
    the stored report is edited by hand.
15. **The material swap scales the price by the price-per-kg ratio only** (weight,
    freight and finishes are ignored). The route's own check says `"unknown
    substrate"`; the function itself says `"unknown substrate: X"` (base code first).

### Differences from the TS code

1. **A stored report without `findings`** (or with a finding that is not an
   object) makes the TS approve route fail with V8's TypeError message inside
   `transition()`, so 409 `"Cannot read properties of undefined (reading
   'filter')"`. Python raises KeyError/AttributeError → 500. Only possible if the
   database is edited by hand.
2. **The input models refuse what TypeScript's types would refuse** (a string or
   a bool for a number). The TS functions would compute with them. Routes validate
   the body first, so nothing reaches the functions that way.

### Fixtures from the TypeScript code

- `tools/dump_rules_fixtures.mjs` writes `tests/fixtures/rules_*.json`;
  `tools/dump_cost_fixtures.mjs` writes `tests/fixtures/cost_*.json`. Both start
  with `import "./packforge_modules.mjs"` so `@packforge/*` imports resolve
  without node_modules. Re-run them after any change to packages/rules,
  packages/cost, packages/dielines or packages/shared's barcode code;
  `tests/test_rules_fixtures.py` and `tests/test_cost_fixtures.py` fail if the
  committed files are out of date (skipped without Node 22.18+).
- Inputs and results are stored as JSON text and compared character for
  character after `js_stringify`, so key order, number spelling, messages and
  finding order are all checked. JSON cannot hold NaN, Infinity or -0, so both
  sides write them as `{"$num": "NaN"}` (and so on) first.
- For the cost model, the script records the TS printed area (or the
  instantiate error) for every template/params pair the cases use, plus whether
  the engine would be called. The tests' `FakeEngine` answers from that table and
  records its calls, so the cost maths is compared with the TS code end to end,
  including "unknown substrate before the engine". 80 seeded random inputs within
  the API's limits cover the arithmetic broadly; hand-written cases cover the
  edges (half cents, inherited names, division by zero, huge numbers).
- Tricky regex inputs are in the fixtures: BOM / NEL / no-break / ideographic
  spaces around `MRP`, fullwidth `ＭＲＰ`, a lone surrogate, Devanagari, Arabic-Indic
  and fullwidth digits, dotted capital I and the Kelvin sign in substrates. Also
  recorded from Node: the full list of characters `trim()` removes, the list of
  names on `Object.prototype`, and every character whose lowercase contains a-z,
  `_` or `-` (today only U+0130 and U+212A).

### Unsure

- **Unicode versions.** `js_trim` and the EPR lowercasing were checked against
  Node 26 (its ICU) and Python 3.12's Unicode 15 tables. They agree today; the
  fixture tests will fail if a later Node or Python changes either.
- **How prompt 7 renders responses.** If the routes use FastAPI's default JSON,
  the inherited-name cases (oddities 4-5) become 500s instead of 200 with nulls.
  `js_stringify` avoids that.
- **Engine parameters.** `CostInput.params` keeps ints as ints (`{"L": 90}`), so
  the engine receives ints where the Protocol says float. The fake engine keys
  its answers on `js_stringify(params)`, which prints both alike.

## Prompt 5: engine bridge

The engine (`packages/dielines`, `preflight`) and the AI code (`packages/ai`)
stay in TypeScript for now. The API reaches them through one interface,
`app.engine.EngineClient` (`app/engine/protocol.py`). Its only implementation
today, `HttpEngineClient` (`app/engine/bridge.py`), sends each call to
`services/engine-bridge/server.mts`, a small Node server on 127.0.0.1 that runs
the real TS functions. When the engine is ported, a Python `EngineClient`
replaces the bridge and the routes stay as they are. The bridge's README lists
its endpoints and how to run it.

### What maps how

Every import apps/api/src makes from the engine packages, and the method that
replaces it (`@packforge/layout` is not imported by the API, so it has none):

| TypeScript (where the API uses it) | EngineClient method | Bridge endpoint |
|---|---|---|
| `Object.values(REGISTRY).map(...)` (GET /templates) | `templates()` | `/dielines/templates` |
| `instantiate(code, params)` (dielines/instantiate, preview-svg, createDesign, saveVersion, compliance, runExport) | `instantiate()` → `DielineInstance(graph, issues, graph_hash)` | `/dielines/instantiate` |
| `graphHash(inst.graph)` (dielines/instantiate) | the `graph_hash` field of `instantiate()` | (same call) |
| `Math.abs(polygonArea(p.polygon))` per panel (compliance) | `panel_areas_mm2()` → `{panelId: area}` | `/dielines/panel-areas` |
| `printedAreaMm2(graph)` (inside packages/cost's `estimateCost`) | `printed_area_mm2()` (for the cost port) | `/cost/printed-area-mm2` |
| `sheetBounds(graph)` (inside preflight; asked for by the prompt) | `sheet_bounds()` | `/dielines/sheet-bounds` |
| `toSvg` / `toDxf` / `toCf2` / `toProofPdf` (preview-svg, runExport) | `to_svg()` / `to_dxf()` / `to_cf2()` / `to_proof_pdf()` → bytes | `/dielines/to-*` |
| `runPreflight(doc)` (designs/:id/preflight) | `run_preflight()` | `/preflight/run-preflight` |
| `providerFromEnv(process.env)` (main.ts boot, ai/directions pre-check) | `ai_provider_name()` | `/ai/provider-name` |
| `generateDirectionSet(provider, req)` (runDirections) | `generate_direction_set()` → `GeneratedDirections(provider, directions)` | `/ai/generate-direction-set` |
| `provider.generatePanelArtwork(req)` (runRender) | `generate_panel_artwork()` → `GeneratedArtwork(provider, svg)` | `/ai/generate-panel-artwork` |
| types `AiProvider`, `ArtworkRequest`, `DirectionRequest`, `PanelGraph`, ... | TypedDicts in `app/engine/types.py` | |

### How TypeScript ideas map to the Python code

- **In-process calls become HTTP calls.** The methods are `async`, and there is
  a new way to fail that the TS API never had: the bridge may be down, slow or
  broken. That is `EngineUnavailable`, never a `DomainError`, so it ends up as a
  500 (reported to Sentry), not a 422.
- **`throw new Error(msg)` in the engine → `DomainError(msg)`** with the same
  message, raised by the client. As before (prompt 3), the route decides what it
  means, exactly where the TS route does: inside `invalid()` → 422, inside
  `transition()` → 409, not wrapped → 500 (an unhandled `DomainError` already
  becomes the generic 500).
- **Everything thrown inside an engine function counts**, not only `Error`s
  the engine throws on purpose: the TS helpers catch anything (`e instanceof
  Error ? e.message : String(e)`). So a `TypeError` keeps V8's wording, e.g.
  `doc.panels is not iterable`. A Python port of the engine will word these
  differently; the frontend only shows the text.
- **AI errors have their own exceptions**, because the TS API answers them
  differently: `AiProviderError(provider, message)` for a failed generation
  (TS: 502 "artwork provider <provider> failed: <message>" or "direction
  provider ..."), `AiProviderMisconfigured` for unusable settings (TS: 500).
- **Graph-taking functions take `template_code, params` instead.** The TS code
  always calls them on `instantiate(code, params).graph`, so the bridge
  instantiates itself and graphs never travel back to it. Two benefits: one
  request instead of two, and graphs containing Infinity (see the oddities) are
  never mangled into `null` and sent back. The fixed `printed_area_mm2`
  signature the cost port uses has the same shape.
- **Errors of the exporters themselves are not `DomainError`s.** In the TS API
  `toSvg` etc. run outside `invalid()`, so the bridge reports only the internal
  `instantiate` as `domain`; an exporter failure is `internal`
  (`EngineUnavailable`, 500), as in TS. The same applies to `graphHash`.
- **Data stays plain dicts.** Graphs, issues, reports and directions are the
  engine's JSON, read with `json.loads` (which keeps key order) and typed with
  TypedDicts for the reader. No Pydantic models: they would reorder keys and
  write `90` as `90.0` (prompt 3, "The version hash"). The graph hash depends on
  that order, and a test shows `canonical_hash(graph) == graph_hash` for every
  fixture graph, so the engine port can compute it with `app.domain.shared`.
- **Infinity and NaN.** JSON cannot hold them; `JSON.stringify` writes `null`.
  Graphs and reports go through as JavaScript would send them, so a route
  returning them answers exactly what Express answered. The numeric results
  Python computes with (areas, sheet bounds) arrive as the strings "Infinity",
  "-Infinity" or "NaN" and become Python floats, instead of `None`.
- **PDF bytes travel as base64** in JSON and come out of `to_proof_pdf` as
  `bytes`. A test compares them byte for byte with `Buffer.from(toProofPdf(...))`.
- **`providerFromEnv(process.env)`.** The TS API rebuilds the provider from the
  environment on every call. Here the API's Settings (read once at startup,
  prompt 1 note 11) are sent as the `env` object with every AI call
  (`ai_env_from_settings`). The bridge never reads AI variables from its own
  environment (a test starts it with `AI_PROVIDER=flux` set and it ignores it),
  so the keys live only with the API and its startup check
  (`Settings.ai_provider_problem`) can never disagree with the bridge.
- **One client per app.** `create_app` puts an `HttpEngineClient` on
  `app.state.engine_client` (`app.state.engine` is the database), routes get it
  with `Depends(get_engine_client)`, and the lifespan closes it. Its HTTP
  connection pool is created on first use, inside the running event loop.
- **Timeouts are new**: 30 s for engine calls, 300 s for AI calls (Replicate can
  take 60 s + 120 s of polling + a download), 5 s to connect. A refused
  connection is retried once (nothing was sent, so this is safe for paid AI
  calls too). These are choices, not TS behaviour.

### Setting

`ENGINE_BRIDGE_URL` (default `http://127.0.0.1:4100`), Python only, like
`JSON_BODY_LIMIT_BYTES`; listed in `PYTHON_ONLY` in `tests/test_config.py`. The
bridge's own variables are `ENGINE_BRIDGE_PORT` (default 4100) and
`ENGINE_BRIDGE_MAX_BODY_BYTES` (default 64 MiB).

### Oddities found in the engine (kept as-is)

1. **`REGISTRY` is a plain object, so inherited names are "templates".**
   `templateCode` `constructor`, `__proto__`, `toString`, `hasOwnProperty`, ...
   finds an `Object.prototype` member, and `instantiate` then fails with the
   TypeError `def.required is not iterable` (422 with that text) instead of
   `Unknown dieline template: constructor`. Same family as prompt 3 oddity 6.
2. **Huge but finite params.** zod's `.finite()` lets `1e306` through, and no
   template has an upper bound. STE with `L = 1e306` gives Infinity coordinates,
   NaN areas and only POLYGON_WINDING issues: `/dielines/preview-svg` answers an
   SVG with `Infinity` and `NaN` in its paths, `/dielines/instantiate` a graph
   with `null` coordinates, and `/cost/estimate` would compute NaN prices (JSON
   `null` from Express; FastAPI cannot write NaN, so the cost route must handle
   it, see prompt 3 "Numbers"). With `L = W = 1e308` the rounded tuck depth
   itself overflows and `instantiate` throws the misleading
   `STE graph is missing param tuckDepth`.
3. **`toProofPdf` keeps only the low byte of each character of the title**
   (`charCodeAt(i) & 0xff`): `é` survives as Latin-1, `中` becomes `-`, an emoji
   becomes `=` and a NUL byte. `(`, `)` and `\` are removed. Export titles are
   `packforge-<id>-<hash>`, plain ASCII, so it does not show today.
4. **CF2's sheet size comes from the template's declared `graph.sheet`**, while
   SVG and PDF use `sheetBounds` (the cut lines). They agree for all ten
   templates at the tested sizes, but nothing checks it.
5. **CF2's order name is written unescaped into a comma-separated record**; a
   comma in it would break the line. Exports pass `packforge-<id>-<hash>`.
6. **The mock AI provider trusts its input**: it clamps `count` to 6..10 itself,
   a non-numeric `count` gives no directions ("provider returned fewer than 6
   directions", 502), and a direction without `palette` throws a TypeError
   (502 "artwork provider mock-procedural-v1 failed: Cannot read properties of
   undefined (reading '0')"). The API's zod schemas make both unreachable;
   the Python routes must validate as strictly.
7. **Direction seeds lose precision**: `baseSeed + i * 1013904223` passes 2^53
   for large `baseSeed` (zod allows any integer). Harmless; the numbers come
   back exactly as JavaScript printed them.
8. **Mock artwork depends on the panel id's UTF-16 length** (`panelId.length`
   in the seed), so `前面😀` counts as 4. Computed in TS, so it carries over.

### For prompt 7 (design routes and exports)

- Wrap engine calls exactly where the TS code uses `invalid()`: catch
  `DomainError` and raise `HttpError(422, str(error))`. Leave everything else
  alone (`EngineUnavailable` and unwrapped `DomainError`s become the 500).
- `POST /dielines/instantiate` returns
  `{"graph": inst.graph, "issues": inst.issues, "graphHash": inst.graph_hash}`.
- `POST /dielines/preview-svg`: `instantiate()` (inside the 422 helper) for the
  issues, then `to_svg()` outside it. Two calls; the bridge instantiates twice,
  which costs microseconds.
- `POST /projects/:id/designs` and `POST /designs/:id/versions`: the substrate
  check (`checkMaterials`) runs before `instantiate`, inside the same helper, so
  "unknown substrate: X" wins over a template error. The panel ids come from
  `inst.graph["panels"]`.
- `POST /designs/:id/compliance`: `panel_areas_mm2()` inside the 422 helper,
  then `areas.get(panel_id, 0)` for TS's `area.get(pa.panelId) ?? 0`.
- `POST /designs/:id/preflight`: `run_preflight(doc)` inside the 422 helper;
  `generatedAt` comes from the bridge's clock (same machine).
- `GET /templates` is `templates()`: a request to the bridge each time (about a
  millisecond on loopback). Not cached, so a redeployed bridge is never stale.

### For prompt 10 (jobs, prepress)

- `runExport` calls `instantiate` *outside* `invalid()`, and `Jobs.process`
  only turns HttpExceptions into results. So a `DomainError` from `to_*()`
  during an export is an unexpected job failure (500), not a 422.
- AI: `AiProviderError` → `PlainHttpError(502, f"artwork provider {e.provider}
  failed: {e.message}")` (`direction provider ...` for directions); in TS this
  is an HttpException, so it is a stored job result, not a crash.
  `AiProviderMisconfigured` is a plain crash (500).
- The render's credit `refId` is `"artwork:" + panelId + ":" + seed`: print the
  seed with `js_number_to_string`.
- TS builds the provider before reporting "generating 10%". To keep that order,
  call `ai_provider_name()` before the progress report (otherwise a
  misconfigured provider fails just after it; it cannot happen anyway because
  the API refuses to start misconfigured).
- The job timeout must be longer than the client's 300 s AI timeout.
- PDF_X4: `to_proof_pdf()` gives the bytes to send to services/prepress.
- Every process that runs jobs (the API inline, arq workers) needs a bridge on
  its own machine.

### For prompt 12 (deploy)

- The bridge binds to 127.0.0.1, so it must run on the same host or container
  as every process that uses it (API and workers). It needs Node 22.18+,
  `services/engine-bridge/` and `packages/{shared,dielines,preflight,cost,ai}`;
  no `npm install`. Start it with
  `node --experimental-strip-types services/engine-bridge/server.mts`.
- `backend/Dockerfile` builds from `backend/` only, so `packages/` is not in its
  build context: build from the repository root, add Node to the image and run
  both processes (a small entrypoint or process supervisor; the bridge stops
  cleanly on SIGTERM), or run the bridge as a sidecar sharing the network
  namespace.
- Keep `ENGINE_BRIDGE_PORT` (bridge) and `ENGINE_BRIDGE_URL` (API) in step if
  the port changes. Set AI keys on the API only.
- The API's `/health` does not check the bridge (the TS API had none). Use the
  bridge's `GET /health` in the start script before starting the API, or
  accept that requests during its startup answer 500.
- CI: the `backend` job does not set up Node, so `test_engine_bridge.py` and
  `test_engine_fixtures.py` are skipped there unless the runner's Node is
  22.18+. Add `actions/setup-node` (node-version 22) to that job to run them.

### Unsure

- **Only tested on Node 26.13.** The minimum, 22.18, is from Node's release
  notes (type stripping on by default in 22.18, `module.registerHooks` since
  22.15); no Node 22 was available here to try it.
- **`--experimental-strip-types`** is still accepted by Node 26 without a
  warning, as the prompt asked; a later Node may drop the flag. `node
  services/engine-bridge/server.mts` (no flag) works on 22.18+ too.
- **The bridge file is `.mts`.** A `package.json` with `"type": "module"` in
  services/engine-bridge would make it a pnpm workspace project
  (`pnpm-workspace.yaml` includes `services/*`) and CI's
  `pnpm install --frozen-lockfile` would probably fail. Not verified (no pnpm
  here); `.mts` avoids the question.
- **AI keys travel in each AI request body** over loopback. They are never
  logged, but anyone who can read loopback traffic on the host can see them.
- **`printed_area_mm2` uses packages/cost's own `printedAreaMm2`** in the
  bridge, so the definition the cost port relies on is the real one; the bridge
  therefore also needs `packages/cost` at runtime until that function moves.

## Merging 4a, 4b, 4c and 5

The four prompts were ported in parallel from the same commit and then merged
in order. Each section above describes its package as it was ported; this
section lists what changed when they were put together.

### JavaScript helpers moved to `app/domain/shared/js.py`

Three packages had written the same helpers in their own `_js.py`. Before
moving them, the copies were checked against each other: the same 25
whitespace characters for `trim()`, the same 12 inherited object names, and
identical `Math.max`, `Math.min` and division answers for every pair of 0, -0,
±1, ±Infinity, NaN and 2.5.

| Before the merge | Now in `shared/js.py` |
|---|---|
| `js_trim`, `JS_WHITESPACE` in collab, marketplace and rules `_js.py` | `js_trim`, `JS_WHITESPACE` |
| `js_max` / `js_min` (collab), `js_math_max` / `js_math_min` (marketplace, cost) | `js_math_max`, `js_math_min` |
| `js_divide` (marketplace), `js_div` (cost) | `js_div` |
| `js_number` (marketplace), `js_double` (cost): an input as JavaScript holds it | `js_double` |
| `js_number` (collab): a result as JSON writes it (80.0 → 80) | `js_json_number` |
| `OBJECT_PROTOTYPE_KEYS` (cost), `_OBJECT_PROTOTYPE_KEYS` (schema validator) | `OBJECT_PROTOTYPE_KEYS` |

The two `js_number`s did opposite jobs under one name. Collab's turned a float
*result* into an int so FastAPI writes `80` like Express. Marketplace's turned
an *input* into the float JavaScript would hold, so 2**53 + 1 becomes
9007199254740992.0. They are now `js_json_number` and `js_double`.

`rules/_js.py` and `cost/_js.py` are gone. Collab's `_js.py` keeps what only
collab uses (undefined, inherited-name lookups, `String(v)`, `===`).
Marketplace's keeps `Math.sin` and the other trig functions, and comparator
sorting.

### One `commission_inr`

Collab and marketplace both ported `commissionInr`, because TS keeps it in
collab's billing.ts while only the marketplace calls it. There is now one
copy, `app.domain.collab.commission_inr`, where TS has it. It combines the two
versions:

- **from marketplace:** price, quantity and percent become JavaScript numbers
  before multiplying (`js_double`);
- **from collab:** a whole result comes back as an int (3625, not 3625.0).

The 22 cases recorded from TS for marketplace and collab's own cases both run
against it.

### The cost model and the engine

4c's `CostEngine` Protocol and 5's `EngineClient` were written apart against
one agreed method. `tests/test_cost.py` checks that their `printed_area_mm2`
signatures are identical. `tests/test_engine_bridge.py` runs the 117 recorded
cost estimates that use the engine through the real bridge instead of the
recorded areas, and every one matches TS.

### Still open after the merge

1. **NaN, Infinity and -0 in responses.** Collab, marketplace, cost and the
   engine can all produce them from inputs that zod accepts. Express writes
   NaN and Infinity as `null`; FastAPI's default JSON encoder refuses them, and
   writes -0.0 as `-0.0`. Prompt 7 should write responses the way
   `JSON.stringify` does (`js_stringify`), which also settles prompt 3's
   45.0-vs-45 question.
2. **Inherited names as codes.** `"constructor"`, `"toString"` and the like
   are accepted as plan, pack, substrate and finish codes, as in TS. Each
   section above has the details. Decide whether to keep this before
   prompts 7 to 9.
3. **Printed area exists twice:** `cost.printed_area_mm2(graph)` in Python
   and the bridge's `/cost/printed-area-mm2`. The cost model uses the bridge;
   the Python function will be the starting point when the engine is ported.
4. **CI:** the `backend` job installs no Node. The bridge tests and the
   fixture-freshness tests skip there until it does.
5. CONTRACT.md wrongly listed "escrow not funded" for the milestones route
   (4b oddity 11). That is corrected.

## Prompt 6: authentication, roles, the credit ledger, audit events

### Where each part of common.ts went

| common.ts | Python |
|---|---|
| `AuthGuard`, `authenticate`, `clerkIdentity`, `devIdentity`, `ensureUser`, `roleFromClerk` | `app/auth/identity.py` |
| `verifyToken` from `@clerk/backend` (a library, not our code) | `app/auth/clerk.py` |
| `RequestCtx`, `requireEditor`, `requireAdmin` | `app/auth/context.py` |
| `invalid`, `transition`, `must` | `app/errors.py` |
| `appendLedger`, `spend`, `grant`, `balance` | `app/ledger.py` |
| `audit`, `json()` | `app/audit.py` |
| `SELECT pg_advisory_xact_lock(hashtext(...))` | `app/db/locks.py` |

`UNDEFINED` and `js_string` (JavaScript's `String(v)`) moved from
`app/domain/collab/_js.py` to `app/domain/shared/js.py`, because auth needs
them too.

### How TypeScript ideas map to the Python code

- **The global guard becomes a parameter.** NestJS runs `AuthGuard` on every
  route unless it is marked `@Public()`. FastAPI has no such default: a route
  is authenticated only if it declares `ctx: CurrentCtx`. **Forgetting it
  makes the route public.** Prompt 7 should add a test that walks
  `app.routes` and fails if any route other than the public ones (`/health`,
  the webhooks, the catalog) lacks the dependency.
- **Order of checks.** The dependency runs before the body is validated, so
  "no credentials and a bad body" answers 401, as in NestJS. Role checks
  (`require_editor`, `require_admin`) go inside the route function, after
  validation, so "Viewer with a bad body" answers 400, then 403 once the body
  is fixed. Tested in `tests/test_auth.py`.
- **`invalid(() => fn())` becomes `invalid(lambda: fn())`.** It is
  deliberately not a `with` block: a `with` block would also cover database
  calls written inside it, turning a database failure into a 422.
- **A Prisma transaction (`tx`) becomes a session inside a transaction:**
  `async with sessions() as session, session.begin():`. Advisory locks last
  until that block ends.
- **`undefined` vs `null` for audit data.** `audit(..., data)` without `data`
  stores SQL NULL. `data=None` stores the JSON value `null`, as Prisma does for
  `json(null)`. Both read back as Python None.
- **Request headers.** Node merges repeated headers before the TS code sees
  them; `node_headers()` does the same. A repeated `x-user-id` becomes
  `"a, b"` and fails the id check. A second `Authorization` header is ignored:
  the first one wins.

### Checking Clerk tokens

The TS API hands tokens to `verifyToken` from `@clerk/backend` 3.35.1. Python
has no Clerk SDK that matches it, and a general JWT library (PyJWT's
`jwt.decode`) accepts and refuses different tokens. So `app/auth/clerk.py`
repeats Clerk's steps, using PyJWT only to load keys and check signatures.

**How it is tested.** `tools/dump_clerk_fixtures.mjs` runs the real library
with a pinned clock and a fake Clerk server. It records Clerk's verdict on 66
tokens and on 19 steps of key fetching and caching, in
`tests/fixtures/clerk_tokens.json`. `tests/test_clerk_fixtures.py` replays
them through the Python code. Every verdict matches, including Clerk's reason
for refusing. When the library is installed (see README), a further test
re-runs the script and checks that Clerk still decides the same way.

**What Clerk does that a JWT library would not.** All of this is copied:

1. **Base64url is decoded strictly.** Characters outside the alphabet, and
   leftover bits that are not zero, are refused. Python's `base64` module
   would skip the one and ignore the other.
2. **The header must have `cat` set** to the session-token category. The
   JWT-template category is accepted too. `typ` may be missing, but if
   present it must be exactly `"JWT"`. Allowed algorithms are RS256, RS384,
   RS512 and ES256.
3. **`CLERK_JWT_KEY` is not parsed as a key.** Clerk cuts a fixed prefix and
   suffix off the PEM text and treats the rest as the RSA modulus.
   - Only 2048-bit RSA keys with exponent 65537 (Clerk's own) work this way,
     and only for RS256.
   - P-256 EC keys have their own path and work for ES256.
   - A 4096-bit key or a "BEGIN RSA PUBLIC KEY" (PKCS#1) file is accepted at
     startup, then fails every token. Recorded: Clerk refuses them all too.
4. **Authorized parties.** When `CLERK_AUTHORIZED_PARTIES` is set, a token
   *without* `azp` is refused, not only one with a wrong `azp`. Audience and
   issuer are never checked, because the API passes neither option.
5. **Times follow JavaScript's `Date`.** Seconds are cut to whole seconds,
   with 5 seconds of clock skew. An `exp` too large for a Date (`1e400`,
   anything above about 8.64e12 seconds) becomes NaN, and NaN never counts as
   expired. Such a token never expires. Only Clerk can sign tokens, so this is
   an oddity rather than a hole.
6. **Key lookup by `kid` uses JavaScript object rules.** A missing kid looks up
   `"undefined"`, a number 5 looks up `"5"`.
7. **Clerk's keys (JWKS)**, used when there is no `CLERK_JWT_KEY`:
   - They are cached for 5 minutes per secret key, for the whole process.
   - Concurrent requests share one fetch. A request that gives up (the
     client disconnects) does not cancel it for the others.
   - A failed fetch is retried 5 times, waiting 125 ms, 250 ms, 500 ms and
     1 s, each stretched by random jitter. Every error is retried, even
     "invalid secret key".
8. **Oddity: an unknown `kid` refetches every time.** Clerk keeps no record of
   kids it failed to find. A forged token needs only a valid shape, a `cat`
   header and a made-up kid; it needs no valid signature. Each such request
   makes the API call Clerk's JWKS endpoint (up to 5 times when Clerk is
   failing). Someone could use that to spend our Clerk API quota. Ported
   as-is. It cannot happen when only `CLERK_JWT_KEY` is set. With both keys
   set, a forged token that names RS384, RS512 or ES256 still triggers the
   fetch.

**Deliberate differences:**

1. **Fetch timeout.** Each key fetch times out after 10 s. Clerk's fetch has no
   timeout, so a hung connection would hold every sign-in that waits on it.
2. **User-Agent.** The key fetch sends `packforge-api (python)`; Clerk sends
   `@clerk/backend@3.35.1`.
3. **Internal error messages differ.** Every refusal still answers the same 401
   `"invalid or expired session token"`. The Clerk-style reason codes are kept
   for logs and tests.

### The rest of authentication

1. **Prisma's transaction time limit is not copied.** Prisma aborts an
   interactive transaction after 5 s, and waits at most 2 s for a pool
   connection. Under heavy lock contention, the TS API answers 500 after
   5 s; Python keeps waiting. Neither limit is part of the contract.
2. **Oddity: one user, two new orgs at the same moment** (dev headers, or Clerk
   with two tabs in different orgs on the very first request). The two
   requests take different `org:<id>` locks. Both try to create the user, and
   one fails on the unique key with a 500. TS does the same.
3. **Oddity: one Clerk user active in two orgs.** A user with one org active in
   one tab and another org in a second tab makes every request write: Clerk
   mode copies the token's org onto the stored user, so the stored org flips
   back and forth. It works, at the cost of a locked write per request. TS
   does the same.
4. **The context's `role` is plain text**, not checked against
   Owner/Editor/Viewer. It is the stored role, and the TS code passes through
   whatever the column holds.
5. **Settings are read at startup** (see prompt 1, difference 11). This
   includes `AUTH_MODE`, the Clerk keys and `ADMIN_USER_IDS`. The TS API
   rereads them on every request, and its e2e test relies on that by
   switching `AUTH_MODE` mid-run. The Python tests build a new app per mode
   instead.
6. **Clerk's warning** about falling back from `CLERK_JWT_KEY` to the JWKS is
   logged once per process, as Clerk does.

### Ledger and helpers

1. **`invalid` and `transition` catch every exception**, as the TS code does,
   except an `ApiError`, which already has its status. A Python `TypeError`
   or `KeyError` inside domain code therefore becomes a 422 or 409, with
   Python's message where Node would have given its own. A real bug in a
   domain port shows up as a 4xx, not as a 500 in Sentry. Copying TS here
   costs that visibility.
2. **`spend` also catches every exception** and answers 402 in shape B. In
   practice the only one is "insufficient credits: have X, need Y for
   <action>".
3. **`refId`:** a ref id of `""` is stored as `""`. It is left out of the
   returned entry, as a missing one is.
4. **`balance()` takes no lock.** The pre-check before paid work can pass and
   the real spend still fail; CONTRACT.md section 4 describes that.
5. **Lock keys share one 32-bit space.** `hashtext` maps `<orgId>`,
   `org:<orgId>` and every other key onto 32-bit numbers. Two unrelated keys
   can collide, so a request sometimes waits for an unrelated one. In the
   worst case Postgres sees a deadlock and aborts one transaction with a 500.
   TS shares this; it is rare enough to leave.

### Tests added

- `test_clerk_fixtures.py`: the recorded Clerk verdicts, as described above.
- `test_clerk.py`:
  - shared and cancelled key fetches;
  - refetching for unknown kids;
  - one cache per secret key;
  - base64url edge cases;
  - EC and RSA `CLERK_JWT_KEY`.
- `test_auth.py`:
  - role mapping: 32 cases, checked against Node with a copy of `roleFromClerk`;
  - repeated headers;
  - dev-header validation;
  - unconfigured modes and dev headers in production;
  - over HTTP: first sight of an org (30 credits), sticky dev-header roles,
    403 on a different org, the 401 → 400 → 403 order, platform admins;
  - 12 concurrent first requests creating one org and one grant;
  - the e2e test's Clerk block, ported, plus v1/v2 claim variants and the
    refusals after a valid token.
- `test_ledger.py`:
  - `invalid` / `transition` / `must`;
  - spend, grant and balance; ref ids; rollback;
  - **20 concurrent export spends on 30 credits.** Exactly 6 succeed, 14 get
    402, and the chain of balances stays consistent down to 0. The same run
    with the lock switched off overdraws, which proves the test catches it.
  - one org's lock does not block another;
  - audit rows (SQL NULL vs JSON null, the JSON round trip).

### For later prompts

- **Every route except the public ones needs `ctx: CurrentCtx`.** See the
  first mapping note above.
- **The job progress socket** (`jobs.socket.ts`) authenticates with the same
  function: `authenticate(app.state.sessionmaker,
  node_headers(scope["headers"]), app.state.settings,
  app.state.token_verifier)`.
- **`GET /me` returns the `RequestCtx` as is.** (Corrected in prompt 7: it said `GET /billing/me`; `billing.controller.ts` has `@Get("me")` with no prefix.)
- **Paid work:** call `ledger.spend` in the same session and transaction as
  the work, so a failure refunds by rolling back.

## Groundwork for prompts 7, 8 and 9

Prompts 7, 8 and 9 run in parallel, so the pieces they all need were written
first, on the branch they start from:

- **Responses are written like `JSON.stringify`.** `JsonResponse.render` now
  uses `js_stringify`. 80.0 comes out as `80`, NaN and Infinity as `null`,
  -0 as `0`, and integer-like keys come first. Every route and error body
  goes through it, because the app sets it as the default response class.
  (FastAPI's faster Pydantic-only path applies only to its own default
  class.) This settles open item 1 of "Merging 4a, 4b, 4c and 5" in favour of
  parity. Dates must already be strings: use `Timestamp`, `iso_ms()` or
  `Model.to_row()`. Speed: about 11 ms for a 174 KB response, against about
  1.4 ms with `json.dumps`. Worth optimising if large design documents turn
  out to be slow.
- **`app/zod.py`: request field types that behave like zod 3.25.**
  - Strings, numbers and booleans are not converted: `"5"` is refused as a
    number.
  - `.optional()` refuses null.
  - `.int()` accepts `5.0`.
  - String lengths count UTF-16 units.
  - Its docstring maps each zod form to its Python spelling.
- `ledger.can_pay()`: the 402 pre-check before paid work (`canPay` in
  `jobs.controller.ts`).
- `app/design_store.py`: `load_design` / `load_doc`, which the designs,
  production and marketplace controllers all use.
- `app/work/`: one module per kind of paid work (directions: prompt 7;
  exports: prompt 8; renders: prompt 10).
- **Tests:**
  - fixtures `api` (dev headers, `admin1` as platform admin, fresh database)
    and `api_factory(**settings)` for changed settings;
  - `engine_api`, with one engine bridge shared by the whole run;
  - `who()` in `tests/helpers.py`;
  - `tests/test_route_auth.py`, which fails if any route other than the
    `@Public()` ones lacks authentication. (As first written it checked
    nothing: see "Merging prompts 7, 8 and 9".)

## Prompt 7: catalog, billing and design routes

`catalog.controller.ts`, `billing.controller.ts` and `designs.controller.ts`
are now routers:

- `app/routers/catalog.py`: routes 1-10 of CONTRACT.md 5.1. `/health` was
  already there.
- `app/routers/billing.py`: routes 11-16 (5.2).
- `app/routers/designs.py`: routes 17-31 (5.3).
- `app/work/directions.py`: `runDirections` from `work.ts`, the paid work
  behind `POST /ai/directions`.
- `app/design_store.py`: gains `check_materials` and `append_version`, the two
  other helpers at the top of `designs.controller.ts`. `load_design` and
  `load_doc` are unchanged.
- `app/routers/support.py` (new): three small helpers the routers share,
  described below.

`POST /billing/checkout` and the webhooks are prompt 9 (`payments.controller.ts`).

### How TypeScript ideas map to the Python code

- **`this.db.$transaction(async tx => ...)`** becomes
  `async with transaction(session):` (`routers/support.py`). The TS routes read
  with `this.db`, where every query stands alone, and write inside
  `$transaction`. A SQLAlchemy session starts a transaction by itself at its
  first query and keeps it open, so by the time a route reaches its writes it
  is already "in a transaction", and `session.begin()` would refuse.
  `transaction()` commits the reads' transaction first (it changed nothing)
  and then opens a new one for the writes, so they are saved together or not
  at all, as in TS. The advisory lock in `POST /projects` is taken inside it
  and held until it ends.
- **`invalid(() => instantiate(...))`** becomes
  `await invalid_async(engine.instantiate(...))`. The engine is behind the
  bridge, so its calls are async, and `app.errors.invalid` refuses async
  functions on purpose. `invalid_async` does the same job for an awaitable:
  any failure is a 422 with its message. Two kinds of error pass through
  untouched: `ApiError`, which already has a status, and `EngineUnavailable`,
  because a bridge that cannot be reached is a server fault (500), not bad
  input (prompt 5).
- **`z.record(z.number().finite())`** becomes `FiniteRecord`. That is
  `dict[str, ZFinite]` plus one step: zod checks every key and then leaves
  `"__proto__"` out of the object it returns, so the engine never sees it
  (measured with zod 3.25.76: `{"__proto__": 5, "L": 1}` parses to
  `{"L": 1}`). `app/zod.py` has no record type, which is why this lives in
  `support.py`; it could move there.
- **`Jobs.run` without a queue** becomes `_run_inline` in `catalog.py`. The
  work runs inside the request and its result is the answer (200). As in
  `Jobs.process` and `unwrap`, an HTTP error raised inside the work is raised
  again in shape B, `{statusCode, message}`, whatever shape it had. Anything
  else is a crash (500). Prompt 10 replaces this with the queue. (Since the
  merge: `run_inline` in `app/work/__init__.py`, shared with the exports.)
- **`const { async, ...request } = b`**: `async` is a Python keyword, so the
  field is `run_async` with the alias `"async"`. The request sent to the
  engine is the body dumped without it, in zod's field order.
- **`@Query("from") from`**: `from` is a keyword too, so the parameter is
  `from_hash` with `Query(alias="from")`.
- **`b.brief !== undefined`** becomes `"brief" in body.model_fields_set`. A
  model cannot otherwise tell a missing `brief` from `"brief": null`, and TS
  checks (and refuses) a null brief.
- **What Prisma returns after `create`.** Prisma returns the row as Postgres
  stored it, and jsonb reorders object keys (shortest first, then by bytes).
  A project's `brief` and a comment's `anchor` therefore come back in that
  order: `{"x", "y", "kind", "panelId"}` for an anchor. The routes that return
  a new row with a JSON column read it back (`session.refresh`) before
  answering. Measured with Prisma 6.19.3.
- **`include: { designs: ... }`** is a second query,
  `WHERE "projectId" IN (...)`, with no ORDER BY, as Prisma sends it. The
  designs come in whatever order Postgres returns them; in practice, the
  order they were created.
- **`updateMany` that must match exactly one row** (`appendVersion`, comment
  resolve) becomes `update(...).where(...)` with
  `synchronize_session=False`, then a check that `rowcount` is 1.
  `Design.updatedAt` moves as Prisma's `@updatedAt` would, through the
  column's `onupdate`.
- **Design documents stay plain dicts.** The panels of a new version are the
  request models dumped in zod's order: schema field order, defaults filled
  in, `digits` only when it was sent. `exclude_none` is safe there because
  none of those fields may be null.
- **An alias generator trap.** `to_camel("point3d")` is `"point3D"`: Pydantic
  capitalises a letter that follows a digit. The anchor's `point3d` field
  therefore needs an explicit `alias="point3d"`, or the dumped anchor has the
  wrong key and every 3D comment is refused. Any field name with a digit in it
  needs the same care (prompts 8 and 9 too).

### Oddities kept as-is (each pinned by a test)

1. **Viewers may comment** (prompt 0, note 11): `POST /designs/:id/comments`
   has no role check. `test_comments_viewers_may_comment_and_rows_are_raw`.
2. **`GET /designs/:id/diff` without `from` or `to` is a 404** "design version
   not found" (prompt 0, note 12). `test_diff_without_from_or_to_is_404`.
3. **A credit grant is audited under the admin's org** (prompt 0, note 4).
   `test_grant_is_audited_under_the_admins_org`.
4. **A reorder's `parentVersionHash` is the pinned version's hash**, not the
   old head's, though the new version is numbered head + 1.
   `test_reorder_details`.
5. **An empty approval note counts as none.** It is stored as null and left
   out of the trail. `test_approvals_rows_trail_and_audit`.
6. **Resolving a comment answers 201** (prompt 0, note 3).
   `test_resolve_a_comment`.
7. **`"async": true` is ignored without a queue**: 200 with the result.
   `test_ai_directions_async_flag_is_ignored_without_a_queue`.
8. **The approval 403 is shape B**; every other 403 is shape A (prompt 0,
   note 1). `test_approval_refusals_in_order`.
9. **The same dieline failure answers in two ways.** Creating a design with a
   dieline that has error issues gives 422 shape C
   `{"message": "dieline failed validation", "issues": [...]}`. Saving a version
   with the same problem gives 422 shape A `"dieline invalid: <msg>; <msg>"`.
   `test_create_design_refusals_in_order`, `test_save_version_refusals_in_order`.
10. **`"params": {}` on a new version replaces the params.** In TS,
    `if (b.params)` is true for an empty object, so the engine is asked with no
    parameters and refuses (422).
    `test_save_version_with_empty_params_replaces_them`.
11. **A 2D comment pin needs `panelId` and `x`, but not `y`** (domain rule from
    `packages/collab`). `test_comment_refusals_in_order`.
12. **Credits spent between the pre-check and the spend.** `POST /ai/directions`
    checks the balance, generates (which can take minutes with a remote
    provider), then spends. If the org's credits ran out meanwhile, the
    directions are generated and thrown away, and the caller gets 402 shape B.
    Nothing is charged.
    `test_ai_directions_credits_spent_meanwhile_give_a_402_after_generating`.
13. **Reorder accepts a `note` and never uses it.**
14. **A plan code that is not in `PLANS`**: `GET /billing` answers
    `"plan": null`, and `POST /projects` answers 404 "plan not found".
    `PLANS[org.planCode]` would also find JavaScript's inherited names
    (`"constructor"`, prompt 4a, oddity 1), but plan codes are only ever
    written from `PLANS` itself, so `PLANS.get()` is used.
    `test_billing_summary_with_an_unknown_plan_code`,
    `test_create_project_with_an_unknown_plan_is_404`.

### Differences from the TS code

1. **A repeated query parameter.** Express turns `?from=a&from=b` (or
   `?from[]=a`) into a list. Prisma refuses a list as a version hash, so the TS
   API answers 500. FastAPI uses the last value, so the diff works. Not copied:
   crashing on purpose has no value, and the web app never sends this.
   `test_diff_with_a_repeated_query_parameter_uses_the_last_value`.
2. **The funnel's six counts run one after another**, not in parallel
   (`Promise.all`). Same numbers.
3. **`GET /templates` asks the engine bridge**, so it answers 500 when the
   bridge is down (prompt 5). `test_templates_is_a_500_when_the_engine_is_down`.
4. **A new comment is inserted in a transaction** (TS runs one plain insert),
   and resolving a comment reads and updates in one transaction (TS: two
   separate statements). The UPDATE still re-checks `status = 'open'`, so two
   people resolving at once get one 201 and the others 409.
   `test_concurrent_resolves_one_wins`.

### Gaps in the shared groundwork (gaps 1 to 3 fixed in the merge)

These were in files this prompt was asked not to change, so each got an
`xfail(strict=True)` test. Gaps 1 to 3 were fixed when prompts 7, 8 and 9
were merged (see that section); their tests now run as normal tests.

1. **A number field of the wrong type gives two issues.** `ZNumber` and
   `ZFinite` in `app/zod.py` are `StrictInt | StrictFloat`, and Pydantic reports
   a union failure once per member: `params.L` sent as a string gives the
   paths `params.L.int` and `params.L.float`. CONTRACT.md section 2 wants one
   issue at `params.L`. The status (400) and top-level message are right, and
   the web app only shows the message.
   `test_a_number_of_the_wrong_type_is_one_issue_at_its_path`.
2. **Requests may use the Python field names.** `ApiModel` (`app/schema.py`)
   has `validate_by_name=True`, so `{"unit_price_inr": 10}` is accepted as
   `unitPriceInr`. zod drops the unknown key and answers 400.
   `test_snake_case_field_names_are_dropped_like_unknown_keys`.
3. **Integers too big for a double.** `ZInt` keeps a JSON integer exact.
   JavaScript reads a 400-digit integer as Infinity, which `.int()` refuses
   (400); Python accepts it. Smaller big integers are fine: the ledger's
   `refId` uses `js_number_to_string`, which rounds as JavaScript does.
   `test_an_integer_too_big_for_a_double_is_refused`.
4. `invalid()` refuses async functions, and there is no record type in
   `app/zod.py`; `invalid_async` and `FiniteRecord` in `routers/support.py`
   fill those gaps and could move into the shared modules.

### Corrections to other sections

- "Prompt 6 / For later prompts" said `GET /billing/me` returns the request
  context. The route is `GET /me` (`@Get("me")` in `billing.controller.ts`,
  CONTRACT.md 5.2 route 11). Corrected there.

### Tests added

`tests/test_api_catalog.py`, `tests/test_api_billing.py` and
`tests/test_api_designs.py`: 75 tests plus the 5 expected failures above, all
over HTTP against a fresh Postgres schema. The ten e2e cases they port:

| e2e case | test |
|---|---|
| health is public; everything else needs auth | `test_health_is_public_and_everything_else_needs_auth` |
| dev-header auth is refused when not enabled and in production | `test_dev_headers_are_refused_when_not_enabled_and_in_production` |
| catalog, dieline and cost endpoints wrap the packages | `test_catalog_dieline_and_cost_endpoints_wrap_the_packages` |
| AI directions spend credits and stop at zero with 402 | `test_ai_directions_spend_credits_and_stop_at_zero_with_402` |
| design versions are append-only and guarded against stale parents | `test_design_versions_are_append_only_and_guarded_against_stale_parents` |
| review trail: comments, approvals, Viewer cannot approve | `test_review_trail_comments_approvals_viewer_cannot_approve` |
| reorder forks a new head from a pinned version | `test_reorder_forks_a_new_head_from_a_pinned_version` |
| FREE plan allows 3 projects, then 402 | `test_free_plan_allows_3_projects_then_402` |
| only a platform admin can grant credits | `test_only_a_platform_admin_can_grant_credits` |
| AUTH_MODE=clerk verifies session tokens and maps org and role | `test_clerk_mode_against_the_real_routes` |

Where the TS test changes `process.env` mid-test, the Python test makes a
second app with `api_factory(...)` on the same database. The other tests cover
every route and error path in CONTRACT.md 5.1-5.3, in the order the checks
run, plus concurrency: the plan limit under six parallel creates, parallel
saves on one head, and parallel resolves. The AI provider failure (502) and
the credits-spent-meanwhile case use an engine whose direction generator the
test replaces. Two error paths can only be reached by breaking the data: a
missing org row (the test drops `User_orgId_fkey`) and a stored version whose
hash was changed (`reorderFromSnapshot`'s 409).

### Unsure

- **Repeated query parameters** (difference 1): copy the 500 or not?
- **`GET /templates` asks the bridge on every request.** Fine on loopback;
  worth a cache if the engine moves further away.
- **`_run_inline` lives in `catalog.py`** because only one route uses it so
  far. Prompt 10 will presumably move it next to the job queue. (Moved to
  `app/work/__init__.py` in the merge.)

## Prompt 8: production and marketplace routes

What was ported:

| TS | Python |
|---|---|
| `production.controller.ts` (6 routes: compliance, its list and approval, preflight and its list, exports) | `app/routers/production.py` |
| `marketplace.controller.ts` (17 routes: factories, verification, matching, RFQs, quotes, samples, orders, escrow) | `app/routers/marketplace.py` |
| `runExport` and `EXPORT_KINDS` in `work.ts` | `app/work/exports.py` |
| `prepress.ts` | `app/services/prepress.py` |
| `registry.ts` | `app/services/registry.py` |

`production.controller.ts` has no reorder or design-approval route; those are
in `designs.controller.ts` (prompt 7).

### How TypeScript ideas map to the Python code

- **Transactions.** Routes use the request's session. `this.db.$transaction(...)`
  becomes `async with session.begin():`. SQLAlchemy starts a transaction on the
  first read, and `begin()` refuses to start a second one, so a route that
  reads before its transaction (factory verification, compliance approval)
  calls `await session.commit()` first. A single Prisma `create` outside a
  transaction becomes `session.add(row)` then `await session.commit()`.
- **Locks.** `lock(tx, "rfq:" + id)` becomes
  `advisory_xact_lock(session, "rfq:" + id)`, with the same keys: `rfq:`
  (invite, quote, award), `sample:` (ship, deliver), `order:` (escrow,
  milestones). The lock lasts until the `begin()` block ends.
- **Prisma calls.**
  - `update({where: {id}, data})` becomes `_update(session, Model, id, {...})`:
    an `UPDATE ... RETURNING` that returns the row as it now is. A missing row
    is an error (500), as Prisma's "record not found" is.
  - `findFirst` / `findUnique` on other columns become `_first(session, Model, *where)`.
    `findUnique` on the id becomes `session.get(Model, id)`.
  - `include: {rfq: true}` becomes a second `session.get`.
    `include: {quotes: true}` becomes a second query with no `ORDER BY`, so
    the database's order, as in Prisma.
- **Jobs.** Without `REDIS_URL`, `Jobs.run("export", ...)` runs the work in
  the request. Here that is `run_inline(run_export(...))`:
  - An HTTP error raised inside keeps its status and message but becomes
    shape B.
  - Anything else is a 500.
  - `async: true` changes nothing.

  For prompt 10:
  - `run_export` takes a session factory, not the request's session, and a
    plain-data `ExportJob`, so an arq worker can call it unchanged.
  - Progress reporting and storage are parameters.
  - Replace `run_inline` with the queue when `REDIS_URL` is set.
- **Storage.** `ExportStorage` in `app/work/exports.py` is what `run_export`
  needs from S3: `enabled`, `put`, `url`. The default, `NO_STORAGE`, is
  "S3 not configured": the file only goes back inline. Prompt 10's S3 client
  implements the same three members, and the route passes it in.
- **Engine calls.** The TS code runs the engine in its own process, inside
  `invalid(...)`. Here the calls are async (`EngineClient`), and `invalid()`
  only takes plain functions, so `engine_invalid(...)` in `production.py`
  does the same job:
  - `DomainError` (the engine refused the input) becomes 422.
  - `EngineUnavailable` (the bridge could not be reached) has no TS
    equivalent and stays a 500.
- **Settings are read once, at startup.** `PREPRESS_URL`, `PREPRESS_PROFILE`,
  `PREPRESS_TIMEOUT_MS` and `REGISTRY_LOOKUP` come from `app.state.settings`;
  the TS code reads `process.env` on every call. Tests that change them build a
  second app with `api_factory(...)` on the same database.
- **The body field `async`** is a Python keyword, so the attribute is
  `run_async`, with the JSON name `async`.
- **`POST /match` declares `ctx: CurrentCtx`.** The TS method has no `@Ctx()`,
  but the global guard still requires a signed-in user. Without the parameter
  the FastAPI route would be public (and `tests/test_route_auth.py` fails).

### Differences from the TS code

None of these changes a successful response.

1. **The export builds the dieline inside each exporter call.** TS calls
   `instantiate()` first and passes the result on. The `EngineClient`
   exporters take the template code and parameters and build it themselves.
   A stored document whose template cannot be built is a 500 in both. Only
   the progress stage at which it fails differs, which matters only for
   queued jobs (prompt 10).
2. **Prepress error wording.** Node's `fetch` says `fetch failed` for any
   network failure and `The operation was aborted due to timeout` for a
   timeout. httpx has its own messages, so the 502 text uses Node's words.
   Not copied: for a `PREPRESS_URL` that is not a URL at all, Node says
   `Failed to parse URL from ...`; Python says `fetch failed`.
3. **The prepress timeout is one deadline for the whole exchange**:
   connecting, uploading and reading the answer, as `AbortSignal.timeout` is.
   Running out while reading the answer is a 500 in both: in TS that read is
   outside the `try`.
4. **The prepress client follows redirects and ignores `HTTP(S)_PROXY`**, as
   Node's `fetch` does. An empty `PREPRESS_PROFILE` means `generic-fogra39`
   (`||` in TS).
5. **`watermarkRequired` is left out of the export response when the org's
   `planCode` is the name of a built-in JavaScript object property**, such as
   `constructor`. `PLANS["constructor"]` finds a function, so
   `watermarkExports` is undefined and JSON drops it. Only hand-edited data
   can do this.

### Oddities kept as-is

Each one has a test that pins it.

1. **Errors inside an export come back as shape B**, for example 404
   `{"statusCode": 404, "message": "plan not found"}` for an unknown plan
   code (prompt 0, note 2). `test_errors_inside_the_export_are_shape_b`.
2. **A factory can be verified again.** `adminVerify` does not look at the
   current status. Each call overwrites `registryLookup`, `verifiedByAdminId`
   and `verifiedAt` and writes another `factory.verify` event, under the
   admin's org (prompt 0, note 4).
   `test_verify_records_the_lookup_and_audits_under_the_admins_org`.
3. **The invite's 422 message repeats ids.** It lists every requested id that
   is not a verified factory, duplicates included:
   `"not verified factories: x, <id>, x"`. `test_invite_errors`.
4. **Any org can tell whether an RFQ id exists.** `POST /rfqs/:id/quotes`
   looks the RFQ up without an org filter. A stranger gets 404
   `"rfq not found"` for an unknown id, but 404 `"factory not found"` or 403
   for an existing one. Ids are random, so this is minor. `test_quote_errors`.
5. **Races on the unlocked unique checks are 500s** (prompt 0, note 7): two
   factory sign-ups with one GSTIN, or two sample requests for one quote.
   `test_two_sign_ups_with_one_gstin_at_once_give_a_500` and
   `test_two_sample_requests_at_once_give_a_500` slow the check down to make
   the race certain.
6. **Milestones don't need funded escrow** (4b, oddity 11).
   `test_milestones_do_not_need_funded_escrow`.
7. **An infinite unit price** (`1e400` in the JSON) is accepted (4b, oddity
   13). The quote's `unitPriceInr` and the order's `commissionInr` come back
   as `null`, and Postgres stores Infinity. What Prisma does with Infinity is
   still unchecked.
   `test_award_with_an_infinite_price_stores_an_infinite_commission`.
8. **`near.lat: 1e400` in a match** gives a `null` score and the reason
   `"NaNkm from your location"` (4b, oddity 3).
   `test_match_with_an_infinite_location_gives_a_null_score`.
9. **The sample address is stored untrimmed** (4b, oddity 16).
   `test_sample_request_ship_and_deliver`.
10. **`jurisdiction` is only copied into the compliance report** (4c, oddity
    13): `"XX"` is accepted and stored while the Indian rules run.
    `test_compliance_texts_get_their_panel_area`.
11. **Not audited:** factory sign-up, compliance evaluation, preflight, RFQ
    creation, invitations, quotes and every sample step. Several tests
    check that no audit event appears.
12. **No `ORDER BY`** for the quotes in `GET /rfqs/:id` and for the factories
    `POST /match` scores (equal scores keep that order). The order is
    whatever Postgres returns, as in TS. Not pinned, because it is not stable.

### Tests

- `tests/design_setup.py`: helpers for both test files.
  - `make_design` does what `makeDesign` in the TS e2e test does: a project,
    a design, and versions 1 and 2. `add_version` adds a version.
  - `credits`, `audit_events` and `funnel_counts` read what `GET /billing`,
    `GET /audit` and `GET /analytics/funnel` return.
  - The project, design, billing and audit routes belong to prompt 7, so these
    helpers write and read the same rows directly, with the same domain
    functions. Each such place is marked
    `# AFTER-MERGE(prompt 7): use the real route`. (Done in the merge: the
    helpers now call the routes, as `makeDesign` does.)
- `tests/test_api_production.py`: the e2e "export gate" test, with a small
  prepress server on 127.0.0.1 (a thread, free port), plus every route's error
  paths, response keys and stored rows. It also runs five concurrent approvals
  of one report: one wins, the others get 409.
- `tests/test_api_marketplace.py`: the e2e marketplace test, plus:
  - every route's error paths and response key order;
  - org ownership: another org's design, RFQ, quote, sample and order;
  - the locks under concurrent requests. Ten awards at once, on two quotes of
    one RFQ, create one order; with the lock switched off, two awards both win,
    which shows the test would catch a missing lock. Five ships, five funds
    and five identical milestones each apply once.
- `tests/test_prepress_registry.py`: the prepress client against
  `httpx.MockTransport` (every error path, URL encoding, the timeout, the 2000
  character cut, redirects), the registry lookup choice, and `run_inline`.

### Unsure

- **Request bodies also accept snake_case names.** `ApiModel` sets
  `validate_by_name=True`, so `{"design_id": "..."}` is read as `designId`.
  zod would drop the unknown key and answer 400. This affects every route.
  `app/schema.py` is shared, so it was not changed here. Before turning it off,
  check that no code builds models by field name. (Fixed in the merge: request
  bodies use `ApiIn`.)
- **`EngineUnavailable` is a 500.** The TS API has no engine bridge to lose.
  A 503 might help the frontend, but it would be a new status.

## Prompt 9: payments

### Where it went

| TS | Python |
|---|---|
| `payments.ts`: `webhookSecret`, `verifyStripe`, `verifyRazorpay`, `sameHex`, `parseStripe`, `parseRazorpay`, `stripeCheckout`, `razorpayCheckout`, `gateway` | `app/services/payments.py` |
| `payments.controller.ts`: `POST /webhooks/stripe`, `POST /webhooks/razorpay`, `POST /billing/checkout`, `receive`, `apply` | `app/routers/payments.py` |

What a payment buys (`applyPayment`, `checkoutItem`) was already ported in
prompt 4a (`app/domain/collab`).

### How TypeScript ideas map to the Python code

- **`req.rawBody` → `request.state.raw_body`.** `ExpressCompatMiddleware`
  keeps the exact bytes before it parses them. They are None for any content
  type other than `application/json`, and the route then answers 400
  `"empty webhook body"`. For form-encoded bodies this differs from TS; see the
  security section, item 1.
- **The signature is checked over those bytes, then the body is parsed again
  from them** with `js_json_parse(js_buffer_to_string(raw))`, which is
  `JSON.parse(raw.toString("utf8"))`. The middleware's own parse is not used:
  it drops a byte-order mark, and `JSON.parse` does not. A signed body that
  starts with a BOM answers `"webhook body is not JSON"`, as in TS.
- **`timingSafeEqual` → `hmac.compare_digest`.** Both are constant-time on
  equal-length bytes. `same_hex` checks the length first, as `sameHex` does,
  because `timingSafeEqual` throws on different lengths. That reveals only the
  length, and a hex SHA-256 is always 64 characters. Both sides compare UTF-8
  bytes, so `"é"` counts as 2 bytes. Case matters.
- **JavaScript built-ins copied exactly** (in `app/services/payments.py`; its
  docstring has the table):
  - `Number(text)` → `js_number`;
  - `Number.isInteger` → `js_is_integer`;
  - `buffer.toString("utf8")` → `js_buffer_to_string`;
  - `Buffer.from(text)` → `js_utf8` (a lone surrogate becomes U+FFFD);
  - `JSON.parse` → `js_json_parse` (refuses NaN and Infinity; more than 4,000
    digits reads as Infinity);
  - `new URLSearchParams(...).toString()` → `url_search_params`;
  - `s.slice(0, 40)` → `_js_slice`, which counts UTF-16 units.

  They matter because `Number()` decides which `t=` values are accepted.
  Python's `float()` accepts `"1_000"`, `"nan"` and `"infinity"`. `Number()`
  accepts `""` (as 0) and `"0x6553f100"`, which `float()` refuses.
- **`fetch` + `AbortSignal.timeout(20000)` → httpx.** Each checkout opens an
  `httpx.AsyncClient` with `follow_redirects=True`, because fetch follows
  redirects. One deadline covers both sending and reading the body, as the TS
  abort signal does:
  - a timeout while sending answers 502 `"<Name> unreachable: The operation was
    aborted due to timeout"`;
  - any other send failure answers 502 `"<Name> unreachable: fetch failed"`
    (these are Node's messages, which the TS body repeats; httpx's own differ);
  - a body that fails to arrive, or is not JSON, reads as `{}`, like
    `res.json().catch(() => ({}))`. `Response.json()` strips a BOM; Python
    decodes with `utf-8-sig`.
- **Tests never reach the gateways.** The transport comes from the `Gateways`
  dataclass, which the route gets from the `get_gateways` dependency. Tests
  override it with an `httpx.MockTransport`. Both payments test modules also
  patch `httpx.AsyncHTTPTransport` so any real connection attempt fails the
  test. Every key and secret in the tests is fake.
- **`$transaction(tx => ...)` + `catch P2002` → `async with sessions() as
  session, session.begin():` + `except IntegrityError` with SQLSTATE `23505`.**
  `record()` flushes, so its INSERT runs at the same point in the transaction
  as Prisma's `create`. A unique violation anywhere in the transaction (event
  id or payment ref) rolls everything back, ledger grant included, and
  answers 200 `{"received": true, "duplicate": true, "eventId"}`. Any other
  integrity error is re-raised (500), as TS rethrows non-P2002 errors.
- **`Sentry.captureMessage(msg, "error")` →
  `sentry_sdk.capture_message(msg, level="error")`**, called before the
  rejected row is written, as in TS. The 503 and 502 answers reach Sentry
  through the 5xx reporting in `errors.py`. Until prompt 10 initialises
  `sentry_sdk`, these calls do nothing. The tests check them with
  monkeypatch.
- **`process.env.X` → Settings.** Every value goes through `_env()`, which is
  `(process.env[name] ?? "").trim()`, so a value of only spaces counts as
  unset. `env("RAZORPAY_PLAN_" + code)` maps to the two settings
  `razorpay_plan_pro` and `razorpay_plan_business`; see security item 8.
- **`undefined` from inherited names.** For a code like `"constructor"`, the
  item from `checkout_item` lacks fields, so the code reads them with `.get()`
  and `UNDEFINED`. That reproduces `"NaN"`, `"PackForge Object"`,
  `"undefined"` and a missing `packCode` in the Razorpay notes.
- **Prisma skipping `undefined` in an update.** If an effect has no
  `planCode` (an inherited plan name), the org's plan is left as it is, as
  Prisma does.

### Oddities kept as-is (each pinned by a test)

1. **An empty payment ref is stored as `""`, not null.** A Razorpay
   `subscription.charged` without a payment entity has `paymentRef` `""`.
   `effect.grant?.refId ?? null` keeps `""`, so the row's
   `(provider, paymentRef)` key is `("razorpay", "")`. Every later such
   event, for any org, then collides and is answered as a duplicate: the org
   paid but is not upgraded. Razorpay normally sends the payment entity with
   this event. Test:
   `test_bug_an_empty_payment_ref_makes_later_unrelated_events_duplicates`.
2. **An inherited plan name in a signed invoice answers 500.** With
   `planCode` `"toString"`, the effect has no amount. TS fails on the ledger
   insert, answers 500 and rolls back, so the gateway retries forever. Python
   does the same; it fails with a KeyError instead of a Prisma error. Test:
   `test_bug_an_inherited_plan_name_answers_500_and_keeps_nothing`.
3. **An inherited pack name reaches the gateway at checkout.** Stripe gets
   `unit_amount=NaN`, product `"PackForge Object"` and `packCode`
   `undefined`. Razorpay gets `"amount":null`. The gateways refuse both. In a
   signed webhook, the same codes are rejected with
   `"paid 49900 paise for undefined, price is NaN"`. Tests:
   `test_bug_an_inherited_pack_name_reaches_the_gateway`,
   `test_inherited_or_empty_codes_in_signed_events_are_rejected`, and the
   checkout fixture.
4. **A subscription without an id** sets `subscriptionRef` to `""` and
   `subscriptionProvider` to null, because `""` is falsy. Test:
   `test_bug_a_subscription_without_an_id_is_stored_as_an_empty_ref`.
5. **A replayed rejected event is reported to Sentry again.** The report
   comes before the row that turns the replay into a duplicate. Test:
   `test_every_outcome_is_recorded_and_its_replay_is_a_duplicate`.
6. **Stripe's HMAC is over the body decoded as UTF-8, not the raw bytes.**
   For a body with invalid UTF-8, a signature over the raw bytes is refused,
   and one over the text with U+FFFD replacements is accepted. Stripe sends
   valid UTF-8, and only the secret's holder can sign. Test:
   `test_stripe_signs_over_the_body_decoded_as_utf8`.
7. **`t` goes through `Number()`.**
   - `t=` is 0, so it is refused as too old.
   - Hex, binary, octal and exponent forms are accepted.
   - The HMAC is over the number printed back, not the header's spelling:
     `t=0x...` is signed as decimal.
   - Only the first `t` part counts; any non-empty `v1` part may match.

   Tests: `test_stripe_signs_over_the_number_not_the_header_spelling`,
   `test_stripe_signature_header_parsing`, and about 520 fixture headers.
8. **A Razorpay signature of only spaces** answers `"signature does not
   match"`, not `"missing ..."`. Test: `test_razorpay_signature`.
9. **Repeated headers are joined with `", "`, as Node does.**
   - Two `Stripe-Signature` headers become one list, and any `v1` in either may
     match.
   - Two `X-Razorpay-Signature` headers never match.
   - Two `X-Razorpay-Event-Id` headers give the event id `"evt_a, evt_b"`,
     used untrimmed.

   Test: `test_signature_headers_are_read_as_node_reads_them`.
10. **Small reading quirks**, all in the parse and checkout fixtures:
    - An expanded `payment_intent` (an object) reads as `""`, so the session
      id becomes the payment ref.
    - The `??` fallback for `parent.subscription_details` applies only to
      null or missing, not `false` or `""`.
    - A gateway error whose `message` is a truthy non-string gives `""` in
      the 502 text.

### Security-relevant differences from the TS code

Everything here was checked against Node; none of it lets an unsigned or
replayed payment through. Items 1 to 3 and 8 refuse something TS accepts.
Items 4 to 7 concern messages, outgoing headers, settings and time limits.

1. **Form-encoded webhooks are refused.** NestJS's `rawBody: true` also keeps
   the raw body of `application/x-www-form-urlencoded` requests, so TS
   verifies and applies a correctly signed JSON event sent with that content
   type. Python answers 400 `"empty webhook body"` (prompt 1, difference 1).
   Stripe and Razorpay send `application/json`. Test:
   `test_webhook_request_checks_in_order`.
2. **A JSON number with more than 4,300 digits answers 500 (shared
   middleware; fixed in the merge, so this is no longer a difference).** Python refuses to convert such a number to
   an int. `parse_json_body` in `app/middleware.py` catches only
   `JSONDecodeError` and `RecursionError`, so this ValueError gets through.
   The API answers 500 and reports it to Sentry before any route runs. TS
   reads the number as Infinity.
   - For webhooks only a gateway-signed body could do this, and gateways send
     no such numbers.
   - **But it affects every JSON route, with or without credentials:** a body
     like `{"a":111...}` (5 KB) gives a 500 and a Sentry event. I did not
     change `middleware.py` (it is outside my files and does not block
     payments). Suggested fix: pass `parse_int` to `json.loads`, as
     `js_json_parse` here does, or turn the ValueError into a 400.

   Test: `test_difference_a_number_over_4300_digits_is_a_500`, now
   `test_a_number_over_4300_digits_is_read_as_infinity`: the event is applied,
   as in TS.
3. **Deep nesting.** Python's parser stops at about 10,000 levels; the
   middleware then answers 400. TS has no such limit (prompt 1, difference
   6). A signed, deeply nested event would be refused.
4. **Gateway keys that cannot go in an HTTP header.**
   - TS: a Latin-1 character (`sk_tést`) is sent, and the gateway answers
     401, giving 502 `"... refused the checkout (HTTP 401) ..."`.
   - TS: a character above U+00FF, or a newline, fails before sending, with
     undici's message (`"Cannot convert argument to a ByteString ..."`,
     `"Headers.append: ... is an invalid header value."`).
   - Python: none of these is sent. All answer 502 `"<Name> unreachable:
     fetch failed"` (httpx encodes header values as ASCII; h11 refuses
     CR, LF and NUL).

   Neither side allows header injection. This needs a misconfigured key.
5. **Outgoing request headers differ.**
   - httpx sends `User-Agent: python-httpx/0.29.0`, `Accept: */*` and
     `Accept-Encoding: gzip, deflate`.
   - Node sends `user-agent: node`, `accept-language: *` and
     `sec-fetch-mode: cors`.

   The method, URL, `authorization`, `content-type` and body are byte for
   byte the same; the checkout fixture checks them. Both follow redirects.
6. **Settings are read once at startup** (prompt 1, difference 11). Rotating
   `STRIPE_WEBHOOK_SECRET` or a gateway key needs a restart. A running Node
   process does not see environment changes either, so the effect is the
   same in production.
7. **Prisma's 5 s transaction limit is not copied** (prompt 6, "The rest of
   authentication", item 1). A delivery waiting on a busy `billing:<orgId>`
   lock answers 500 after 5 s in TS, and the gateway retries. Python waits.
   Test: `test_webhooks_wait_for_the_per_org_billing_lock` (it holds the
   lock for 0.3 s).
8. **`RAZORPAY_PLAN_<code>` exists only for PRO and BUSINESS.** TS reads any
   variable of that name. An inherited plan name such as `"valueOf"` looks up
   `RAZORPAY_PLAN_undefined`. Python answers the same 501 unless an operator
   had set that variable, in which case TS would start a subscription without
   a `planCode` note. Fixture case "razorpay, inherited plan name valueOf".

**Matched exactly, checked against payments.ts with fixtures:**
- signature verdicts for 521 Stripe headers (named edge cases, 64 invalid-UTF-8
  bodies, 400 generated headers) and 47 Razorpay cases;
- secret trimming;
- `Number()` on 74 inputs;
- UTF-8 decoding of 332 byte strings;
- `JSON.parse` acceptance;
- parsing of 99 gateway events;
- 47 checkouts, each with the exact request sent and the answer or error.

**Mutation check.** Each of these breakages makes the payments tests fail:
- no timestamp tolerance;
- comparing lengths only;
- an unchecked Razorpay signature;
- `t` left out of the signed text;
- the payment ref not stored;
- no advisory lock;
- duplicates not caught;
- rejections not stored;
- checkout open to non-Owners.

### AFTER-MERGE(prompt 7)

(Done in the merge: the three ported e2e tests now read through these routes,
as the TS test does. The added tests still read the database, because they
check stored fields that no route returns.)

`GET /billing`, `GET /billing/ledger`, `GET /audit` and `GET /projects` are
prompt 7's. Until they are merged, `tests/test_api_payments.py` reads the
same facts from the database:
- `first_sight()`: `ensure_user` in place of the TS test's first
  `GET /billing`;
- `credits()`: `GET /billing` → `credits`;
- `billing()`: `GET /billing` → `planCode`, `subscriptionProvider`,
  `credits`;
- `ledger_rows()`: `GET /billing/ledger`;
- `audit_rows()`: `GET /audit`;
- in the Stripe e2e test, the "4xx is not reported to Sentry" check uses
  `POST /billing/checkout` without credentials instead of `GET /projects`;
- in the checkout e2e test, the pack codes come from `CREDIT_PACKS` instead
  of `GET /billing` → `creditPacks`.

### Tests and fixtures

- `tests/test_payments.py` (869 tests, no database): fixture replay plus the
  rules one by one. It covers:
  - tampered body, wrong secret, ±300 s edges, several `v1` values, odd
    spacing, missing or non-numeric `t`;
  - Razorpay case, length and `sha256=` variants;
  - constant-time compare and its length short-cut;
  - form encoding, redirects, and the time limit covering the whole call.
- `tests/test_api_payments.py` (25 tests, database):
  - the three e2e tests, ported;
  - tampered body, wrong secret, expired and future timestamps over HTTP;
  - replay under a new event id (both gateways);
  - 8 concurrent deliveries of one event, half of them under a forged
    Razorpay event id, with exactly one applied;
  - 6 concurrent payments for one org, giving one consistent ledger chain;
  - the per-org lock;
  - what is recorded and audited for each outcome;
  - the order of checks, header handling, the oddities and the differences
    above;
  - checkout through a mock gateway.
- `tests/test_payments_fixtures.py` regenerates the fixture and compares it
  byte for byte. It is skipped without Node 22.18+.
- `tools/dump_payments_fixtures.mjs` runs `apps/api/src/payments.ts` itself.
  `@nestjs/common` is replaced by a stand-in `HttpException`. Regenerate
  from the repository root with
  `node backend/tools/dump_payments_fixtures.mjs`. Its network cases use
  localhost only: a refused port, a server that never answers (with
  `AbortSignal.timeout` shortened to 200 ms), and one that stalls the body.

### Unsure

- **Authorization on a cross-origin redirect.** I believe both fetch (Fetch
  standard) and httpx drop the `Authorization` header there. I did not check
  it against the Node version used in production. The gateway URLs are fixed,
  so only Stripe or Razorpay could redirect.
- **The real 20 s limit is not exercised.** The fixture and the tests use a
  short limit to check the message and that the limit covers the body read.
- **Whether Razorpay ever sends `subscription.charged` without a payment
  entity.** If it does, oddity 1 matters and should be fixed: store null for
  an empty ref.

## Merging prompts 7, 8 and 9

The three prompts ran in parallel, each in its own worktree on top of the
groundwork commits, and were cherry-picked in order 7, 8, 9. The only
conflicts were the expected ones: the `include_router` lines in `app/main.py`,
the appended sections here, and the `app/services/` and `app/work/` rows in
README.md.

### The route test checked nothing until now

`tests/test_route_auth.py` (groundwork) looked for `APIRoute` objects on
`app.routes`. Since FastAPI 0.13x, `include_router` does not copy a router's
routes there any more: it adds one wrapper per router, which works out the
final paths and dependencies when asked. So the test found no routes and
passed without checking anything, and each prompt's "test_route_auth passes"
meant nothing. It now walks the routes with `fastapi.routing.iter_route_contexts`
and fails if it sees fewer than the TS API has. It also compares the app with
the TS source of `apps/api/src/*.controller.ts`:
- the same routes, method and path, no more and no fewer (jobs.controller.ts,
  prompt 10, excepted);
- the same `@Public()` routes, and authentication on every other one;
- the same success status: `@HttpCode(n)`, or NestJS's default of 201 for
  POST and 200 otherwise. FastAPI's default is 200 for everything, so a
  missing `status_code=201` would have been easy to miss.

All 57 routes passed every check once the walk worked. Adding an unguarded
route to a router was confirmed to fail the test.

### Groundwork gaps fixed

1. **One issue per bad number, at the field's path.** `ZNumber` and
   `ZFinite` (`app/zod.py`) were a `StrictInt | StrictFloat` union, and
   Pydantic reports a failed union once per member (`params.L.int`,
   `params.L.float`). They are now one validator, so a string gives one issue
   at `params.L` with zod's own message, "Expected number, received string".
   Limits such as `Field(gt=0)` behave exactly as before, checked case by
   case, Infinity included. Checked against zod 3.25.76: `.positive()`
   accepts Infinity and `.max(100)` refuses it. The docstring in `zod.py`
   had said comparisons refuse it; corrected.
2. **Request bodies read only the camelCase names.** Request models now
   derive from `ApiIn` (`app/schema.py`), which turns off
   `validate_by_name`, so `unit_price_inr` is an unknown key and the request
   gets 400, as with zod. `ApiModel` keeps `validate_by_name=True`, because
   domain code builds models by field name (turning it off everywhere broke
   three test modules at import). `tests/test_route_auth.py` checks that every
   model reachable from a request body, nested ones included, is an `ApiIn`.
   It also checks that any field name with a letter after a digit has an
   explicit alias, because `to_camel("point3d")` is `"point3D"` (the trap
   prompt 7 found). `AnchorIn.point3d` is the only such field in the app.
3. **Integers are read as JavaScript reads them.** `parse_json_body`
   (`app/middleware.py`) now passes `parse_int`: up to 15 digits an integer
   is exact; past that it becomes the nearest double, kept as a Python int
   (9007199254740993 becomes 9007199254740992), and one too big for a double
   is Infinity. Node gives the same values. `-0` stays a negative zero. This
   fixes both the 400-digit `baseSeed` gap (prompt 7) and the 500 on any JSON
   body with more than 4,300 digits (prompt 9, difference 2), which an
   anonymous client could trigger on every route. The webhook route's own
   `js_json_parse` already handled big numbers and was left alone.

### Other changes

- **Tests use the real routes.** `tests/design_setup.py` (prompt 8):
  `make_design` and `add_version` now go through `POST /projects`,
  `POST /projects/:id/designs` and `POST /designs/:id/versions`, as
  `makeDesign` does. `credits`, `audit_events` and `funnel_counts` read
  `GET /billing`, `GET /audit` and `GET /analytics/funnel`. In
  `tests/test_api_payments.py` (prompt 9), the three ported e2e tests read
  through `GET /billing`, `GET /billing/ledger` and `GET /audit`, and check
  that `GET /projects`'s 401 is not reported to Sentry, as the TS test does.
  The tests prompt 9 added still read the database, because they check stored
  fields no route returns (`subscriptionRef`, rejected webhook rows).
- **One `run_inline`.** Prompts 7 and 8 each wrote the same helper
  (`_run_inline` in `catalog.py`, `run_inline` in `production.py`). It now
  lives in `app/work/__init__.py`.

### Still open (questions for the owner)

- **Repeated query parameters** (`?from=a&from=b` on `/diff`): TS answers 500,
  because Express makes a list and Prisma refuses it; FastAPI uses the last
  value. Kept as Python behaves (prompt 7, difference 1).
- **The engine bridge being down is a 500.** TS has no bridge, so there is no
  TS status to copy. A 503 would be a new status (prompts 7 and 8).
- **Prisma's 5-second transaction limit is not copied.** TS answers 500 after
  waiting 5 s for a busy billing lock; Python keeps waiting (prompt 9,
  difference 7).
- **The empty Razorpay payment ref** (prompt 9, TS bug kept): once any event
  stores `""` as the payment ref, every later such event, for any org, is a
  duplicate, so a paying org would not be upgraded. Whether Razorpay ever
  sends `subscription.charged` without a payment entity decides how urgent
  this is.
- **The job queue tests need Redis** (prompt 10): `tests/test_jobs_redis.py`
  and the two queue tests in `tests/test_e2e.py` have not run, because this
  machine has no Redis. (Since run: see "Testing with Redis" at the end.)


---

## Prompt 10: job queue, progress socket, S3, Sentry

Ported `work.ts` (runRender), `jobs.ts`, `worker.ts`, `jobs.socket.ts`,
`jobs.controller.ts`, `storage.ts` and `sentry.ts`. `prepress.ts` and
`registry.ts` were already ported in prompt 8 (`app/services/`).

### Where it went

| TS | Python |
|---|---|
| `jobs.ts` (`Jobs`) | `app/jobs/queue.py` (`Jobs`) |
| `jobs.socket.ts` | `app/jobs/socket.py`; the 404 for other upgrade paths is in `app/middleware.py` |
| `jobs.controller.ts` | `app/routers/jobs.py` (routes 38-40); `respond` is in `app/jobs/__init__.py` |
| `work.ts` `runRender` | `app/work/render.py` |
| `worker.ts` | `app/worker.py` (`python -m app.worker`) |
| `storage.ts` | `app/services/storage.py` |
| `sentry.ts` `initSentry` | `app/sentry.py`; the 5xx filter was already `report_server_error` (prompt 1) |

`POST /ai/directions` and `POST /designs/:id/exports` now go through
`Jobs.run` too, and answer 202 when queued.

### How TypeScript ideas map to the Python code

**BullMQ → arq.** Nothing in arq matches BullMQ one-to-one:

| BullMQ | here |
|---|---|
| queue `packforge-jobs` under prefix `QUEUE_PREFIX` | arq queue `<QUEUE_PREFIX>:packforge-jobs:queue` (a Redis sorted set) |
| `attempts: 1` | `max_tries=1`, `retry_jobs=False` |
| `removeOnComplete: 24 h`, `removeOnFail: 7 days` | `keep_result` 24 h; after a crash the result is given 7 days (`Jobs._job_ended`) |
| `job.updateProgress(p)` | a key `<prefix>:packforge-jobs:progress:<id>` plus a pub/sub message |
| `QueueEvents` (a Redis stream every process reads) | the pub/sub channel `<prefix>:packforge-jobs:job-events`; every API process listens |
| `job.waitUntilFinished(events, ms)` | a future that the listener resolves; `asyncio.wait` with QUEUE_WAIT_MS |
| `job.getState()` | arq's status in BullMQ's words: queued → `waiting`, in progress → `active`, deferred → `delayed`, done → `completed` / `failed` |
| the processor's return value | the job function's return value (the `{ok, ...}` outcome) |
| `worker.on("failed")` → Sentry | the job function reports the crash, then re-raises so arq records it |

**What crosses Redis is JavaScript JSON.** Job data and results are written
with `js_stringify` and read with `js_json_parse`, so they change exactly as
BullMQ's `JSON.stringify`/`JSON.parse` changes them: `Infinity` arrives as
`null`, `45.0` as `45`. arq's default would be pickle, which runs code from
Redis while reading. The caller's `RequestCtx` travels as its camelCase dict.

**Telling completed from failed.** arq calls `after_job_end` once the result is
saved, but does not say how the job ended. The job function sets a flag in
arq's per-job `ctx` when it returns; no flag means it crashed. Jobs that end
without running (expired, or claimed again after a worker died) go through
`finish_failed_job`, which `_Worker` overrides to send their "failed" event.

**The socket.** Node's `ws` calls back per message and the TS code chains
promises to keep them in order. Here one task reads messages and handles them
one at a time. All sends go through a queue per client, drained by one writer
task, so messages leave in the order they were made (reader, job events and
the auth timer all send). `ws.readyState !== OPEN` became a `closing` flag:
after a close is queued, later sends are dropped, as in Node.

**Upgrades on other paths.** Node gets the raw upgrade request and writes
`404 Not Found` itself. An ASGI app can answer an upgrade with an HTTP response
only through the `websocket.http.response` extension, which uvicorn has.
Starlette alone would answer 403.

**Frame limit and pings are server settings.** `ws` takes `maxPayload` and the
TS code pings every 30 s. Here both belong to uvicorn: `ws_max_size=16384`,
`ws_ping_interval=30`, `ws_ping_timeout=30` (`SOCKET_OPTIONS` in
`app/__main__.py`). **Run the API with `python -m app`**, or pass those
options. Started any other way, the socket has no 16 KB limit and no pings.

**S3.** The AWS SDK v3 client becomes a boto3 client. boto3 blocks, so every
call runs in a worker thread (`asyncio.to_thread`). Presigned links use
Signature Version 4, as the AWS SDK does.

### Differences from the TS code

1. **Job ids are 32-character hex (uuid4)**, not `"1"`, `"2"`, …
   CONTRACT.md section 6 allows any id matching the socket's pattern.
2. **Events use Redis pub/sub, not a stream.** A stream can be read again
   after a dropped connection; pub/sub messages sent while an API process is
   disconnected are lost. Then a waiting request answers 202 after
   QUEUE_WAIT_MS instead of the result, and a socket subscriber misses its
   final message (GET /jobs/:id still has the answer).
3. **Jobs time out after 1 hour.** BullMQ has no limit: a running job renews a
   lock. arq has no lock to renew. It marks a job "in progress" for its timeout
   plus 10 s, and after that another worker could take it again. A job still
   running after an hour is cancelled and fails.
4. **A job whose worker died fails; BullMQ would run it again once.** BullMQ
   notices the stalled job after about 30 s and runs it once more. arq notices
   only when the in-progress mark expires (about an hour), then fails the job
   with `max 1 retries exceeded`. This matches "each attempted once" in the
   prompt.
5. **A queued job no worker takes within a day expires** (arq's
   `expires_extra_ms`); BullMQ keeps it waiting forever.
6. **No limit of 1000 kept results.** BullMQ also drops completed jobs beyond
   the newest 1000; arq keeps each result for its 24 hours.
7. **Workers poll every 0.1 s.** BullMQ blocks on Redis until a job arrives.
   arq asks Redis for jobs ten times a second per worker, which adds up to
   0.1 s before a job starts.
8. **`QUEUE_PREFIX` covers our keys, not arq's.** arq names its own keys
   `arq:job:<id>`, `arq:result:<id>`, `arq:in-progress:<id>` and
   `arq:retry:<id>`, without a prefix. Ids are random, so stacks never collide,
   and `GET /jobs/:id` checks that a job belongs to this queue. **Python and TS
   never take each other's jobs**, even on the same Redis with the same prefix.
   Jobs still queued on the TS API at cut-over are not run by the Python
   workers (prompt 12).
9. **`failedReason` is Python's `str(exception)`**, so crash messages read
   differently: a `KeyError` says `'x'` where Node would say something else.
10. **Redis down at boot: the API refuses to start** after arq's 5 tries,
    about 5 s. With ioredis, the TS API waits until Redis is reachable.
11. **The socket's final messages for different clients go out in parallel**,
    not one client after another. Each client still gets its messages in order.
12. **Dead socket clients are closed by uvicorn**: 30 s after a ping goes
    unanswered, with 1011 "keepalive ping timeout". TS terminates them at the
    next 30 s tick. Both close them within 30-60 s.
13. **Sentry's FastAPI integration is off.** It would report 5xx a second
    time. One consequence: `SENTRY_TRACES_SAMPLE_RATE` traces no HTTP requests
    here, while `@sentry/node` traces them automatically. arq's own log of a
    crashed job is not sent to Sentry, because the job already reported it.
14. **Failures that arq decides on its own** (expired, max retries) send a
    "failed" event but no Sentry report. BullMQ's `failed` event reported
    stalled jobs too.

### Oddities kept as-is (each pinned by a test)

- A message that is the JSON text `null` crashes the TS handler
  (`null.type`), which closes the socket with 1011 "internal error". Same here
  (`test_null_crashes_the_handler_and_closes_with_1011`).
- The credit check before queueing takes no lock. A FREE org can queue four
  direction sets (10 credits each) with 30 credits; the fourth fails in the
  worker with 402 (`test_job_progress_over_websocket_with_a_separate_worker`).
- `POST /ai/artwork` does not check the AI provider settings before queueing,
  while `/ai/directions` does. A misconfigured provider fails inside the job.
- A job whose outcome was an HTTP error is "completed" for the queue (kept
  24 hours, its event is `completed`), but GET /jobs/:id and the socket report
  it as `failed` with that status.
- An HTTP error raised inside a job comes back in shape B, even when it was
  shape A where it was raised (CONTRACT.md section 6).
- `GET /exports/:id/download` names the file after the last part of the
  storage key, and returns the id from the URL.

### Other changes

- `js_json_parse` and `JsonSyntaxError` moved from `app/services/payments.py`
  to `app/domain/shared/js.py`, for the socket and the queue. It reads
  integers as JavaScript does at parse time (`js_json_integer`, which the body
  middleware now shares). Before, the payments copy kept big integers exact
  and left the conversion to its readers. All payment tests, including the
  Node-recorded fixtures, pass unchanged.
- The test helper `fake_engine_app` (test_api_catalog.py) also swaps the
  engine client inside `Jobs`, which keeps its own reference.
- `test_route_auth.py` now also checks `jobs.controller.ts`: no TS controller
  is left unported.

### Tests

- `tests/test_api_jobs.py`: routes 38-40 without Redis. It has the TS test
  "without REDIS_URL renders run inline and /jobs is not available", plus the
  artwork answer, charge and audit, the check order, body rules, provider
  failure (502), the download errors and a download link through the S3 stub.
- `tests/test_job_socket.py`: the socket on a real uvicorn server. It has the
  TS test "job socket: auth is required and inline mode has no jobs to
  follow", plus a test for each rule in CONTRACT.md section 7: 404 paths, the
  16 KB limit, the auth timeout, 4401 and 1011 closes, header picking,
  non-object messages, channel names, snapshot/progress/final, a job that ends
  during the org check, 50 subscriptions and errors reported to Sentry.
- `tests/test_jobs_redis.py`: a crash (500, kept 7 days), retention and
  `QUEUE_PREFIX` isolation, and an HTTP error inside a job. The two TS queue
  tests ("job queue (BullMQ) and S3 storage…", "job progress over WebSocket,
  with the work done by a separate worker process"; the worker is
  `app.worker.run`) were here at first and moved to `tests/test_e2e.py` in
  prompt 11. **They all need Redis and were skipped here: this machine has no
  Redis.** They have not run yet. (Since run: see "Testing with Redis" at the end.)
- `tests/test_storage.py` (S3 against `tests/s3stub.py`) and `tests/test_sentry.py`.
- `tests/server.py` runs the app under uvicorn inside the test's event loop.
  The in-process httpx client can neither open WebSockets nor run the
  lifespan, where Redis connects.

### Unsure

- **The queue has not run against Redis.** All of `app/jobs/queue.py` that
  talks to Redis is unverified until `tests/test_jobs_redis.py` and the queue
  tests in `tests/test_e2e.py` run. (Since run: see "Testing with Redis" at the end.)
- Whether pub/sub (difference 2) is good enough, or the events should move to
  a Redis stream as BullMQ uses.
- Whether a 1-hour job limit (difference 3) suits the slowest real exports
  (PDF/X-4 through prepress) and AI renders.
- S3 was tested against a stub that checks no signatures. The signed requests
  have the right form, but no real S3 (or S3Mock) has accepted them yet.

## Prompt 11: the TS end-to-end tests, and Playwright against FastAPI

### The e2e port (`tests/test_e2e.py`)

`apps/api/test/e2e.test.mjs` has **19 tests, not 21**. The prompt's count
matches searching the file for the text `test(`, which also finds two regex
calls (`/^(STRIPE_|…)/.test(k)` and `/JSON/.test(m.message)`). All 19 are in
`tests/test_e2e.py`, in the same order, with the same steps and assertions.
17 pass here; the 2 queue tests skip because this machine has no Redis. (Since run: see "Testing with Redis" at the end.)

It runs the way the TS file does, unlike the per-area ports from earlier
prompts:

- **One API on a real port for the whole file** (the `main` fixture), started
  with its lifespan, called over real HTTP and real WebSockets. The earlier
  ports call the app in-process and get a fresh schema per test.
- **One database schema for the whole file**, `api_test_py`, dropped and
  rebuilt at the start of each run and left in place afterwards so a failed
  run can be inspected (the TS file does the same with `api_test`). The
  tests share it the way the TS tests do: each uses its own user and org ids,
  and they rely on file order (the marketplace test expects to make the only
  factory).
- **The schema is built with `alembic upgrade head`**, the command production
  runs from prompt 12, where the TS file runs `prisma migrate deploy`.

| TS test | `tests/test_e2e.py` | earlier, deeper port |
|---|---|---|
| health is public; everything else needs auth | `test_health_is_public_everything_else_needs_auth` | test_api_catalog.py |
| dev-header auth is refused when not enabled and in production | `test_dev_header_auth_is_refused_when_not_enabled_and_in_production` | test_api_catalog.py |
| catalog, dieline and cost endpoints wrap the packages | `test_catalog_dieline_and_cost_endpoints_wrap_the_packages` | test_api_catalog.py |
| AI directions spend credits and stop at zero with 402 | `test_ai_directions_spend_credits_and_stop_at_zero_with_402` | test_api_catalog.py |
| design versions are append-only and guarded against stale parents | `test_design_versions_are_append_only_and_guarded_against_stale_parents` | test_api_designs.py |
| export gate: compliance approval + preflight, and PDF/X-4 via the prepress service | `test_export_gate_compliance_approval_preflight_and_pdfx4_via_prepress` | test_api_production.py |
| review trail: comments, approvals, Viewer cannot approve | `test_review_trail_comments_approvals_viewer_cannot_approve` | test_api_designs.py |
| reorder forks a new head from a pinned version | `test_reorder_forks_a_new_head_from_a_pinned_version` | test_api_designs.py |
| FREE plan allows 3 projects, then 402 | `test_free_plan_allows_3_projects_then_402` | test_api_designs.py |
| marketplace: verify needs both gates, then RFQ -> quote -> sample -> order -> escrow | `test_marketplace_verify_needs_both_gates_then_rfq_quote_sample_order_escrow` | test_api_marketplace.py |
| only a platform admin can grant credits | `test_only_a_platform_admin_can_grant_credits` | test_api_billing.py |
| AUTH_MODE=clerk verifies session tokens and maps org and role | `test_auth_mode_clerk_verifies_session_tokens_and_maps_org_and_role` | test_auth.py |
| Stripe webhooks: signature checked, replays idempotent, credits and plan updated | `test_stripe_webhooks_signature_checked_replays_idempotent_credits_and_plan_updated` | test_api_payments.py |
| Razorpay webhooks: signature checked, replays idempotent even under a new event id | `test_razorpay_webhooks_signature_checked_replays_idempotent_even_under_a_new_event_id` | test_api_payments.py |
| checkout: Owner only, validated, 501 without gateway keys | `test_checkout_owner_only_validated_501_without_gateway_keys` | test_api_payments.py |
| job queue (BullMQ) and S3 storage for exports and renders | `test_job_queue_and_s3_storage_for_exports_and_renders` (needs Redis) | — (moved here from test_jobs_redis.py) |
| without REDIS_URL renders run inline and /jobs is not available | `test_without_redis_url_renders_run_inline_and_jobs_is_not_available` | test_api_jobs.py |
| job socket: auth is required and inline mode has no jobs to follow | `test_job_socket_auth_is_required_and_inline_mode_has_no_jobs_to_follow` | test_job_socket.py |
| job progress over WebSocket, with the work done by a separate worker process | `test_job_progress_over_websocket_with_the_work_done_by_a_separate_worker` (needs Redis) | — (moved here from test_jobs_redis.py) |

The earlier ports stay: they carry checks the TS file does not make. The two
queue tests moved instead of being copied, because both copies would have
been the same code and neither has run.

### Where it differs from the TS file

1. **Changed settings start a second API.** The TS test sets `process.env`
   mid-test, and the TS API reads it on every request. The Python API reads
   its settings once at startup (prompt 1, difference 11), so for AUTH_MODE,
   NODE_ENV, PREPRESS_URL, REGISTRY_LOOKUP, CLERK_JWT_KEY and the webhook
   secrets the test starts another API with those settings on the same
   database (`stack.server(...)`) and sends those requests there.
2. **`AUTH_MODE=""` is `auth_mode=None`.** An empty variable counts as unset
   here, so None is what the API would get from `AUTH_MODE=`.
3. **The registry check outside an API.** The TS test imports
   `registryLookup()` and calls it with the request body. The Python
   `registry_lookup(settings).lookup()` takes something with the Factory row's
   attributes (`gstin`, `udyam_reg`, `legal_name`), so the test passes a
   `SimpleNamespace` built from the same values.
4. **Sentry is reset after the Stripe test.** `Sentry.close()` in Node leaves
   the SDK off; in Python a closed client still counts as set up, so the test
   also clears it (`stop_sentry`), or every later `init_sentry` in the run
   would refuse to start. Python's SDK compresses what it sends; the Sentry
   stand-in (`tests/stubs.py`) decompresses before looking for the message.
5. **The upgrade-header socket check waits for the error, then compares.**
   The TS test polls for up to 2 s until two messages arrived. The result is
   the same assertion on the same two messages.
6. **The worker is `app.worker.run` in the test's process**, as the TS test
   runs `NestFactory.createApplicationContext` in its own process.
7. **S3 is the stand-in from `tests/s3stub.py`.** The TS queue tests also
   need S3Mock from docker-compose and skip without it. Here only Redis is
   required.

### Test helpers that moved

- The prepress stand-in moved from `test_api_production.py` to
  `tests/stubs.py`, next to the new Sentry stand-in.
- `redis_url` and `s3` are now fixtures in `conftest.py`, and `s3_settings`
  is in `tests/s3stub.py`, so both queue test files share them.
- `test_db_migrate.py` listed tables from every schema in the database. It
  failed as soon as another schema (here `api_test_py`) had an
  `alembic_version` table. It now looks only at its own schema.

### A prompt 10 slip fixed

`app/worker.py` trimmed spaces before comparing REDIS_URL and QUEUE_WORKER;
worker.ts compares the raw values (`!REDIS_URL`, `QUEUE_WORKER === "off"`),
and so does the API's own in-process worker check. With `QUEUE_WORKER="off "`
the Python worker refused to start where the TS one runs. It now compares
exactly as worker.ts does. The start-up checks had no test; they have two now
(test_api_jobs.py).

### Playwright (apps/web/e2e) against FastAPI

**How it ran.** FastAPI from `python -m app` on port 4400 (AUTH_MODE=
dev-headers, the engine bridge, a fresh `playwright` schema built with
Alembic, no Redis); the web app from the Playwright config's own `pnpm dev`
with `API_URL=http://127.0.0.1:4400` and no Clerk keys, so it sends dev
headers. The web app's locked dependencies were installed with
`pnpm install --filter @packforge/web...`; apps/web itself is unchanged.

**Result: all 20 tests pass (37 s, Chromium). No failures to report.**

**But none of them reached the API.** FastAPI's access log shows no request
at all during the run. Every spec either answers `/api/*` and `/api/ws` in the
browser (`page.route`, `page.routeWebSocket`), or visits pages that call no
API (the landing page, the offline editor at `/design/edit`, the 3D viewer).
So the suite passes against any backend, or none, and says nothing about
whether the web app works with FastAPI.

**A live check instead: `tools/web_live_check.mjs`.** The same Chromium and
dev server with no mocks, every call going through the `/api` rewrite to
FastAPI: create a project and a design with sample copy, run preflight, run
and approve the compliance check, export an SVG, post and resolve a comment,
approve the version, look for factories, open billing and factories, generate
AI directions from the brief, generate one panel's artwork in the editor, and
open the job socket through `/api/ws`. **14 of 14 steps passed: 80 API calls,
none with a 4xx or 5xx, no browser errors.** Credits went 30 → 25 (SVG
export) → 15 (directions) → 13 (artwork), as in the TS API. Each run uses a
new dev user and org, so it can be repeated on the same database.

Not covered yet: the queued path. Without Redis every job runs inline, so the
web app's 202 + socket progress + polling code has run against FastAPI only
up to "the socket answers `ready`". Run the live check again with REDIS_URL
set once Redis is installed. (Since run: see "Testing with Redis" at the end.)

### For Daksh (frontend; nothing here blocks the switch)

1. **The Playwright suite never calls the API** (above). It tests the web
   app's own logic well, but a broken or missing backend would not fail it.
   Worth adding a live spec, gated by an environment variable and run in CI
   against a real API. `backend/tools/web_live_check.mjs` is a starting point:
   its steps and selectors are taken from the pages as they are now.
2. **`PF_E2E_LIVE` does nothing.** `e2e/north-star.spec.ts` says
   "Route-mocked; PF_E2E_LIVE=1 for full-stack", but no code reads that
   variable, so there is no full-stack mode. Either implement it (item 1) or
   drop the comment.
3. **Not checked: WebSockets through Vercel.** The job socket connects to
   `/api/ws` on the web app's own origin and relies on the `/api` rewrite to
   pass the upgrade on. `next dev` does (checked above). Whether Vercel's
   rewrite to an external API_URL does could not be tested here. If it does
   not, the web app falls back to polling `/jobs/:id` (`ai-generation.spec.ts`
   covers that fallback), so progress is coarser but jobs still finish. This
   is the same with the TS API, so it is not a porting difference; prompt 12,
   which documents the API_URL change, should confirm it.

### Unsure

- The two queue tests in `tests/test_e2e.py` have not run (no Redis), like
  the rest of the Redis-backed code from prompt 10. (Since run: see "Testing with Redis" at the end.)
- The e2e test builds its schema with Alembic, not Prisma's SQL. The two are
  shown equal by test_db_schema.py, so this should not matter, but it is a
  change from what the TS file does.

## Prompt 12: production deployment

The runbook for Daksh is [DEPLOY.md](DEPLOY.md). This section records what was
built, where it departs from the prompt, and why.

| Prompt asked for | Where |
|---|---|
| Dockerfile with uvicorn workers | `Dockerfile` (+ `Dockerfile.dockerignore`); `WEB_CONCURRENCY` setting, passed to `uvicorn.run` in `app/__main__.py`; the image sets 2 |
| a separate arq worker command | `python -m app.launch worker` (the existing `app/worker.py`, with the engine bridge beside it) |
| Railway config running migrations before deploy | root `railway.toml`: `preDeployCommand = ["python -m app.db.migrate"]` |
| a backend service in docker-compose.yml | profile `backend`: `backend-db`, `backend-migrate`, `backend`, `backend-worker` |
| CI: pytest against Postgres and Redis | `ci.yml` job `backend`: Redis service, `TEST_REDIS_URL`, Node 22; new job `backend-image` |
| deploy.yml deploys backend/ | `deploy-api` builds `backend/Dockerfile` (via railway.toml); new `deploy-worker`, skipped until set up |
| document the API_URL change | DEPLOY.md, "API_URL on Vercel" |

`apps/api` is untouched; its CI jobs (`api-e2e`, `api-image`) still run.

> **Later (2026-12-09):** the `railway.toml` and `deploy.yml` changes in this
> table were moved out of the backend pull request into their own, branch
> `feat/switch-api-to-python`. Merging the backend now leaves production on
> the TS API; the switch is merged separately, once the checks in DEPLOY.md
> ("Before merging") are done.

### Where this departs from the prompt, and why

1. **`python -m app.db.migrate`, not a bare `alembic upgrade head`.** The
   production database was built by Prisma. A bare `alembic upgrade head` there
   would run the first migration's `CREATE TABLE`s and fail on "relation
   already exists". `app.db.migrate` stamps the database at Prisma's newest
   migration once, then runs `alembic upgrade head` itself (prompt 2).
2. **Railway has deprecated `railway.toml`.** Found while writing this: its
   documentation (read 2026-12-05) says "New services cannot opt into Config as
   Code" and "Existing Config as Code files stop being read on 2027-01-01 (hard
   cutoff)", in favour of Infrastructure as Code (`.railway/railway.ts`). So:
   - The Python API is deployed **into the existing service `packforge-api`**,
     the only one that still reads `railway.toml`. A new service for it, which
     the prompt's "API_URL change" suggests it expected, could not use the
     file at all. Consequence: `API_URL` on Vercel does not change; DEPLOY.md
     explains when it would.
   - The worker, which needs a new service, is configured in the dashboard
     (DEPLOY.md lists the settings). `deploy-worker` runs only once the
     repository variable `RAILWAY_WORKER_SERVICE` names it, so the deploy does
     not fail before the service exists.
   - Moving to Infrastructure as Code before 2027-01-01 is left to Daksh: it
     writes `.railway/`, outside the files this prompt may change, and needs
     Railway access (`railway config migrate` generates the file from
     `railway.toml`, then `cutover`).
3. **The engine bridge runs inside each container.** It listens on 127.0.0.1
   with no authentication (prompt 5), so it cannot be its own Railway service.
   The image includes Node and the bridge's files, and the command is
   `python -m app.launch api|worker`. `app/launch.py` starts the bridge, waits
   for its "listening" line, starts the API or worker, and stops them in the
   right order. Why not a shell script, tini or supervisord: the order matters
   (the API must stop first, since the requests it finishes may call the
   engine). Either process dying must take the container down. The bridge must
   not see the API's secrets. All three are easy to get subtly wrong in shell,
   and in Python they are tested (`tests/test_launch.py`).
4. **The build context is the repository root**, because the bridge needs
   `services/` and `packages/`. The root `.dockerignore` leaves out
   `services/`, so `backend/Dockerfile.dockerignore` (which Docker's BuildKit
   uses instead for this Dockerfile) lists the files to keep. `backend/.dockerignore`
   is deleted: it applied only to a `backend/` context.
5. **`WEB_CONCURRENCY` is new.** The TS API was one Node process. Before
   allowing more, the app was checked for state that separate processes would
   split. The only per-process state is the Clerk JWKS cache, which each
   process can keep separately. Inline jobs keep no job table. Queued jobs'
   events reach every process through Redis. Advisory locks are in Postgres.
   uvicorn 0.55 restarts a worker process that dies.
6. **Local compose uses its own database** (`packforge_backend`): the Python
   migrations create tables in an empty database, and `prisma migrate deploy`
   must never see such a database (prompt 2).

### How TS idioms map here

| TS | Python |
|---|---|
| `node apps/api/dist/main.js` (one process) | `python -m app.launch api` → bridge + `python -m app` (`WEB_CONCURRENCY` uvicorn processes) |
| `node dist/worker.js` (`pnpm worker`) | `python -m app.launch worker` → bridge + `python -m app.worker` |
| `prisma migrate deploy` (pre-deploy) | `python -m app.db.migrate` |
| `node:22-alpine` image, built with pnpm | `python:3.12-slim-bookworm` + uv; Node's binary copied from `node:22-bookworm-slim` (Debian's own nodejs is too old for the bridge, and Alpine's binary would not run on Debian) |

Also new in the image: it runs as an unprivileged user (uid 10001), and our
code is compiled to bytecode at build time because that user cannot write it.

### Checked here

- **The image's file list**, without Docker (not installed here). The `/srv`
  tree the Dockerfile builds was recreated by copying the same files, and
  `python -m app.launch api` was run from it in production mode with
  `WEB_CONCURRENCY=2`. Results: `/health` ok, `/templates` answered through the
  bridge (so the five packages and their `package.json` files are enough, with
  no `node_modules`), dev headers were refused, and SIGTERM stopped
  everything in 0.55 s with exit code 0.
- `tests/test_launch.py`:
  - order and exit codes on SIGTERM, Ctrl-C, a dying bridge, a dying API, a
    bridge that never gets ready;
  - the bridge's environment holds no secrets;
  - the worker's refusals happen before Node starts;
  - a remote `ENGINE_BRIDGE_URL` is refused;
  - the real API with two processes and the real bridge;
  - the real worker (skipped here: no Redis; since run, see "Testing with
    Redis" at the end).
- The compose file's create-database command was run twice against Postgres
  (it creates the database, then does nothing). The YAML merges were checked
  with a YAML parser. `docker compose` itself was not run.

### For Daksh

- **Before 2027-01-01**, move `packforge-api` (and the worker) to Railway's
  Infrastructure as Code (DEPLOY.md, last section). Otherwise the first deploy
  after that date builds without the Dockerfile path and skips the migrations.
- Merging deploys Python into `packforge-api`. The TS API stays one Railway
  Rollback away for the week (DEPLOY.md). During that week, schema changes
  still go through Prisma.
- Connection budget (see "Deploy fixes after prompt 12" at the end for the limits and the new `connection_limit`): up to 15 connections per API process and per worker
  (DEPLOY.md, "Settings"). Check Supabase's limit before merging.
- The first CI run will be the first time three things run:
  - the Redis tests (since run here against Valkey, see "Testing with Redis";
    CI's `redis:7-alpine` is still their first run on Redis itself);
  - the image build;
  - the bridge and fixture tests on Node 22 (only Node 26 has been used here).

### Unsure

- **The image has never been built** (no Docker here). The `backend-image`
  CI job is the first real build. A mistake in the Dockerfile itself (not
  in the file list, which was checked) shows up there.
- **Whether Railway's builder honours `backend/Dockerfile.dockerignore`.**
  Docker's BuildKit does. Railway's documentation does not name its builder or
  mention ignore files. If Railway only reads the root `.dockerignore`, the
  build fails on the `COPY services/engine-bridge/...` line (loudly, nothing
  deployed). (Partly answered: Railway builds with BuildKit; see "Deploy fixes after prompt 12" at the end.)
- **Whether a new Railway service reads the root `railway.toml` anyway.**
  The documentation says new services cannot opt in. It also says that a
  `railway.toml` at the repository root is read when a service has no
  config-file path set. If the worker service reads it, it starts the API
  instead. DEPLOY.md step 5 says how to spot that. (Answered: assume it does;
  the worker now comes after the move off `railway.toml`; see "Deploy fixes after prompt 12" at the end.)
- `RAILWAY_DOCKERFILE_PATH` as the way to set the worker's Dockerfile path is
  from memory, not from the pages read. The Build settings field does the same.
  (Answered: it is in Railway's variables reference; see "Deploy fixes after prompt 12" at the end.)
- Whether `railway up --ci` waits for the API's pre-deploy migration before
  `deploy-worker` starts. If not, the worker may briefly run against the old
  schema. That matters only on a deploy that adds a migration. (Answered: it
  waits, and fails the job if the deploy fails; see "Deploy fixes after prompt 12" at the end.)
- **Railway's default draining time** is not documented. 330 s is suggested for
  the worker. (Answered: the default is 0; `railway.toml` now sets 330 s for the
  API too; see "Deploy fixes after prompt 12" at the end.)
- **Vercel and the socket.** Whether Vercel proxies the `/api/ws` WebSocket
  upgrade is still unverified (still unanswered; see "Deploy fixes after prompt 12" at the end). That `rewrites()` is fixed at build time
  (hence "redeploy after changing API_URL") is from how Next.js works, not
  from Vercel's page.

## Testing with Redis (after prompt 12)

Run on 2026-12-06, once Redis was installed on this machine. It is Valkey
9.1.3, the open-source fork of Redis that Arch Linux ships; it speaks the same
protocol and reports itself as Redis 7.2.4. CI uses `redis:7-alpine`. Postgres
18, Node 26. No code changed: this only ran what had been skipped.

**The suite: 7037 passed, 1 skipped.** The skip is the Supabase pooler test,
which needs the production URL. The six Redis tests that had always been
skipped pass:

- `tests/test_jobs_redis.py` (prompt 10): a crash in a job is a 500 and the
  failed job is kept 7 days; a completed job is kept 24 hours, and a stack
  with another `QUEUE_PREFIX` cannot see it; an HTTP error inside a job keeps
  its status.
- `tests/test_e2e.py`, the two TS queue tests:
  `test_job_queue_and_s3_storage_for_exports_and_renders` and
  `test_job_progress_over_websocket_with_the_work_done_by_a_separate_worker`.
- `tests/test_launch.py::test_the_real_worker_with_the_bridge`.

**The live check with the queue on.** `tools/web_live_check.mjs` again (prompt
11), with the API set up as production will be after DEPLOY.md's worker steps:

- the API through `python -m app.launch api`, two processes, `REDIS_URL` set
  and `QUEUE_WORKER=off`;
- a separate `python -m app.launch worker` with its own bridge. It used port
  4101 here (`ENGINE_BRIDGE_URL`), because on one machine both bridges would
  want 4100; in production they are in separate containers;
- the web app (`next dev`) with `API_URL` pointing at the API.

**14 of 14 steps passed: 81 API calls, none with a 4xx or 5xx, no browser
errors.** The SVG export, the AI directions and the artwork now answered 202
(queued) instead of running inline. The web app followed each job to the end
over `/api/ws` (4 sockets accepted, no `GET /jobs/:id` polling). Credits went
30 → 25 → 15 → 13, the same as inline.

That the separate worker did the work, not the API: with the worker stopped, an
export queued through the API stayed `waiting` (checked for 7 s), so API
processes with `QUEUE_WORKER=off` take no jobs. Restarted, the worker picked
that job up and finished it (13 → 8 credits). It had stopped cleanly on
SIGTERM: exit code 0, its bridge gone, port 4101 free. The job events went from
the worker process to whichever API process held the browser's socket, which
is the pub/sub path from prompt 10 (difference 2).

Seen along the way, nothing changed:

- Every key the jobs leave in Redis expires (24 hours after a job completes),
  including arq's own `arq:result:<id>`, which keeps arq's fixed `arq:` prefix
  whatever `QUEUE_PREFIX` says (prompt 10).
- A completed job's `progress` stays at `{"stage":"saving","percent":90}`.
  The TS API does the same: its last progress update is that one
  (`apps/api/src/work.ts`), and BullMQ keeps the last value.
- The worker prints one line at startup and nothing per job, as the TS worker
  does (`apps/api/src/worker.ts`). Railway's logs will not show jobs running.
- arq prints a `DeprecationWarning` from inside its own code
  (`arq/worker.py` calls the Redis client's `close()`, deprecated in favour of
  `aclose()`). Not ours, and harmless.

Still not run: real Redis (CI's `redis:7-alpine` is the first), a real S3
bucket (only `tests/s3stub.py`), and everything about Docker and Railway
(prompt 12, "Unsure").

## Deploy fixes after prompt 12

On 2026-12-06 the unknowns in prompt 12's "Unsure" list were checked against
Railway's, Supabase's, Vercel's and GitHub's current documentation. This
section records what was found and the small changes that followed. The
changes touch only deployment settings and the connection pool. No route,
response or status code changed.

**What the documentation says** (each page read 2026-12-06):

- **Draining.** Railway's default is **0 s**, for both draining and overlap.
  Once a new deployment is live, the old one gets SIGTERM and then SIGKILL
  after the draining time. The TS API's `railway.toml` set neither, so it was
  always killed at once
  (https://docs.railway.com/variables/reference,
  https://docs.railway.com/deployments/deployment-teardown).
  `drainingSeconds` and `overlapSeconds` are numbers in Railway's JSON schema
  (https://railway.com/railway.schema.json).
- **`railway up --ci`** waits for the deployment's final status (build,
  pre-deploy command and health check). It exits 1 if that fails
  (https://docs.railway.com/cli/up). So `deploy-worker` can only start after
  the API's migration has succeeded.
- **A new service with no config-file path** still reads a `railway.toml` at
  the repository root until the file is gone or the 2027-01-01 cutoff,
  according to the Config as Code page. The same page says new services cannot
  opt in. Assume the worker would read it.
- **`RAILWAY_DOCKERFILE_PATH`** is a documented service variable (default
  `Dockerfile`).
- **BuildKit.** Railway builds Dockerfiles with BuildKit, which reads
  `<Dockerfile>.dockerignore`. Railway itself documents nothing about ignore
  files, so `backend/Dockerfile.dockerignore` probably works but is still
  unproven. The first Railway build settles it, failing loudly if not.
- **Supabase** recommends the direct connection for long-running containers.
  Without IPv6, it recommends the shared pooler in session mode (5432), not
  transaction mode (6543). Direct-connection limits are Nano and Micro 60,
  Small 90, Medium 120, Large 160; the pooler's client limits are 200 and 400
  (https://supabase.com/docs/guides/troubleshooting/using-sqlalchemy-with-supabase-FUqebT,
  https://supabase.com/docs/guides/platform/compute-and-disk). Our
  transaction-mode setup already matches what SQLAlchemy's documentation and
  that guide ask for (`app/db/engine.py`).
- **Vercel** documents nothing about WebSocket upgrades through a rewrite to
  an outside address. Its WebSocket support is for Vercel Functions, and an
  unanswered Vercel discussion (#5560) reports a `wss://` rewrite being
  ignored. Still unproven either way. The web app falls back to polling.

**What changed:**

1. **`railway.toml`: `drainingSeconds = 330`.** The API stops taking requests
   on SIGTERM and finishes what it has, including any jobs it runs, then exits
   by itself. An idle API stops at once. 330 s covers the 300 s AI-call limit
   in `app/engine`. The file validates against Railway's schema.
2. **`connection_limit` and `pool_timeout` in `DATABASE_URL` now size the
   pool** (`pool_options` in `app/db/engine.py`, tests in
   `tests/test_db_url.py`). Until now both were dropped, so the Python API
   ignored a cap that production's URL may already carry for Prisma.
   - **Per process.** Like Prisma, the cap applies to each process. Unlike the
     TS API, the Python API has `WEB_CONCURRENCY` processes plus a worker, so
     the same URL allows more connections in total. DEPLOY.md gives the
     arithmetic.
   - **A hard cap.** `connection_limit=N` means at most N, with no overflow.
   - **`pool_timeout=0` means wait forever, as in Prisma.** SQLAlchemy reads 0
     as "fail at once", so 0 becomes `None`. A wait that runs out raises
     SQLAlchemy's `TimeoutError`, which the API answers with a 500, as Prisma's
     P2024 was.
   - **Bad values stop the app at startup.** A value that is not a whole
     number, or a `connection_limit` of 0, raises an error instead of being
     guessed at; SQLAlchemy would read a pool size of 0 as "no limit". Whether
     Prisma refuses exactly the same values was not checked.
   - **Explicit pool options still win, and NullPool ignores the URL.** The
     migrations pass `poolclass=NullPool`, which has no pool to size.
   - **Without either option nothing changes:** SQLAlchemy's 5 + 10 and 30 s.
     Prisma's defaults (2 × CPUs + 1, 10 s) are still not copied.
3. **DEPLOY.md:**
   - **Draining:** how old deployments stop.
   - **Database choice:** Supabase's advice on which connection to use.
   - **Connection budget:** the arithmetic and the real limits.
   - **The job worker:** created only after the move off `railway.toml`.
     Until then, the API processes run jobs, as the TS API did.
   - **Order:** the switch first, then the move.
   - **Rollback:** the step now accounts for squash merges.
   - **The socket:** "expect it not to work".

**Still open:** the Docker build (the first CI run), `Dockerfile.dockerignore`
on Railway (the first Railway build), WebSockets through Vercel (a preview
deployment), and which `DATABASE_URL` production uses (ask Daksh).

## The dieline engine in Python (after prompt 12)

On 2026-12-06 the engine language was settled as **Python** and
`packages/dielines` was ported to `app/engine/dielines`. The API now draws
every dieline in-process; preflight and AI still go through the bridge.

**Why Python, not C++.** Measured in the TS engine, one dieline takes
microseconds (instantiate 4 µs, the fold solver 30 µs). Next to a database
query or a network hop, C++ would gain nothing anyone could notice. The browser
keeps its TS copy of the engine in any case (it draws the 3D fold every frame),
so C++ would mean three languages instead of two. And the owner reads Python.
If a real hot spot appears later (nesting many dielines on a sheet, say), that
one function can become a C++ extension without moving anything else.

### What was ported

| TS file | Python | |
|---|---|---|
| `core.ts` | `dielines/core.py` | round2, pt, rect, bounds, polygon area, validateGraph |
| `templates.ts` | `dielines/templates.py` | STE, MAILER, RSC |
| `templates2.ts` | `dielines/templates2.py` | RTE, AUTO_BOTTOM, TRAY, TWO_PIECE, SLEEVE, POUCH, LABEL |
| `exporters.ts`, `cf2.ts` | `dielines/exporters.py` | SVG, DXF, proof PDF, CF2 |
| `index.ts` | `dielines/__init__.py` | REGISTRY, instantiate, graphHash |
| `packages/cost` `printedAreaMm2` | `dielines/__init__.py` | it only reads the graph |

**Skipped:** `fold.ts` (the 3D fold solver). Only the browser uses it.

**Wiring.** `PythonEngineClient` (`app/engine/python_client.py`) implements
the same `EngineClient` interface: dieline methods in Python, the rest passed
to `HttpEngineClient`. `create_engine_client(settings)` picks it unless
`DIELINE_ENGINE=bridge`, which sends everything to the bridge as before. That
setting exists only to switch back if the port is ever found to disagree with
the TS engine in production; delete it once the port has run there for a while.
The bridge still starts with the API (preflight and AI need it).

### How exact is "the same"

Every value the API returns, every export byte and every hash is identical to
the TS engine's:

- **The 36 bridge fixture cases** (`tests/fixtures/engine_dielines.json`),
  replayed through `PythonEngineClient` with full values, including the SVG,
  DXF, CF2 and PDF bytes.
- **3000 generated cases** (`tests/fixtures/dieline_corpus.json`, written by
  `tools/dump_dieline_corpus.mjs` from the TS engine with a seeded random
  generator). They are compared by SHA-256 digest of each output. 40 % are
  ordinary box sizes. The rest aim at the places a port goes wrong: values on
  a rounding tie (ddd.dd5), tiny and huge values (overflow to Infinity,
  numbers printed as 1e+21), optional params that are 0, negative or null, and
  every refused input. All 3000 match.
- **The corpus catches real mistakes.** Injected one at a time, these were
  caught: Python's `round()` in f2 (17 cases differ), Python's `f"{x:.2f}"`
  for toFixed (228), `len()` for the PDF lengths (523), `round()` in round2
  (501). Replacing `Math.min` with Python's `min()` in STE changes nothing: no
  input that reaches it can be NaN or -0.
- **The TS engine tests** (golden, cf2, templates2) are ported in
  `tests/test_dielines.py`.
- `tests/test_dielines.py::test_corpus_is_up_to_date` re-runs the generator
  with Node and fails while the committed corpus is stale.

### How the TS arithmetic is reproduced

Python floats are the same 64-bit doubles as JavaScript numbers, so `+ - * /`
give identical bits when done in the same order. The port therefore keeps
every expression in the TS order (`g + W + L + W + L` stays left to right),
and covers the places where the languages differ:

- **`Math.floor` / `Math.ceil`**: Python's return ints and raise on Infinity.
  New `js_math_floor` / `js_math_ceil` in `app/domain/shared/js.py`.
- **`toFixed(2)`** (CF2's sheet size): rounds ties away from zero on the
  float's exact value, and prints `1e+21` from 1e21 up. New `js_to_fixed`,
  tested against values printed by Node.
- **Three rounding styles**, kept apart as in TS: `round2` (floor(v·100 + 0.5)/100)
  for geometry, `f2` (Math.round then String) for export coordinates, and
  `toFixed(2)` for CF2's sheet size.
- **Params** go through `js_double`, so a Python int becomes the double
  JavaScript would hold (2**60 rounds; a 400-digit int is Infinity and refused).
- **`p.x ?? default`**: only a missing key or null falls back; 0 and negative
  numbers are used as given (`Params` in `core.py`).

### Oddities kept as-is (each pinned by a test)

- **Exporters, bounds and areas use the graph as it is in memory**, with
  Infinity and NaN. The graph the API returns has passed through JSON, so the
  same spots hold `null`. At L = 1e306 the declared `sheet.maxX` is still
  finite (2e306), but rounding a point computes x·100, which overflows: the
  cut outline's bounds are Infinity.
- **Sheet bounds are never NaN** (a NaN coordinate never wins a comparison),
  but areas can be (Infinity − Infinity).
- **CF2's `SI` record uses the declared `sheet`**, with `toFixed(2)`; SVG
  and PDF use the cut outline's bounds, with `f2`. They can differ.
- **`wrapLabel: provide wrapWidth or diameter`** can be reached despite
  instantiate's own LABEL check: a negative or 0 wrapWidth next to a positive
  diameter (the given wrapWidth wins, and 0 is not null), or a wrapWidth that
  rounds to 0.
- **Every inherited name** (`constructor`, `toString`, `__proto__` and the 9
  others in `OBJECT_PROTOTYPE_KEYS`) as a template code fails with
  `def.required is not iterable`, like the 3 in the fixtures.
- **STE draws four tuck flaps** (top and bottom, on front and back), so they
  overlap when folded ("Known domain bugs to carry over unchanged", near the
  top).

### Differences from the TS engine

- **An optional param that is not a number** (a string, `true`, a list) raises
  `TypeError`. TS would coerce it (`"16" + 40` is the string `"1640"`).
  Unreachable: routes accept only finite numbers as params (`FiniteRecord`),
  and stored designs were checked the same way.
- **`EngineUnavailable` no longer happens for dieline calls.** With the bridge
  down, templates, previews, exports, cost and compliance now work. Tests that
  checked the 500 for a down bridge now set `dieline_engine="bridge"`.
- **Speed.** `instantiate` takes about 1 ms, nearly all of it writing the graph
  as JSON text for the response and the hash. The geometry itself is about
  60 µs; an SVG about 150 µs and a PDF about 250 µs. This runs on the API's
  event loop. It is not a problem at this size, but keep it in mind before
  adding heavy geometry (nesting): run that in a worker thread or process.

### Changing a template

The browser runs the TS copy, the API the Python one, and they must agree:
the browser shows the dieline the API exports and hashes. To change one:

1. Change `packages/dielines/src/*.ts` and `backend/app/engine/dielines/*.py`
   in the same pull request, keeping the arithmetic in the same order.
2. When the geometry changes, consider bumping the template's
   `templateVersion` (e.g. `ste-1` to `ste-2`): it is the only field of a
   graph that names the template's revision. (Only the SVG title prints it.)
3. Regenerate both fixture files with Node 22.18+:
   `node backend/tools/dump_engine_fixtures.mjs` and
   `node backend/tools/dump_dieline_corpus.mjs`.
4. `uv run pytest tests/test_dielines.py`: every case must still match.

### Unsure

- **The STE fix and artwork in exports** are what this port was meant to
  unlock. Neither is done yet: both change what users get, so they need the
  owners' agreement first, and the STE fix has to land in both copies at once.
- **Is the corpus enough?** 3000 random cases plus the 36 fixtures found no
  difference, and the injected bugs above were caught. A hand-made input could
  still hit a path none of them did. The bridge can be compared directly with
  `DIELINE_ENGINE=bridge` if a report ever looks suspicious.
