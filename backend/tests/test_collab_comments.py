"""Comments, mentions and approvals, checked against the TS code's own output.

Fixtures come from tools/dump_collab_fixtures.mjs, which runs packages/collab.
"""

import json

import pytest

from app.domain.collab import (
    extract_mentions,
    latest_decision,
    post_comment,
    record_approval,
    resolve_comment,
)
from app.domain.shared import DomainError
from app.domain.shared.js import js_stringify
from tests.helpers import load_fixture

FIXTURE = load_fixture("collab_comments.json")


def outcome(fn) -> dict:
    try:
        return {"result": js_stringify(fn())}
    except DomainError as error:
        return {"throws": str(error)}


def expected(case: dict) -> dict:
    return {key: case[key] for key in ("result", "throws") if key in case}


@pytest.mark.parametrize("case", FIXTURE["extractMentions"], ids=lambda case: repr(case["body"][:30]))
def test_extract_mentions_matches_typescript(case: dict) -> None:
    assert js_stringify(extract_mentions(case["body"])) == case["result"]


@pytest.mark.parametrize("case", FIXTURE["postComment"], ids=lambda case: case["base"][60:130])
def test_post_comment_matches_typescript(case: dict) -> None:
    """Includes bodies made of characters trim() and str.strip() disagree on, and every anchor rule."""
    assert outcome(lambda: post_comment(json.loads(case["base"]))) == expected(case)


def test_post_comment_does_not_change_its_input() -> None:
    base = {
        "id": "c1", "designVersionHash": "h", "authorId": "u", "body": "@a", "createdAtIso": "t",
        "anchor": {"kind": "point3d", "point3d": [1, 2, 3]},
    }  # fmt: skip
    before = json.dumps(base)
    comment = post_comment(base)
    assert json.dumps(base) == before
    assert comment["anchor"] is base["anchor"]  # `{...base}` copies one level only, as in JavaScript


@pytest.mark.parametrize("case", FIXTURE["resolveComment"], ids=lambda case: case["comment"][150:200])
def test_resolve_comment_matches_typescript(case: dict) -> None:
    assert outcome(lambda: resolve_comment(json.loads(case["comment"]), "u2")) == expected(case)


@pytest.mark.parametrize(
    "case", FIXTURE["recordApproval"], ids=lambda case: json.loads(case["event"])["actorRole"]
)
def test_record_approval_matches_typescript(case: dict) -> None:
    """Owner and Editor pass; other roles get the Viewer message, except names every JS object inherits."""
    trail = json.loads(case["trail"])
    got = outcome(lambda: record_approval(trail, json.loads(case["event"])))
    assert got == expected(case)
    assert trail == json.loads(case["trail"]), "append-only: the old trail is not changed"


@pytest.mark.parametrize("case", FIXTURE["latestDecision"], ids=lambda case: case["hash"] or "empty")
def test_latest_decision_matches_typescript(case: dict) -> None:
    assert js_stringify(latest_decision(json.loads(case["trail"]), case["hash"])) == case["result"]
