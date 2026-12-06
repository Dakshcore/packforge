"""PythonEngineClient: the dieline engine in-process, the rest through the bridge.

The dieline methods (templates, instantiate, bounds, areas and the four
exports) run the Python port in app/engine/dielines. Preflight and AI are not
ported yet, so those methods still ask the TypeScript engine through the
bridge (HttpEngineClient). When they are ported too, the bridge goes away.

Every method returns exactly what HttpEngineClient returned for the same
call. The bridge sent its answers as JSON, so this client passes the graph and
issues through js_clone (JSON.stringify then JSON.parse) to get the same
values: 90.0 becomes 90, -0.0 becomes 0, Infinity and NaN become None. The
exporters, the bounds and the areas work on the graph before that step,
exactly as the TS functions did on the in-memory graph.

Errors: the engine's own errors are DomainErrors with the TS message, as
before. EngineUnavailable can no longer happen for dieline calls: nothing has
to be reached.

Settings: DIELINE_ENGINE=bridge switches the dieline calls back to the
bridge (HttpEngineClient alone), in case the port ever disagrees with the TS
engine in production. See create_engine_client.
"""

import json

from app.config import Settings
from app.domain.shared.hash import fnv1a
from app.domain.shared.js import js_clone, js_stringify
from app.engine import dielines
from app.engine.bridge import HttpEngineClient
from app.engine.types import (
    ArtworkRequest,
    Bounds,
    DesignDocumentJson,
    DielineInstance,
    DirectionRequest,
    GeneratedArtwork,
    GeneratedDirections,
    PanelGraph,
    PreflightReport,
    TemplateInfo,
)


class PythonEngineClient:
    """EngineClient with dielines in Python. One instance per app; call `aclose()` at shutdown."""

    def __init__(self, bridge: HttpEngineClient) -> None:
        self.bridge = bridge

    async def aclose(self) -> None:
        await self.bridge.aclose()

    # ------------------------------------------------------------ dielines ---

    async def templates(self) -> list[TemplateInfo]:
        return dielines.list_templates()

    async def instantiate(self, template_code: str, params: dict[str, float]) -> DielineInstance:
        inst = dielines.instantiate(template_code, params)
        # JSON.stringify(graph) once, for both the JSON copy (js_clone is
        # json.loads(js_stringify(...))) and graphHash (fnv1a of the same text):
        # writing the graph out is most of the cost of this call.
        text = js_stringify(inst.graph)
        return DielineInstance(graph=json.loads(text), issues=js_clone(inst.issues), graph_hash=fnv1a(text))

    async def sheet_bounds(self, template_code: str, params: dict[str, float]) -> Bounds:
        sb = dielines.sheet_bounds(_graph(template_code, params))
        return {"minX": sb["minX"], "minY": sb["minY"], "maxX": sb["maxX"], "maxY": sb["maxY"]}

    async def panel_areas_mm2(self, template_code: str, params: dict[str, float]) -> dict[str, float]:
        return dielines.panel_areas(_graph(template_code, params))

    async def printed_area_mm2(self, template_code: str, params: dict[str, float]) -> float:
        return dielines.printed_area_mm2(_graph(template_code, params))

    async def to_svg(self, template_code: str, params: dict[str, float]) -> str:
        return dielines.to_svg(_graph(template_code, params))

    async def to_dxf(self, template_code: str, params: dict[str, float]) -> str:
        return dielines.to_dxf(_graph(template_code, params))

    async def to_cf2(
        self, template_code: str, params: dict[str, float], order_name: str | None = None
    ) -> str:
        return dielines.to_cf2(_graph(template_code, params), order_name)

    async def to_proof_pdf(self, template_code: str, params: dict[str, float], title: str) -> bytes:
        return dielines.to_proof_pdf(_graph(template_code, params), title)

    # ------------------------------------------- not ported yet: the bridge ---

    async def run_preflight(self, doc: DesignDocumentJson) -> PreflightReport:
        return await self.bridge.run_preflight(doc)

    async def ai_provider_name(self) -> str:
        return await self.bridge.ai_provider_name()

    async def generate_direction_set(self, request: DirectionRequest) -> GeneratedDirections:
        return await self.bridge.generate_direction_set(request)

    async def generate_panel_artwork(self, request: ArtworkRequest) -> GeneratedArtwork:
        return await self.bridge.generate_panel_artwork(request)


def _graph(template_code: str, params: dict[str, float]) -> PanelGraph:
    """`instantiate(templateCode, params).graph`, as the bridge built it for each call."""
    return dielines.instantiate(template_code, params).graph


def create_engine_client(settings: Settings) -> PythonEngineClient | HttpEngineClient:
    """The app's EngineClient: Python dielines by default, or all-bridge with DIELINE_ENGINE=bridge."""
    bridge = HttpEngineClient.from_settings(settings)
    if settings.dieline_engine == "bridge":
        return bridge
    return PythonEngineClient(bridge)
