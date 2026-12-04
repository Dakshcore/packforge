"""The shapes of the data that goes into and comes out of the engine.

These are TypedDicts, not Pydantic models: at runtime they are plain dicts
with the TS field names (camelCase), exactly as the engine produced them. That
is deliberate. Graphs, reports and directions are passed through to API
responses, and some are hashed, so key order and number spelling must stay as
the engine wrote them (see "The version hash" in PORTING_NOTES.md, prompt 3).
A model would reorder keys and turn 90 into 90.0. The TypedDicts only tell the
reader, and a type checker, which keys to expect; nothing is validated.

Mirrors packages/dielines/src/core.ts, packages/preflight/src/checks.ts and
packages/ai/src/provider.ts. Numbers are typed `float`; a JSON whole number
arrives as a Python int, which type checkers accept where float is expected.
"""

from dataclasses import dataclass
from typing import Any, Literal, NotRequired, TypedDict

# ------------------------------------------------------------- dielines ---


class Vec2(TypedDict):
    x: float
    y: float


class Bounds(TypedDict):
    minX: float
    minY: float
    maxX: float
    maxY: float


PanelRole = Literal[
    "body",
    "top-flap",
    "bottom-flap",
    "dust-flap",
    "tuck-flap",
    "glue-tab",
    "joint-tab",
    "lid",
    "base",
    "wing",
]


class Panel(TypedDict):
    id: str
    name: str
    role: PanelRole
    polygon: list[Vec2]


class Crease(TypedDict):
    id: str
    a: Vec2
    b: Vec2
    foldAngleDeg: float
    parentId: str
    childId: str


class PanelGraph(TypedDict):
    """A flat dieline: panels, creases and cut lines in millimetres."""

    templateCode: str
    templateVersion: str
    params: dict[str, float]
    units: Literal["mm"]
    sheet: Bounds
    panels: list[Panel]
    creases: list[Crease]
    cutLoops: list[list[Vec2]]
    gluePanels: list[str]
    grainHint: Literal["vertical", "horizontal"]


class ValidationIssue(TypedDict):
    rule: str
    severity: Literal["error", "warning"]
    message: str


class TemplateInfo(TypedDict):
    """One entry of GET /templates: REGISTRY without the builder function."""

    code: str
    family: str
    name: str
    required: list[str]


# ------------------------------------------------------------ preflight ---


class CheckResult(TypedDict):
    rule: str
    severity: Literal["BLOCKER", "WARN", "INFO"]
    state: Literal["PASS", "FAIL", "WARN", "NOT_RUN"]
    detail: str
    elementId: NotRequired[str]


class PreflightReport(TypedDict):
    checks: list[CheckResult]
    overallPass: bool
    generatedAt: str


# ------------------------------------------------------------------- AI ---

Motif = Literal["typographic", "geometric", "organic", "stripe", "frame"]


class DesignDirection(TypedDict):
    id: str
    name: str
    rationale: str
    minimalism: float
    seed: float
    palette: list[str]
    motif: Motif


class DirectionRequest(TypedDict):
    """The body of POST /ai/directions without `async`."""

    productName: str
    category: str
    brandPalette: list[str]
    toneWords: list[str]
    minimalism: float
    count: int
    baseSeed: int


class ArtworkRequest(TypedDict):
    """The body of POST /ai/artwork without `async`."""

    direction: DesignDirection
    panelId: str
    role: str
    widthMm: float
    heightMm: float
    productName: str


# A DesignDocument as stored in DesignVersion.doc (packages/shared). Kept as a
# plain dict for the reasons above; app.domain.shared has the field list.
DesignDocumentJson = dict[str, Any]


# ---------------------------------------------- results of client calls ---
# Python-side containers for answers that have more than one part. Field names
# are snake_case: these never go to the frontend as they are.


@dataclass(frozen=True)
class DielineInstance:
    """instantiate(): the graph, its validation issues and graphHash(graph)."""

    graph: PanelGraph
    issues: list[ValidationIssue]
    # graphHash(graph) from packages/dielines, computed by the engine on the
    # same graph (POST /dielines/instantiate returns it as "graphHash").
    graph_hash: str


@dataclass(frozen=True)
class GeneratedDirections:
    provider: str  # the provider's name, e.g. "mock-procedural-v1"
    directions: list[DesignDirection]


@dataclass(frozen=True)
class GeneratedArtwork:
    provider: str
    svg: str
