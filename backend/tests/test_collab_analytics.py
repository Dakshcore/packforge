"""Funnel conversion rates and the colour feedback loop, checked against the TS code's own output.

Fixtures come from tools/dump_collab_fixtures.mjs, which runs packages/collab.
"""

import json

import pytest

from app.domain.collab import MAX_OFFSET, apply_feedback, conversion_rates, corrected_render
from app.domain.shared.js import js_number_to_string, js_stringify
from tests.helpers import load_fixture

ANALYTICS = load_fixture("collab_analytics.json")
COLOR = load_fixture("collab_color.json")


@pytest.mark.parametrize("case", ANALYTICS["conversionRates"], ids=lambda case: case["counts"])
def test_conversion_rates_match_typescript(case: dict) -> None:
    rates = conversion_rates(json.loads(case["counts"]))
    assert js_stringify(rates) == case["result"]
    # What FastAPI writes (json.dumps) must match what Express writes: 80, not 80.0.
    assert json.dumps(rates, separators=(",", ":")) == case["result"]


def test_conversion_rates_round_halves_up() -> None:
    # 1 of 16 is 6.25%: Math.round(62.5) is 63, so 6.3. Python's round(62.5) is 62.
    counts = {"projects": 16, "designs": 1, "exports": 0, "rfqs": 0, "quotes": 0, "orders": 0}
    assert conversion_rates(counts)[0] == {"stage": "project->design", "pct": 6.3}


def test_max_offset_matches_typescript() -> None:
    assert js_number_to_string(MAX_OFFSET) == COLOR["MAX_OFFSET"]


@pytest.mark.parametrize("case", COLOR["applyFeedback"], ids=lambda case: case["current"])
def test_apply_feedback_matches_typescript(case: dict) -> None:
    result = apply_feedback(json.loads(case["current"]), json.loads(case["feedback"]))
    assert js_stringify(result) == case["result"]


def test_feedback_saturates_like_typescript() -> None:
    cal = {"brightness": 0, "saturation": 0}
    for i, step in enumerate(COLOR["feedbackChain"]):
        cal = apply_feedback(
            cal,
            {
                "orderId": f"o{i}", "designVersionHash": "h", "observedBrightnessDelta": 1,
                "observedSaturationDelta": -0.5,
            },
        )  # fmt: skip
        assert js_stringify(cal) == step


@pytest.mark.parametrize("case", COLOR["correctedRender"], ids=lambda case: case["rgb"] + case["cal"])
def test_corrected_render_matches_typescript(case: dict) -> None:
    rgb = corrected_render(json.loads(case["rgb"]), json.loads(case["cal"]))
    assert js_stringify(rgb) == case["result"]
    assert json.dumps(rgb, separators=(",", ":")) == case["result"]
