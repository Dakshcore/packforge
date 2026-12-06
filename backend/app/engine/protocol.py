"""EngineClient: everything the API needs from the engine and the AI code.

The API never imports engine code directly; it calls an EngineClient. There are
two implementations:
- PythonEngineClient (python_client.py), the default: the dieline methods run
  the Python port in app/engine/dielines; preflight and AI still go to the
  bridge, until they are ported too.
- HttpEngineClient (bridge.py): everything through the TypeScript engine in
  services/engine-bridge (DIELINE_ENGINE=bridge).
Both give the same answers; the routes do not know which one they have.

This covers every import apps/api/src makes from @packforge/dielines,
@packforge/preflight and @packforge/ai (@packforge/layout is not used by the
API). PORTING_NOTES.md ("Prompt 5") maps each TS call to its method.

The methods are async because routes are async; the bridge answers over HTTP.

Errors, for every method (details in errors.py):
- DomainError(message): the engine threw. Same message as the TS Error.
- EngineUnavailable: the engine could not be asked (bridge down, timeout, ...).
- AI methods only: AiProviderError (TS: 502), AiProviderMisconfigured (TS: 500).

Where the TS code calls a function on `instantiate(templateCode, params).graph`,
the method takes the template code and params, so graphs do not travel back to
the engine. Errors from that internal instantiate() are DomainErrors.
"""

from typing import Protocol, runtime_checkable

from app.engine.types import (
    ArtworkRequest,
    Bounds,
    DesignDocumentJson,
    DielineInstance,
    DirectionRequest,
    GeneratedArtwork,
    GeneratedDirections,
    PreflightReport,
    TemplateInfo,
)


@runtime_checkable
class EngineClient(Protocol):
    # ------------------------------------------------------------ dielines ---

    async def templates(self) -> list[TemplateInfo]:
        """REGISTRY as GET /templates lists it: [{code, family, name, required}], in registry order."""
        ...

    async def instantiate(self, template_code: str, params: dict[str, float]) -> DielineInstance:
        """instantiate(templateCode, params) with its validation issues, plus graphHash(graph).

        Raises DomainError for an unknown template or a bad required param
        ("Unknown dieline template: NOPE", "Param L must be a positive number").
        Issues (even severity "error") are returned, not raised.
        """
        ...

    async def sheet_bounds(self, template_code: str, params: dict[str, float]) -> Bounds:
        """sheetBounds(graph): the bounding box of the cut lines, in mm.

        Can differ from graph["sheet"], which each template declares itself.
        Non-finite values come back as float("inf") / float("nan").
        """
        ...

    async def panel_areas_mm2(self, template_code: str, params: dict[str, float]) -> dict[str, float]:
        """{panel id: abs(polygonArea(panel.polygon))} for every panel of the graph.

        The map POST /designs/:id/compliance builds. If two panels share an id
        the later one wins, as with the TS Map.
        """
        ...

    async def printed_area_mm2(self, template_code: str, params: dict[str, float]) -> float:
        """packages/cost's printedAreaMm2(instantiate(templateCode, params).graph).

        The summed abs(polygonArea) of the panels whose role is "body", "base"
        or "lid". STE {L: 90, W: 40, H: 150} -> 39000.
        """
        ...

    async def to_svg(self, template_code: str, params: dict[str, float]) -> str:
        """toSvg(graph): the layered dieline SVG (CUT, CREASE, empty ARTWORK group)."""
        ...

    async def to_dxf(self, template_code: str, params: dict[str, float]) -> str:
        """toDxf(graph): DXF R12 text."""
        ...

    async def to_cf2(
        self, template_code: str, params: dict[str, float], order_name: str | None = None
    ) -> str:
        """toCf2(graph, orderName): CF2 text. Without order_name the order is "PackForge-<templateCode>"."""
        ...

    async def to_proof_pdf(self, template_code: str, params: dict[str, float], title: str) -> bytes:
        """toProofPdf(graph, title): the 1:1 vector proof PDF, as bytes."""
        ...

    # ----------------------------------------------------------- preflight ---

    async def run_preflight(self, doc: DesignDocumentJson) -> PreflightReport:
        """runPreflight(doc) for a stored DesignDocument. `generatedAt` is the engine's clock."""
        ...

    # ------------------------------------------------------------------ AI ---

    async def ai_provider_name(self) -> str:
        """providerFromEnv(env).name, e.g. "mock-procedural-v1".

        What main.ts logs at boot and what POST /ai/directions calls before
        queueing. Raises AiProviderMisconfigured when the settings are unusable.
        """
        ...

    async def generate_direction_set(self, request: DirectionRequest) -> GeneratedDirections:
        """generateDirectionSet(providerFromEnv(env), request), sorted by minimalism.

        Raises AiProviderMisconfigured, or AiProviderError when generating fails
        (including "provider returned fewer than 6 directions").
        """
        ...

    async def generate_panel_artwork(self, request: ArtworkRequest) -> GeneratedArtwork:
        """providerFromEnv(env).generatePanelArtwork(request): one panel's SVG artwork."""
        ...
