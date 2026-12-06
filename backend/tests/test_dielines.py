"""The Python dieline engine (app/engine/dielines) gives the TS engine's answers.

Three layers of checks:
- tests/fixtures/engine_dielines.json: the 36 hand-picked cases the bridge is
  tested with (tools/dump_engine_fixtures.mjs), replayed through
  PythonEngineClient. Full values: graphs, SVG, DXF, CF2 and PDF bytes.
- tests/fixtures/dieline_corpus.json: 3000 generated cases
  (tools/dump_dieline_corpus.mjs), compared by digest. Aimed at rounding ties,
  overflow to Infinity, e-notation and every refused input.
- The TS engine's own tests (packages/dielines/test), ported.

None of these need Node; only the check that the committed corpus is up to
date runs the TS engine.
"""

import base64
import hashlib
import json
import math
import subprocess
from pathlib import Path
from typing import Any

import pytest

from app.domain.shared import DomainError, canonical_hash
from app.domain.shared.js import OBJECT_PROTOTYPE_KEYS, js_number_to_string, js_stringify
from app.engine import EngineClient, HttpEngineClient, PythonEngineClient
from app.engine import dielines as D
from tests.dbtools import REPO_ROOT
from tests.helpers import FIXTURES, UNREACHABLE_ENGINE_URL, load_fixture
from tests.test_shared_fixtures import node_runs_typescript

DIELINES = load_fixture("engine_dielines.json")
CORPUS = load_fixture("dieline_corpus.json")["cases"]
CORPUS_SCRIPT = Path(__file__).resolve().parents[1] / "tools" / "dump_dieline_corpus.mjs"
STE = {"L": 90, "W": 40, "H": 150}


@pytest.fixture
async def engine() -> Any:
    # The bridge address is unreachable: every dieline call must work without it.
    client = PythonEngineClient(HttpEngineClient(UNREACHABLE_ENGINE_URL))
    yield client
    await client.aclose()


def ordered(value: Any) -> Any:
    """`value` with key order made significant: dicts become lists of pairs."""
    if isinstance(value, dict):
        return [(key, ordered(item)) for key, item in value.items()]
    if isinstance(value, list):
        return [ordered(item) for item in value]
    return value


def same_number(a: float, b: float) -> bool:
    return a == b or (math.isnan(a) and math.isnan(b))


async def outcome(call: Any) -> dict[str, Any]:
    try:
        return {"result": await call}
    except DomainError as error:
        return {"throws": str(error)}


def test_python_engine_client_is_an_engine_client() -> None:
    assert isinstance(PythonEngineClient(HttpEngineClient("http://x")), EngineClient)


# ------------------------------------------ the bridge's fixtures, replayed ---


async def test_templates(engine: PythonEngineClient) -> None:
    assert ordered(await engine.templates()) == ordered(DIELINES["templates"])


@pytest.mark.parametrize("case", DIELINES["cases"], ids=lambda case: case["name"])
async def test_dieline_case_matches_typescript(engine: PythonEngineClient, case: dict[str, Any]) -> None:
    # The same checks as test_engine_bridge.py's, on the Python engine.
    body = json.loads(case["input"])
    code, params = body["templateCode"], body["params"]

    got = await outcome(engine.instantiate(code, params))
    if "result" in got:
        inst = got["result"]
        got = {"result": {"graph": inst.graph, "issues": inst.issues, "graphHash": inst.graph_hash}}
    assert ordered(got) == ordered(case["instantiate"])

    got = await outcome(engine.sheet_bounds(code, params))
    expected = case["sheetBounds"]
    if "throws" in expected:
        assert got == expected
    else:
        assert list(got["result"]) == list(expected["result"])
        assert all(same_number(got["result"][k], float(v)) for k, v in expected["result"].items())

    got = await outcome(engine.panel_areas_mm2(code, params))
    expected = case["panelAreas"]
    if "throws" in expected:
        assert got == expected
    else:
        assert list(got["result"]) == [panel_id for panel_id, _ in expected["result"]]
        assert all(same_number(got["result"][i], float(a)) for i, a in expected["result"])

    got = await outcome(engine.printed_area_mm2(code, params))
    expected = case["printedAreaMm2"]
    if "throws" in expected:
        assert got == expected
    else:
        assert same_number(got["result"], float(expected["result"]))

    if "svg" not in case:
        return
    assert await outcome(engine.to_svg(code, params)) == case["svg"]
    assert await outcome(engine.to_dxf(code, params)) == case["dxf"]
    assert await outcome(engine.to_cf2(code, params, DIELINES["orderName"])) == case["cf2"]
    assert await outcome(engine.to_cf2(code, params)) == case["cf2DefaultOrderName"]
    got = await outcome(engine.to_proof_pdf(code, params, DIELINES["orderName"]))
    assert got == {"result": base64.b64decode(case["proofPdfBase64"]["result"])}


@pytest.mark.parametrize("case", DIELINES["pdfTitles"], ids=lambda case: case["title"])
async def test_proof_pdf_titles(engine: PythonEngineClient, case: dict[str, str]) -> None:
    pdf = await engine.to_proof_pdf("STE", STE, case["title"])
    assert pdf == base64.b64decode(case["pdfBase64"])
    assert pdf.startswith(b"%PDF-1.4\n") and pdf.endswith(b"%%EOF\n")


async def test_proof_pdf_title_bytes_above_ascii(engine: PythonEngineClient) -> None:
    # toProofPdf keeps the low byte of each UTF-16 unit: é stays one byte (0xE9),
    # 中 (U+4E2D) becomes 0x2D, and the two halves of 😀 become 0x3D 0x00.
    pdf = await engine.to_proof_pdf("STE", STE, "Café 中文 😀")
    assert b"dieline proof - Caf\xe9 -\x87 =\x00) Tj" in pdf


async def test_graph_hash_is_the_shared_canonical_hash(engine: PythonEngineClient) -> None:
    inst = await engine.instantiate("STE", STE)
    assert canonical_hash(inst.graph) == inst.graph_hash == "f0f35ad5"


# ----------------------------------------------- the generated corpus ---


def _num(v: float) -> float | str:
    return v if math.isfinite(v) else js_number_to_string(v)


def _digest(data: str | bytes) -> str:
    return hashlib.sha256(data if isinstance(data, bytes) else data.encode()).hexdigest()[:16]


def corpus_result(case: dict[str, Any]) -> dict[str, Any]:
    """What dump_dieline_corpus.mjs's run() records, computed with the Python engine."""
    body = json.loads(case["input"])
    try:
        inst = D.instantiate(body["templateCode"], body["params"])
    except DomainError as error:
        return {"throws": str(error)}
    g = inst.graph
    sb = D.sheet_bounds(g)
    areas = [[p["id"], _num(abs(D.polygon_area(p["polygon"])))] for p in g["panels"]]
    result = {
        "graph": _digest(js_stringify(g)),
        "graphHash": D.graph_hash(g),
        "rules": [issue["rule"] for issue in inst.issues],
        "issues": _digest(js_stringify(inst.issues)),
        "sheetBounds": [_num(sb[k]) for k in ("minX", "minY", "maxX", "maxY")],
        "panelAreas": _digest(js_stringify(areas)),
        "printedAreaMm2": _num(D.printed_area_mm2(g)),
        "svg": _digest(D.to_svg(g)),
        "dxf": _digest(D.to_dxf(g)),
        "cf2": _digest(D.to_cf2(g, case["orderName"])),
        "pdf": _digest(D.to_proof_pdf(g, case["title"])),
    }
    # Numbers as JavaScript prints them, then read back the way the fixture was
    # read: 1.1e19 must compare equal to the fixture's 11000000000000000000.
    return json.loads(js_stringify(result))


def _family(case: dict[str, Any]) -> str:
    code = json.loads(case["input"])["templateCode"]
    return code if code in D.REGISTRY else "not a template"


@pytest.mark.parametrize("family", [*D.REGISTRY, "not a template"])
def test_corpus_matches_typescript(family: str) -> None:
    cases = [(i, case) for i, case in enumerate(CORPUS) if _family(case) == family]
    assert len(cases) > 50
    wrong = []
    for i, case in cases:
        expected = {k: v for k, v in case.items() if k not in ("input", "title", "orderName")}
        got = corpus_result(case)
        if got != expected:
            fields = sorted(k for k in expected.keys() | got.keys() if got.get(k) != expected.get(k))
            wrong.append(f"case {i} {case['input']}: {', '.join(fields)}")
    assert wrong == [], f"{len(wrong)} of {len(cases)} differ:\n" + "\n".join(wrong[:20])


def test_corpus_covers_the_hard_cases() -> None:
    # The generator is random: make sure it still reaches what it is meant to.
    outcomes = [{k: v for k, v in case.items() if k != "input"} for case in CORPUS]
    messages = {case.get("throws", "").split(":")[0] for case in outcomes}
    assert {
        "Unknown dieline template",
        "def.required is not iterable",
        "LABEL requires wrapWidth or diameter",
        "wrapLabel",
    } <= messages
    assert any(m.startswith("Param ") for m in messages)
    assert any(m.endswith(" graph is missing param tuckDepth") for m in messages)
    # Bounds can be infinite but never NaN (a NaN never wins a comparison);
    # areas can be NaN (Infinity - Infinity).
    assert "Infinity" in [b for case in outcomes for b in case.get("sheetBounds", [])]
    assert "NaN" in [case.get("printedAreaMm2") for case in outcomes]
    assert sum("throws" not in case and case["rules"] == [] for case in outcomes) > 1000


@pytest.mark.skipif(not (REPO_ROOT / "packages" / "dielines").exists(), reason="needs the full repository")
@pytest.mark.skipif(not node_runs_typescript(), reason="needs Node 22.18+ to run the TS engine")
def test_corpus_is_up_to_date(tmp_path: Path) -> None:
    subprocess.run(["node", str(CORPUS_SCRIPT), str(tmp_path)], check=True, capture_output=True, timeout=120)
    assert (tmp_path / "dieline_corpus.json").read_bytes() == (
        FIXTURES / "dieline_corpus.json"
    ).read_bytes(), "dieline_corpus.json is out of date: run `node backend/tools/dump_dieline_corpus.mjs`"


# ------------------------------------------------- inputs and errors ---


@pytest.mark.parametrize("code", sorted(OBJECT_PROTOTYPE_KEYS))
def test_inherited_names_fail_like_typescript(code: str) -> None:
    with pytest.raises(DomainError, match="^def.required is not iterable$"):
        D.instantiate(code, STE)


@pytest.mark.parametrize(
    "value",
    [None, 0, -0.0, -1, "90", True, False, [90], {"v": 90}, 10**400, math.inf, math.nan],
    ids=repr,
)
def test_required_params_must_be_positive_finite_numbers(value: object) -> None:
    # 10**400: JSON.parse reads those digits as Infinity, so TS refuses it too.
    with pytest.raises(DomainError, match="^Param L must be a positive number$"):
        D.instantiate("STE", {**STE, "L": value})


def test_required_params_accept_python_ints_and_huge_whole_numbers() -> None:
    assert D.instantiate("STE", {**STE, "L": 2**60}).graph["params"]["L"] == float(2**60)
    assert D.instantiate("STE", {**STE, "L": 5e-324}).graph["params"]["L"] == 5e-324


def test_null_optional_params_take_the_default() -> None:
    # `p.tuckDepth ?? (W - t - 1)`: null falls back, 0 does not.
    assert D.instantiate("STE", {**STE, "tuckDepth": None}).graph["params"]["tuckDepth"] == 38.5
    assert D.instantiate("STE", {**STE, "tuckDepth": 0}).graph["params"]["tuckDepth"] == 0


@pytest.mark.parametrize("value", ["16", True, [16]], ids=repr)
def test_optional_params_that_are_not_numbers_are_refused(value: object) -> None:
    # TS would coerce ("16" + 40 is "1640"); the API only ever sends numbers.
    with pytest.raises(TypeError, match="^dieline param glueTabWidth must be a number"):
        D.instantiate("STE", {**STE, "glueTabWidth": value})


@pytest.mark.parametrize(
    "params",
    [
        {"wrapWidth": -5, "diameter": 64, "height": 90},  # the given wrapWidth wins over diameter
        {"wrapWidth": 0, "diameter": 64, "height": 90},  # 0 is not null: no fallback either
        {"wrapWidth": 0.004, "height": 90},  # rounds to 0
    ],
)
def test_label_width_refused_inside_the_builder(params: dict[str, float]) -> None:
    with pytest.raises(DomainError, match="^wrapLabel: provide wrapWidth or diameter$"):
        D.instantiate("LABEL", params)


async def test_overflow_is_carried_not_raised(engine: PythonEngineClient) -> None:
    # The fixture case "STE so long the sheet width overflows": no exception.
    # The declared sheet is still finite (2e306), but rounding a point to
    # 0.01 mm computes x * 100, which overflows to Infinity: the cut outline's
    # bounds are infinite and the JSON graph has null there, as with the bridge.
    params = {"L": 1e306, "W": 40, "H": 150}
    assert (await engine.sheet_bounds("STE", params))["maxX"] == math.inf
    inst = await engine.instantiate("STE", params)
    assert inst.graph["sheet"]["maxX"] == 2e306
    assert any(point["x"] is None for point in inst.graph["cutLoops"][0])
    assert len(inst.issues) == 6


async def test_instantiate_returns_json_values_like_the_bridge(engine: PythonEngineClient) -> None:
    graph = (await engine.instantiate("STE", STE)).graph
    # Whole numbers come back as ints and -0 as 0, as JSON.parse gave them.
    assert graph["params"]["L"] == 90 and type(graph["params"]["L"]) is int
    assert graph["params"]["tuckDepth"] == 38.5
    assert graph["sheet"] == {"minX": 0, "minY": -38.5, "maxX": 276, "maxY": 188.5}


# ---------------------------- packages/dielines/test, ported (TS engine tests) ---


def close(a: float, b: float) -> bool:
    """golden.test.ts's eq(): equal to 0.01 mm."""
    return round(a * 100) == round(b * 100)


def test_golden_ste_sheet_bounds_and_census() -> None:
    g = D.instantiate("STE", STE).graph
    sb = D.sheet_bounds(g)
    assert all(close(sb[k], v) for k, v in {"minX": 0, "minY": -38.5, "maxX": 276, "maxY": 188.5}.items())
    assert (len(g["panels"]), len(g["creases"])) == (13, 12)


def test_golden_ste_key_panel_vertices() -> None:
    panels = {p["id"]: p["polygon"] for p in D.instantiate("STE", STE).graph["panels"]}
    assert close(panels["front"][0]["x"], 56) and close(panels["front"][0]["y"], 0)
    assert close(panels["front"][2]["x"], 146) and close(panels["front"][2]["y"], 150)
    # Upward flaps are CCW on disk (BLOCKERS B3/E2): [hinge-a, hinge-b, outer-b, outer-a].
    assert close(panels["tuck-top-front"][2]["y"], 188.5)
    assert close(panels["dust-top-left"][2]["y"], 180)


@pytest.mark.parametrize(
    ("code", "params", "bounds", "census"),
    [
        ("MAILER", {"L": 220, "W": 160, "H": 60}, (-60, -60, 280, 418), (7, 6)),
        ("RSC", {"L": 300, "W": 200, "H": 150}, (0, -100, 1035, 250), (13, 12)),
    ],
)
def test_golden_sheet_bounds_and_census(
    code: str, params: dict[str, float], bounds: tuple[float, ...], census: tuple[int, int]
) -> None:
    g = D.instantiate(code, params).graph
    assert all(close(got, want) for got, want in zip(D.sheet_bounds(g).values(), bounds, strict=True))
    assert (len(g["panels"]), len(g["creases"])) == census


def test_graph_hash_deterministic_across_instances() -> None:
    a, b = D.instantiate("STE", STE).graph, D.instantiate("STE", STE).graph
    assert js_stringify(a) == js_stringify(b) and D.graph_hash(a) == D.graph_hash(b)


def test_cf2_header_records_and_one_line_per_segment() -> None:
    g = D.instantiate("STE", STE).graph
    lines = D.to_cf2(g, "demo-order").strip().splitlines()
    assert lines[0] == "RE,1"
    assert any(line.startswith("UN,3,4,1,MM") for line in lines)
    assert any(line.startswith("OI,demo-order") for line in lines)
    assert sum(line.endswith(",CV") for line in lines) == sum(len(loop) for loop in g["cutLoops"])
    assert sum(line.endswith(",CR") for line in lines) == len(g["creases"])


TEMPLATES2_CASES = [
    ("RTE", {"L": 90, "W": 40, "H": 150}),
    ("RTE", {"L": 100, "W": 60, "H": 200, "boardThickness": 0.6}),
    ("AUTO_BOTTOM", {"L": 90, "W": 40, "H": 150}),
    ("AUTO_BOTTOM", {"L": 120, "W": 50, "H": 180}),
    ("TRAY", {"L": 300, "W": 200, "H": 150}),
    ("TRAY", {"L": 120, "W": 90, "H": 40}),
    ("TWO_PIECE", {"L": 100, "W": 80, "H": 120}),
    ("TWO_PIECE", {"L": 150, "W": 100, "H": 90, "lidWallFraction": 0.5}),
    ("SLEEVE", {"L": 200, "W": 120, "bandHeight": 80}),
    ("SLEEVE", {"L": 60, "W": 40, "bandHeight": 30, "overlap": 16}),
    ("POUCH", {"width": 100, "height": 150}),
    ("POUCH", {"width": 80, "height": 120, "sealBand": 12}),
    ("LABEL", {"diameter": 64, "height": 90}),
    ("LABEL", {"wrapWidth": 200, "height": 120}),
]


@pytest.mark.parametrize(
    ("code", "params"), TEMPLATES2_CASES, ids=lambda v: json.dumps(v) if isinstance(v, dict) else v
)
def test_template_structure_valid(code: str, params: dict[str, float]) -> None:
    inst = D.instantiate(code, params)
    g = inst.graph
    assert [i for i in inst.issues if i["severity"] == "error"] == []
    # The fold tree reaches every panel from the root panel(s).
    children = {c["childId"] for c in g["creases"]}
    reached = {p["id"] for p in g["panels"] if p["id"] not in children}
    assert reached
    grew = True
    while grew:
        grew = False
        for c in g["creases"]:
            if c["parentId"] in reached and c["childId"] not in reached:
                reached.add(c["childId"])
                grew = True
    assert len(reached) == len(g["panels"])
    sb = D.sheet_bounds(g)
    assert sb["maxX"] > sb["minX"] and sb["maxY"] > sb["minY"]
    assert len(g["cutLoops"]) >= 1 and len(g["panels"]) >= 2
    assert all(len(p["polygon"]) >= 3 for p in g["panels"])


def test_label_requires_wrap_width_or_diameter() -> None:
    with pytest.raises(DomainError, match="^LABEL requires wrapWidth or diameter$"):
        D.instantiate("LABEL", {"height": 90})


def test_sleeve_undersized_lap_errors() -> None:
    inst = D.instantiate("SLEEVE", {"L": 200, "W": 120, "bandHeight": 80, "overlap": 10})
    assert any(i["rule"] == "MIN_LAP" and i["severity"] == "error" for i in inst.issues)


def test_printed_area_sanity_value() -> None:
    # The value the cost port relies on: four body panels, 2 x 90 x 150 + 2 x 40 x 150.
    assert D.printed_area_mm2(D.instantiate("STE", STE).graph) == 39000.0
