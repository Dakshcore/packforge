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
  tongues on any tuck template.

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
- Prisma pool options are dropped.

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
for the JavaScript behaviour they need beyond `app/domain/shared/js.py`. Pure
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
| `Math.round(x) / 10` returned as JSON | `js_number(js_math_round(x) / 10)` | Math.round rounds halves up (6.25% → 6.3; Python's round gives 6.2). `js_number` turns a whole float into an int so FastAPI writes `80` like Express, not `80.0`. Used for `pct`, `commission_inr` and the colour values. |
| `Math.max(a, b)`, `Math.min(a, b)` | `js_max`, `js_min` | Python's `max(0, nan)` is 0; `Math.max(0, NaN)` is NaN. |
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
- **Very small numbers in responses**: `js_number` makes FastAPI's output match
  Express for whole numbers and ordinary decimals, but below 0.0001 Python
  writes `1e-05` where JavaScript writes `0.00001` (same value). No collab value
  that reaches a response gets that small.
