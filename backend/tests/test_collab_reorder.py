"""Reorder and diff, checked against the TS code's own output.

Fixtures come from tools/dump_collab_fixtures.mjs, which runs packages/collab.
"""

import json

import pytest

from app.domain.collab import diff_documents, reorder_from_snapshot
from app.domain.shared import DomainError, create_design_document
from app.domain.shared.js import js_stringify
from tests.helpers import load_fixture

FIXTURE = load_fixture("collab_reorder.json")


@pytest.mark.parametrize("case", FIXTURE["reorderFromSnapshot"], ids=lambda case: case["pinned"])
def test_reorder_matches_typescript(case: dict) -> None:
    """The restored document, hash included, for snapshots in creation order and in database (jsonb) order."""
    snapshot = json.loads(case["snapshot"])
    try:
        got = {"result": js_stringify(reorder_from_snapshot(snapshot, {"pinnedVersionHash": case["pinned"]}))}
    except DomainError as error:
        got = {"throws": str(error)}
    assert got == {key: case[key] for key in ("result", "throws") if key in case}
    assert snapshot == json.loads(case["snapshot"]), "the snapshot itself is not changed"


def test_reorder_checks_the_pin_before_anything_else() -> None:
    doc = create_design_document("d", "p", "STE", {"L": 90}, "SBS", 350)
    with pytest.raises(DomainError) as error:
        reorder_from_snapshot(doc, {"pinnedVersionHash": "abc", "qty": 1})
    assert str(error.value) == f"version hash mismatch: pinned abc but snapshot is {doc['versionHash']}"


@pytest.mark.parametrize("case", FIXTURE["diffDocuments"], ids=lambda case: case["name"])
def test_diff_matches_typescript(case: dict) -> None:
    """GET /designs/:id/diff returns this object as it is, so order and number spelling are compared too."""
    a, b = json.loads(case["a"]), json.loads(case["b"])
    assert js_stringify(diff_documents(a, b)) == case["result"]
    assert (a, b) == (json.loads(case["a"]), json.loads(case["b"])), "the documents are not changed"


def test_diff_json_dumps_matches_too() -> None:
    """FastAPI writes the dict with json.dumps; positions come from the documents, so ints stay ints."""
    case = next(c for c in FIXTURE["diffDocuments"] if c["name"] == "text changed and moved")
    got = diff_documents(json.loads(case["a"]), json.loads(case["b"]))
    assert json.dumps(got, separators=(",", ":"), ensure_ascii=False) == case["result"]
