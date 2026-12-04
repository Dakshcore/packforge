"""Matching and distances against the TS output (tools/dump_marketplace_fixtures.mjs).

What is compared, exactly: distances and scores as JavaScript prints them
(String(x)), the order of the results, every reason and disqualification,
and for short lists the whole POST /match response body as JSON text (key
order included).
"""

import copy
import json
import math
from typing import Any

import pytest

from app.domain.marketplace import explain_match, haversine_km, match_factories
from app.domain.shared.js import js_number_to_string, js_stringify
from tests.helpers import load_fixture

FIXTURE = load_fixture("marketplace_matching.json")


def build_factories(case: dict[str, Any]) -> list[dict[str, Any]]:
    """The case's factory list, built as the dump script built it (every entry its own dict)."""
    if "json" in case:
        return json.loads(case["json"])
    pool = json.loads(FIXTURE["pool"])
    factories = []
    for position, index in enumerate(case["pool"]):
        factory = copy.deepcopy(pool[index])
        if position in case.get("infiniteLat", []):
            factory["location"]["lat"] = math.inf
        factories.append(factory)
    return factories


def run_match(case: dict[str, Any], factories: list[dict[str, Any]]) -> list[dict[str, Any]]:
    """What POST /match returns: each result plus its explanation."""
    return [
        {**m, "explanation": explain_match(m)}
        for m in match_factories(json.loads(case["request"]), factories)
    ]


def summary(results: list[dict[str, Any]], factories: list[dict[str, Any]]) -> list[list[Any]]:
    """The fixture's compact form: [input position, String(score), eligible, reasons, disqualifications]."""
    positions = {id(f): i for i, f in enumerate(factories)}
    return [
        [
            positions[id(m["factory"])],
            js_number_to_string(m["score"]),
            m["eligible"],
            m["reasons"],
            m["disqualifications"],
        ]
        for m in results
    ]


@pytest.mark.parametrize("case", FIXTURE["haversine"], ids=lambda case: case["pair"][:60])
def test_haversine_matches_typescript(case: dict[str, Any]) -> None:
    a, b = json.loads(case["pair"])
    assert js_number_to_string(haversine_km(a, b)) == case["km"]


@pytest.mark.parametrize("case", FIXTURE["match"], ids=lambda case: case["name"])
def test_match_matches_typescript(case: dict[str, Any]) -> None:
    factories = build_factories(case)
    results = run_match(case, factories)
    assert summary(results, factories) == json.loads(case["results"])
    if "response" in case:
        assert js_stringify(results) == case["response"]


@pytest.mark.parametrize(
    "case", [case for case in FIXTURE["match"] if "pool" in case][:60], ids=lambda case: case["name"]
)
def test_database_floats_give_the_same_answer(case: dict[str, Any]) -> None:
    """Rows from Postgres hold floats (720.0) where the JSON had ints (720).

    JavaScript can't tell the two apart, so the answer must not change.
    """
    factories = build_factories(case)
    as_floats = copy.deepcopy(factories)
    for f in as_floats:
        for key in ("lat", "lng"):
            f["location"][key] = float(f["location"][key])
        f["maxSheetSizeMm"] = {key: float(value) for key, value in f["maxSheetSizeMm"].items()}
        f["rating"] = float(f["rating"])
    assert summary(run_match(case, as_floats), as_floats) == json.loads(case["results"])


def test_fixture_covers_what_it_claims() -> None:
    """Guards against a dump script change silently dropping the interesting cases."""
    scores = [row[1] for case in FIXTURE["match"] for row in json.loads(case["results"])]
    assert "NaN" in scores
    assert len(FIXTURE["haversine"]) > 1000
    assert any(km == "NaN" for km in (case["km"] for case in FIXTURE["haversine"]))
    sizes = {len(json.loads(case["results"])) for case in FIXTURE["match"]}
    assert {0, 1, 7, 8, 63, 64, 200} <= sizes
    ties = 0
    for case in FIXTURE["match"]:
        case_scores = [row[1] for row in json.loads(case["results"])]
        ties += len(case_scores) - len(set(case_scores))
    assert ties > 500, "stable-sort order needs many equal scores"
