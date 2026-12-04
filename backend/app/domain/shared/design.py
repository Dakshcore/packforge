"""The canonical DesignDocument and its versions (packages/shared/src/design.ts, "Law #3").

Two representations, on purpose:

- **Pydantic models** (`DesignDocument`, `PanelArtwork`, ...) describe the shape,
  with camelCase JSON names. Use them to read fields with type checking or to
  document API responses.
- **Plain dicts** (`Document`) are what the functions below take and return, and
  what is stored in the database. The version hash depends on the order of the
  keys, and that order comes from wherever the document was last built: freshly
  created, read back from Postgres (which reorders keys), or edited by a request.
  A Pydantic model would put its fields back in its own order and change the
  hash, so documents travel as dicts.

The documents are append-only: `bump_version` copies, never edits in place.
"""

from collections.abc import Callable
from typing import Any, Literal, get_args

from app.domain.shared.hash import canonical_hash
from app.domain.shared.js import js_clone
from app.domain.shared.types import JsNumber
from app.schema import ApiModel

# A DesignDocument as plain JSON data, keys in their current order.
Document = dict[str, Any]

TextRole = Literal[
    "brand", "product-name", "variant", "net-quantity", "mrp", "ingredients", "allergens", "fssai-license",
    "veg-mark", "nonveg-mark", "manufacturer", "consumer-care", "country-of-origin", "barcode-human",
    "recycling", "marketing", "other",
]  # fmt: skip
TEXT_ROLES: tuple[str, ...] = get_args(TextRole)


class ArtLayer(ApiModel):
    id: str
    kind: Literal["svg", "barcode"]
    svg: str
    source: Literal["ai", "stock", "manual", "engine"]
    digits: str | None = None  # barcode layers: the encoded value, checked by preflight


class TextElement(ApiModel):
    id: str
    role: TextRole
    text: str
    x: JsNumber
    y: JsNumber
    font_size_mm: JsNumber
    font_family: str
    anchor: Literal["start", "middle", "end"]
    color: str


class FinishMask(ApiModel):
    id: str
    kind: Literal["foil", "emboss", "spot-uv"]
    path: str


class PanelArtwork(ApiModel):
    panel_id: str
    graphics: list[ArtLayer]
    texts: list[TextElement]
    finishes: list[FinishMask]


class Materials(ApiModel):
    substrate: str
    gsm: JsNumber


class DesignDocument(ApiModel):
    """The shape of a design document. Hash and store the dict, not this model (see module docstring).

    Optional fields left out of the JSON are absent in TypeScript, not null: dump
    with `model_dump(exclude_unset=True)` to keep them out.
    """

    id: str
    project_id: str
    template_code: str
    params: dict[str, JsNumber]
    panels: list[PanelArtwork]
    materials: Materials
    version: int
    version_hash: str
    parent_version_hash: str | None = None


def create_design_document(
    design_id: str,
    project_id: str,
    template_code: str,
    params: dict[str, Any],
    substrate: str,
    gsm: float,
) -> Document:
    """Version 1 of a new design, hash stamped. Keys in the TS order, which the hash depends on."""
    # Like the TS code, `params` is used as given, not copied.
    doc: Document = {
        "id": design_id,
        "projectId": project_id,
        "templateCode": template_code,
        "params": params,
        "panels": [],
        "materials": {"substrate": substrate, "gsm": gsm},
        "version": 1,
        "versionHash": "",
    }
    doc["versionHash"] = stamp_hash(doc)
    return doc


def stamp_hash(doc: Document) -> str:
    """The hash of the document without its own versionHash field."""
    rest = {key: value for key, value in doc.items() if key != "versionHash"}
    return canonical_hash(rest)


def bump_version(doc: Document, mutate: Callable[[Document], None]) -> Document:
    """The next version: a copy, changed by `mutate`, linked to `doc` and hashed. `doc` is left untouched.

    Keys keep their positions; a key the copy did not have yet (parentVersionHash
    on version 1) is added at the end, as in JavaScript.
    """
    next_doc: Document = js_clone(doc)
    next_doc["parentVersionHash"] = doc["versionHash"]
    next_doc["version"] = doc["version"] + 1
    mutate(next_doc)
    next_doc["versionHash"] = stamp_hash(next_doc)
    return next_doc
