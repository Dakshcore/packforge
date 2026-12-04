# Engine bridge (temporary)

A small Node server that lets the Python API (`backend/`) call the TypeScript
engine (`packages/dielines`, `packages/preflight`, `packages/ai`, plus
`printedAreaMm2` from `packages/cost`) until those are rewritten in Python.
Each endpoint runs one engine function on JSON input and answers JSON.

**127.0.0.1 only, no authentication, no database, no state.** Only processes
on the same machine can reach it. Never publish its port: it would run engine
work and remote AI calls (with whatever keys are sent) for anyone who asks.

## Run

From anywhere (paths are resolved from the file's own location):

```sh
node --experimental-strip-types services/engine-bridge/server.mts
```

- Needs **Node 22.18 or newer** (type stripping without extra setup, and
  `module.registerHooks`). Tested on Node 26.13, which still accepts the flag.
  On 22.18+ `node services/engine-bridge/server.mts` works without the flag too.
- No `npm install`, no dependencies. It loads `packages/<name>/src/*.ts`
  directly, so the `packages/` folder (shared, dielines, preflight, cost, ai)
  must sit next to `services/` at runtime.
- The file is `.mts`, not `.ts`: there is no `package.json` here (a new pnpm
  workspace project would break `pnpm install --frozen-lockfile`), and `.mts`
  marks it as an ES module without one.
- Prints one line when ready: `engine-bridge listening on http://127.0.0.1:4100`.
  Errors that are bugs in the bridge go to stderr (never request bodies).
- Stops on SIGTERM/SIGINT after finishing open requests (at most 10 s).

## Environment

| Variable | Default | Meaning |
|---|---|---|
| `ENGINE_BRIDGE_PORT` | `4100` | Port on 127.0.0.1. `0` = any free port (the tests use it). |
| `ENGINE_BRIDGE_MAX_BODY_BYTES` | `67108864` (64 MiB) | Largest request body. |

The bridge does **not** read `AI_PROVIDER`, `REPLICATE_*` or `OPENAI_*` from
its environment. The API sends its own AI settings with every AI call (`env`
below), so the API's startup check and the bridge always agree, and the keys
are configured in one place: the API.

The API finds the bridge through its `ENGINE_BRIDGE_URL` setting (default
`http://127.0.0.1:4100`, `backend/app/config.py`).

## Protocol

Every endpoint is `POST` with a JSON object body (`GET /health` is the
exception). Answers are JSON:

- success: `200 {"result": ...}`
- failure: `{"error": {"kind": ..., "message": ...}}` with a status code. The
  client (`backend/app/engine/bridge.py`) looks at `kind`, not at the status:

| kind | status | when | Python raises |
|---|---|---|---|
| `domain` | 422 | the engine function threw (`throw new Error(...)`, or any other error inside it) | `DomainError(message)` |
| `provider` | 502 | the AI provider failed while generating; also has `provider` (its name) | `AiProviderError` |
| `config` | 500 | `providerFromEnv` refused the AI settings | `AiProviderMisconfigured` |
| `bad_request` | 400/405/413 | the request to the bridge is malformed (a client bug) | `EngineUnavailable` |
| `not_found` | 404 | unknown endpoint | `EngineUnavailable` |
| `internal` | 500 | a bug in the bridge | `EngineUnavailable` |

Numbers that JSON cannot hold (Infinity, NaN) are sent as the strings
`"Infinity"`, `"-Infinity"`, `"NaN"` in the endpoints marked *numeric* below.
Elsewhere (graphs, reports) they become `null`, exactly as the TS API sent them.

## Endpoints

`dieline` below means `{"templateCode": "STE", "params": {"L": 90, "W": 40, "H": 150}}`.
Where the TS API calls a function on `instantiate(templateCode, params).graph`,
the endpoint takes a `dieline` and instantiates itself; errors from that
`instantiate` are `domain` errors.

| Endpoint | Body | Result | TypeScript |
|---|---|---|---|
| `GET /health` | | `{"status": "ok"}` | |
| `/dielines/templates` | `{}` | `[{code, family, name, required}]` | `REGISTRY` (as `GET /templates`) |
| `/dielines/instantiate` | dieline | `{graph, issues, graphHash}` | `instantiate`, `graphHash` |
| `/dielines/sheet-bounds` | dieline | `{minX, minY, maxX, maxY}` (numeric) | `sheetBounds` |
| `/dielines/panel-areas` | dieline | `[[panelId, area], ...]` (numeric) | `Math.abs(polygonArea(p.polygon))` per panel |
| `/cost/printed-area-mm2` | dieline | a number (numeric) | `printedAreaMm2` (packages/cost) |
| `/dielines/to-svg` | dieline | SVG text | `toSvg` |
| `/dielines/to-dxf` | dieline | DXF text | `toDxf` |
| `/dielines/to-cf2` | dieline + optional `orderName` | CF2 text | `toCf2` |
| `/dielines/to-proof-pdf` | dieline + `title` | `{"pdfBase64": ...}` | `toProofPdf` (bytes as base64) |
| `/preflight/run-preflight` | `{"doc": DesignDocument}` | `PreflightReport` | `runPreflight` |
| `/ai/provider-name` | `{"env": {...}}` | `{"name": ...}` | `providerFromEnv(env).name` |
| `/ai/generate-direction-set` | `{"env": {...}, "request": DirectionRequest}` | `{provider, directions}` | `generateDirectionSet` |
| `/ai/generate-panel-artwork` | `{"env": {...}, "request": ArtworkRequest}` | `{provider, svg}` | `provider.generatePanelArtwork` |

For the exporters only `instantiate`'s errors are `domain` errors; an error in
the exporter itself is `internal`, because the TS API does not wrap exporters
in its 422 helper either.

## Tests

`backend/tests/test_engine_bridge.py` starts this server (with the command
above) and checks every endpoint against `backend/tests/fixtures/engine_*.json`,
which `backend/tools/dump_engine_fixtures.mjs` records by calling the same
functions in-process. They are skipped when Node 22.18+ is not installed.

```sh
cd backend && uv run pytest tests/test_engine_bridge.py
```

## Removal

Delete this folder, `backend/app/engine/bridge.py` and the
`ENGINE_BRIDGE_URL` setting once `app.engine.EngineClient` has a Python
implementation.
