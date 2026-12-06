"""HttpEngineClient: the EngineClient that asks the TypeScript engine bridge.

The bridge (services/engine-bridge/server.mts) is a small Node server on
127.0.0.1 that runs the engine functions. Every call here is one JSON POST:

    request   {"templateCode": "STE", "params": {"L": 90, "W": 40, "H": 150}}
    success   200 {"result": ...}
    failure   4xx/5xx {"error": {"kind": "domain", "message": "..."}}

The error `kind` (not the status code) decides what we raise; see errors.py.

AI settings: the bridge does not read AI_PROVIDER, REPLICATE_* or OPENAI_* from
its own environment. This client sends them with every AI call, taken from the
API's Settings, so the API's startup check and the bridge always agree.

Temporary. The dielines no longer need it (python_client.py runs them in
Python); preflight and AI still do. Delete it once those are ported too.
"""

import base64
import binascii
import json
from collections.abc import Mapping
from typing import Any, cast

import httpx

from app.config import Settings
from app.domain.shared import DomainError
from app.engine.errors import AiProviderError, AiProviderMisconfigured, EngineUnavailable
from app.engine.types import (
    ArtworkRequest,
    Bounds,
    DesignDirection,
    DesignDocumentJson,
    DielineInstance,
    DirectionRequest,
    GeneratedArtwork,
    GeneratedDirections,
    PanelGraph,
    PreflightReport,
    TemplateInfo,
    ValidationIssue,
)

# Engine calls take milliseconds; 30 s only catches a hung bridge.
DEFAULT_TIMEOUT_SECONDS = 30.0
# AI calls can wait on Replicate: up to 60 s for the first answer, then up to
# 120 s of polling, then the image download (packages/ai/src/providers/remote.ts).
AI_TIMEOUT_SECONDS = 300.0
CONNECT_TIMEOUT_SECONDS = 5.0

# The settings providerFromEnv reads, by their environment variable names.
AI_SETTING_NAMES = (
    "AI_PROVIDER",
    "REPLICATE_API_TOKEN",
    "REPLICATE_MODEL",
    "OPENAI_API_KEY",
    "OPENAI_BASE_URL",
    "OPENAI_MODEL",
)


def ai_env_from_settings(settings: Settings) -> dict[str, str]:
    """The AI settings as the `env` object providerFromEnv expects.

    Unset values are left out. That matches the TS code, which treats an empty
    variable like a missing one (`env.AI_PROVIDER || "mock"`, `env.X ? ... : ...`).
    """
    env: dict[str, str] = {}
    for name in AI_SETTING_NAMES:
        value = getattr(settings, name.lower())
        if value:
            env[name] = value
    return env


class HttpEngineClient:
    """EngineClient over HTTP. One instance per app; call `aclose()` at shutdown."""

    def __init__(
        self,
        base_url: str,
        *,
        ai_env: Mapping[str, str] | None = None,
        timeout: float = DEFAULT_TIMEOUT_SECONDS,
        ai_timeout: float = AI_TIMEOUT_SECONDS,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self.base_url = base_url.rstrip("/")
        # {} means providerFromEnv's default: the offline mock provider.
        self._ai_env = dict(ai_env or {})
        self._timeout = timeout
        self._ai_timeout = ai_timeout
        self._transport = transport
        self._client: httpx.AsyncClient | None = None

    @classmethod
    def from_settings(cls, settings: Settings) -> "HttpEngineClient":
        return cls(settings.engine_bridge_url, ai_env=ai_env_from_settings(settings))

    def _http(self) -> httpx.AsyncClient:
        # Created on first use, inside the running event loop: an httpx client's
        # connections belong to the loop that opened them.
        if self._client is None:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                # Retries only failed connection attempts (nothing was sent), so
                # a bridge that is restarting gets a second chance.
                transport=self._transport or httpx.AsyncHTTPTransport(retries=1),
                timeout=httpx.Timeout(self._timeout, connect=CONNECT_TIMEOUT_SECONDS),
                # Never send loopback traffic through an HTTP(S)_PROXY from the environment.
                trust_env=False,
            )
        return self._client

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    async def _call(self, path: str, body: dict[str, Any], *, ai: bool = False) -> Any:
        """POST `body` to the bridge and return the `result` part of its answer."""
        # allow_nan=False: NaN and Infinity are not JSON. The API validates every
        # number as finite before it gets here, so this only catches a bug.
        content = json.dumps(body, allow_nan=False).encode("utf-8")
        timeout = httpx.Timeout(self._ai_timeout if ai else self._timeout, connect=CONNECT_TIMEOUT_SECONDS)
        try:
            response = await self._http().post(
                path, content=content, headers={"content-type": "application/json"}, timeout=timeout
            )
        except httpx.TimeoutException as exc:
            raise EngineUnavailable(f"engine bridge at {self.base_url} timed out on {path}: {exc!r}") from exc
        except httpx.ConnectError as exc:  # e.g. the bridge is not running
            raise EngineUnavailable(
                f"engine bridge at {self.base_url} is unreachable ({path}): {exc!r}"
            ) from exc
        except httpx.HTTPError as exc:  # e.g. the bridge crashed mid-request
            raise EngineUnavailable(f"engine bridge at {self.base_url} failed on {path}: {exc!r}") from exc
        return _unwrap(path, response)

    # ------------------------------------------------------------ dielines ---

    async def templates(self) -> list[TemplateInfo]:
        path = "/dielines/templates"
        result = await self._call(path, {})
        return cast(list[TemplateInfo], _expect(path, result, list))

    async def instantiate(self, template_code: str, params: dict[str, float]) -> DielineInstance:
        path = "/dielines/instantiate"
        result = _expect(path, await self._call(path, _dieline(template_code, params)), dict)
        return DielineInstance(
            graph=cast(PanelGraph, _expect(path, result.get("graph"), dict)),
            issues=cast(list[ValidationIssue], _expect(path, result.get("issues"), list)),
            graph_hash=_expect(path, result.get("graphHash"), str),
        )

    async def sheet_bounds(self, template_code: str, params: dict[str, float]) -> Bounds:
        path = "/dielines/sheet-bounds"
        result = _expect(path, await self._call(path, _dieline(template_code, params)), dict)
        return cast(Bounds, {key: _number(path, result.get(key)) for key in ("minX", "minY", "maxX", "maxY")})

    async def panel_areas_mm2(self, template_code: str, params: dict[str, float]) -> dict[str, float]:
        path = "/dielines/panel-areas"
        pairs = _expect(path, await self._call(path, _dieline(template_code, params)), list)
        areas: dict[str, float] = {}
        for pair in pairs:
            if not (isinstance(pair, list) and len(pair) == 2):
                raise EngineUnavailable(f"engine bridge answered {path} with an unexpected result")
            # Later duplicates overwrite earlier ones, like `new Map(pairs)`.
            areas[_expect(path, pair[0], str)] = _number(path, pair[1])
        return areas

    async def printed_area_mm2(self, template_code: str, params: dict[str, float]) -> float:
        path = "/cost/printed-area-mm2"
        return _number(path, await self._call(path, _dieline(template_code, params)))

    async def to_svg(self, template_code: str, params: dict[str, float]) -> str:
        path = "/dielines/to-svg"
        return _expect(path, await self._call(path, _dieline(template_code, params)), str)

    async def to_dxf(self, template_code: str, params: dict[str, float]) -> str:
        path = "/dielines/to-dxf"
        return _expect(path, await self._call(path, _dieline(template_code, params)), str)

    async def to_cf2(
        self, template_code: str, params: dict[str, float], order_name: str | None = None
    ) -> str:
        path = "/dielines/to-cf2"
        body = _dieline(template_code, params)
        if order_name is not None:
            body["orderName"] = order_name
        return _expect(path, await self._call(path, body), str)

    async def to_proof_pdf(self, template_code: str, params: dict[str, float], title: str) -> bytes:
        path = "/dielines/to-proof-pdf"
        body = _dieline(template_code, params) | {"title": title}
        result = _expect(path, await self._call(path, body), dict)
        encoded = _expect(path, result.get("pdfBase64"), str)
        try:
            return base64.b64decode(encoded, validate=True)
        except binascii.Error as exc:
            raise EngineUnavailable(f"engine bridge answered {path} with invalid base64") from exc

    # ----------------------------------------------------------- preflight ---

    async def run_preflight(self, doc: DesignDocumentJson) -> PreflightReport:
        path = "/preflight/run-preflight"
        return cast(PreflightReport, _expect(path, await self._call(path, {"doc": doc}), dict))

    # ------------------------------------------------------------------ AI ---

    async def ai_provider_name(self) -> str:
        path = "/ai/provider-name"
        result = _expect(path, await self._call(path, {"env": self._ai_env}), dict)
        return _expect(path, result.get("name"), str)

    async def generate_direction_set(self, request: DirectionRequest) -> GeneratedDirections:
        path = "/ai/generate-direction-set"
        result = _expect(
            path, await self._call(path, {"env": self._ai_env, "request": request}, ai=True), dict
        )
        return GeneratedDirections(
            provider=_expect(path, result.get("provider"), str),
            directions=cast(list[DesignDirection], _expect(path, result.get("directions"), list)),
        )

    async def generate_panel_artwork(self, request: ArtworkRequest) -> GeneratedArtwork:
        path = "/ai/generate-panel-artwork"
        result = _expect(
            path, await self._call(path, {"env": self._ai_env, "request": request}, ai=True), dict
        )
        return GeneratedArtwork(
            provider=_expect(path, result.get("provider"), str),
            svg=_expect(path, result.get("svg"), str),
        )


def _dieline(template_code: str, params: dict[str, float]) -> dict[str, Any]:
    return {"templateCode": template_code, "params": params}


def _unwrap(path: str, response: httpx.Response) -> Any:
    """The `result` of a bridge answer, or the matching exception for its `error`."""
    status = response.status_code
    try:
        payload = response.json()
    except ValueError as exc:  # also covers bytes that are not UTF-8
        raise EngineUnavailable(
            f"engine bridge answered {path} with HTTP {status} and a body that is not JSON"
        ) from exc
    if status == 200 and isinstance(payload, dict) and "result" in payload:
        return payload["result"]
    error = payload.get("error") if isinstance(payload, dict) else None
    if isinstance(error, dict) and isinstance(error.get("message"), str):
        kind, message = error.get("kind"), error["message"]
        if kind == "domain":
            # The engine's own error: the message is what the TS API would show.
            raise DomainError(message)
        if kind == "provider" and isinstance(error.get("provider"), str):
            raise AiProviderError(error["provider"], message)
        if kind == "config":
            raise AiProviderMisconfigured(message)
        # bad_request, not_found, internal: a bug in this client or the bridge.
        raise EngineUnavailable(f"engine bridge refused {path} (HTTP {status}, {kind}): {message}")
    raise EngineUnavailable(f"engine bridge answered {path} with HTTP {status} and an unexpected body")


def _expect[T](path: str, value: object, kind: type[T]) -> T:
    """`value` if it has the expected JSON type, else EngineUnavailable."""
    if not isinstance(value, kind):
        raise EngineUnavailable(f"engine bridge answered {path} with an unexpected result")
    return value


def _number(path: str, value: object) -> float:
    """A number from the bridge as a float.

    The bridge sends Infinity, -Infinity and NaN as those strings (JSON has no
    way to write them; JavaScript would turn them into null). float() reads
    all three.
    """
    if isinstance(value, bool):
        raise EngineUnavailable(f"engine bridge answered {path} with an unexpected result")
    if isinstance(value, int | float):
        return float(value)
    if value in ("Infinity", "-Infinity", "NaN"):
        return float(cast(str, value))
    raise EngineUnavailable(f"engine bridge answered {path} with an unexpected result")
