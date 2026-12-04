"""Version lock, reorder and diff (packages/collab/src/reorder.ts, spec 5.12).

Reorders pin the exact versionHash; restoring returns a NEW version forked
from the pinned snapshot. The diff walks both documents and reports changed
panels and text elements.

Design documents are plain dicts (see app/domain/shared/design.py for why).
"""

from collections.abc import Mapping
from typing import Any, NotRequired, TypedDict

from app.domain.collab._js import js_strict_equals
from app.domain.shared.design import Document, bump_version
from app.domain.shared.errors import DomainError
from app.domain.shared.js import UNDEFINED, js_keys, js_string


class ReorderRequest(TypedDict):
    pinnedVersionHash: str
    qty: int
    note: NotRequired[str]


def reorder_from_snapshot(snapshot: Document, req: Mapping[str, Any]) -> Document:
    """One-click reorder: the pinned snapshot as the next version (Law #7).

    The pin is checked BEFORE restoring: a wrong hash raises DomainError, which
    the API answers with 409. Only `req["pinnedVersionHash"]` is read. The
    result is bump_version with no change: version + 1, parentVersionHash set,
    hash recomputed. The API then renumbers it to the design's head + 1 and
    hashes it again.
    """
    # snapshot.versionHash can be missing in a damaged document; JavaScript would print "undefined".
    snapshot_hash = snapshot.get("versionHash", UNDEFINED)
    if not js_strict_equals(snapshot_hash, req["pinnedVersionHash"]):
        raise DomainError(
            "version hash mismatch: pinned "
            + js_string(req["pinnedVersionHash"])
            + " but snapshot is "
            + js_string(snapshot_hash)
        )
    return bump_version(snapshot, lambda doc: None)


# TextChange uses the TypedDict call form because "from" is a Python keyword.
TextChange = TypedDict(
    "TextChange",
    {
        "panelId": str,
        "textId": str,
        "field": str,  # "text", "position", "added" or "deleted"
        "from": Any,  # the old text, [x, y], or None
        "to": Any,  # the new text, [x, y], or None
    },
)


class DocDiff(TypedDict):
    materialChanged: bool
    paramsChanged: list[str]
    textChanges: list[TextChange]


def _find(items: list[dict[str, Any]], key: str, value: Any) -> dict[str, Any] | None:
    """`items.find(x => x[key] === value)`: the FIRST match, or None."""
    for item in items:
        if js_strict_equals(item.get(key, UNDEFINED), value):
            return item
    return None


def _change(panel_id: Any, text_id: Any, field: str, old: Any, new: Any) -> TextChange:
    return {"panelId": panel_id, "textId": text_id, "field": field, "from": old, "to": new}


def diff_documents(a: Document, b: Document) -> DocDiff:
    """What changed from document `a` to document `b`. Returned as JSON by `GET /designs/:id/diff`.

    Reported, in this order:
    - for each panel of `a`: its texts deleted, text changed, or moved (x or y);
    - then for each panel of `b`: its texts that `a` does not have ("added").

    Not reported (as in the TS code): params that only `b` has, graphics,
    finishes, a text's role, font or colour, and panels without texts. Panels
    and texts are matched by id, first match wins when an id repeats.
    """
    a_params, b_params = a["params"], b["params"]
    # Object.keys order: integer-like keys first ("2", "10"), then the rest as stored.
    params_changed = [
        k for k in js_keys(a_params) if not js_strict_equals(a_params[k], b_params.get(k, UNDEFINED))
    ]
    text_changes: list[TextChange] = []
    for pa in a["panels"]:
        pb = _find(b["panels"], "panelId", pa["panelId"])
        if pb is None:
            for ta in pa["texts"]:
                text_changes.append(_change(pa["panelId"], ta["id"], "deleted", ta["text"], None))
            continue
        for ta in pa["texts"]:
            tb = _find(pb["texts"], "id", ta["id"])
            if tb is None:
                text_changes.append(_change(pa["panelId"], ta["id"], "deleted", ta["text"], None))
                continue
            if not js_strict_equals(ta["text"], tb["text"]):
                text_changes.append(_change(pa["panelId"], ta["id"], "text", ta["text"], tb["text"]))
            if not js_strict_equals(ta["x"], tb["x"]) or not js_strict_equals(ta["y"], tb["y"]):
                text_changes.append(
                    _change(pa["panelId"], ta["id"], "position", [ta["x"], ta["y"]], [tb["x"], tb["y"]])
                )
    for pb in b["panels"]:
        pa = _find(a["panels"], "panelId", pb["panelId"])
        for tb in pb["texts"]:
            if pa is None or _find(pa["texts"], "id", tb["id"]) is None:
                text_changes.append(_change(pb["panelId"], tb["id"], "added", None, tb["text"]))
    return {
        "materialChanged": not js_strict_equals(a["materials"]["substrate"], b["materials"]["substrate"])
        or not js_strict_equals(a["materials"]["gsm"], b["materials"]["gsm"]),
        "paramsChanged": params_changed,
        "textChanges": text_changes,
    }
