"""The EngineClient interface, the Python dieline engine and the bridge to the TypeScript engine.

create_engine_client(settings) gives the app's client: PythonEngineClient
(dielines in Python, preflight and AI through the bridge), or HttpEngineClient
(everything through the bridge) with DIELINE_ENGINE=bridge.

Routes get the app's client with the `get_engine_client` dependency:

    async def preview_svg(body: DielineIn, engine: Annotated[EngineClient, Depends(get_engine_client)]):
        svg = await engine.to_svg(body.template_code, body.params)

Not to be confused with `app.state.engine`, which is SQLAlchemy's database engine.
"""

from fastapi import Request

from app.engine.bridge import HttpEngineClient, ai_env_from_settings
from app.engine.errors import AiProviderError, AiProviderMisconfigured, EngineUnavailable
from app.engine.protocol import EngineClient
from app.engine.python_client import PythonEngineClient, create_engine_client
from app.engine.types import (
    ArtworkRequest,
    Bounds,
    CheckResult,
    Crease,
    DesignDirection,
    DielineInstance,
    DirectionRequest,
    GeneratedArtwork,
    GeneratedDirections,
    Panel,
    PanelGraph,
    PreflightReport,
    TemplateInfo,
    ValidationIssue,
    Vec2,
)


def get_engine_client(request: Request) -> EngineClient:
    """FastAPI dependency: the app's EngineClient (created in app.main.create_app)."""
    return request.app.state.engine_client


__all__ = [
    "AiProviderError",
    "AiProviderMisconfigured",
    "ArtworkRequest",
    "Bounds",
    "CheckResult",
    "Crease",
    "DesignDirection",
    "DielineInstance",
    "DirectionRequest",
    "EngineClient",
    "EngineUnavailable",
    "GeneratedArtwork",
    "GeneratedDirections",
    "HttpEngineClient",
    "Panel",
    "PanelGraph",
    "PreflightReport",
    "PythonEngineClient",
    "TemplateInfo",
    "ValidationIssue",
    "Vec2",
    "ai_env_from_settings",
    "create_engine_client",
    "get_engine_client",
]
