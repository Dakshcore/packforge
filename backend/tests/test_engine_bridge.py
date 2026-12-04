"""The real engine bridge (services/engine-bridge) through HttpEngineClient.

Starts the bridge with Node, exactly as documented in its README, on a free
port. Every endpoint is checked against tests/fixtures/engine_*.json, which
tools/dump_engine_fixtures.mjs writes by calling the same TypeScript functions
in-process: what comes through the bridge must equal what apps/api would get.
The TypeScript engine tests that the API relies on are ported at the end.

AI calls use the mock provider (or "remote" with only an OpenAI key, whose
directions and artwork are the mock's too): nothing here calls a network.
Skipped without Node 22.18+.
"""

import asyncio
import base64
import json
import math
import os
import queue
import re
import socket
import subprocess
import threading
import time
from collections.abc import AsyncIterator, Iterator
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import urlsplit

import httpx
import pytest

from app.domain.cost import CostInput, estimate_cost
from app.domain.shared import DomainError, canonical_hash, create_design_document
from app.engine import AiProviderError, AiProviderMisconfigured, EngineUnavailable, HttpEngineClient
from tests.dbtools import REPO_ROOT
from tests.helpers import load_fixture
from tests.test_cost import MODEL as COST_MODEL
from tests.test_cost import encode as encode_cost
from tests.test_cost import expected as expected_cost
from tests.test_shared_fixtures import node_runs_typescript

SERVER = REPO_ROOT / "services" / "engine-bridge" / "server.mts"
START_COMMAND = ["node", "--experimental-strip-types", str(SERVER)]

pytestmark = [
    pytest.mark.skipif(
        not (REPO_ROOT / "packages" / "dielines").exists(), reason="needs the full repository"
    ),
    pytest.mark.skipif(not node_runs_typescript(), reason="needs Node 22.18+ to run the engine bridge"),
]

DIELINES = load_fixture("engine_dielines.json")
PREFLIGHT = load_fixture("engine_preflight.json")
AI = load_fixture("engine_ai.json")
STE = {"L": 90, "W": 40, "H": 150}


# ------------------------------------------------------------- the bridge ---


@dataclass
class Bridge:
    process: subprocess.Popen[str]
    url: str
    output: list[str] = field(default_factory=list)

    @property
    def port(self) -> int:
        port = urlsplit(self.url).port
        assert port is not None
        return port

    def stop(self) -> None:
        self.process.terminate()
        try:
            self.process.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.process.kill()
            self.process.wait()


def bridge_env(**extra: str) -> dict[str, str]:
    """This environment minus anything that configures the bridge or AI, plus `extra`."""
    prefixes = ("ENGINE_BRIDGE_", "AI_", "REPLICATE_", "OPENAI_")
    env = {k: v for k, v in os.environ.items() if not k.startswith(prefixes)}
    env["ENGINE_BRIDGE_PORT"] = "0"  # any free port; the bridge prints which
    env.update(extra)
    return env


def start_bridge(**extra_env: str) -> Bridge:
    process = subprocess.Popen(
        START_COMMAND,
        cwd=REPO_ROOT,
        env=bridge_env(**extra_env),
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        encoding="utf-8",
    )
    lines: queue.Queue[str | None] = queue.Queue()

    def pump() -> None:
        # Keeps reading for the bridge's whole life, so its output pipe never fills up.
        assert process.stdout is not None
        for line in process.stdout:
            lines.put(line.rstrip("\n"))
        lines.put(None)

    threading.Thread(target=pump, daemon=True).start()
    output: list[str] = []
    deadline = time.monotonic() + 30
    while True:
        try:
            line = lines.get(timeout=max(0.1, deadline - time.monotonic()))
        except queue.Empty:
            process.kill()
            raise RuntimeError("engine bridge did not start within 30 s:\n" + "\n".join(output)) from None
        if line is None:
            raise RuntimeError("engine bridge exited:\n" + "\n".join(output))
        output.append(line)
        match = re.search(r"engine-bridge listening on (http://\S+)", line)
        if match:
            return Bridge(process, match[1], output)


@pytest.fixture(scope="module")
def bridge() -> Iterator[Bridge]:
    b = start_bridge()
    yield b
    b.stop()


@pytest.fixture
async def engine(bridge: Bridge) -> AsyncIterator[HttpEngineClient]:
    client = HttpEngineClient(bridge.url)  # no AI settings: the mock provider
    yield client
    await client.aclose()


@pytest.fixture
async def raw(bridge: Bridge) -> AsyncIterator[httpx.AsyncClient]:
    """Plain HTTP to the bridge, for requests HttpEngineClient never sends."""
    async with httpx.AsyncClient(base_url=bridge.url, trust_env=False) as client:
        yield client


# ---------------------------------------------------------------- helpers ---


def ordered(value: Any) -> Any:
    """`value` with key order made significant: dicts become lists of pairs."""
    if isinstance(value, dict):
        return [(key, ordered(item)) for key, item in value.items()]
    if isinstance(value, list):
        return [ordered(item) for item in value]
    return value


def number(value: Any) -> float:
    """A fixture number: finite numbers as they are, others as the bridge's strings."""
    return float(value)


def same_number(a: float, b: float) -> bool:
    return a == b or (math.isnan(a) and math.isnan(b))


async def outcome(call: Any) -> dict[str, Any]:
    """{"result": ...} or {"throws": message}, the fixtures' format for engine calls."""
    try:
        return {"result": await call}
    except DomainError as error:
        return {"throws": str(error)}


async def ai_outcome(call: Any) -> dict[str, Any]:
    """The fixtures' format for AI calls."""
    try:
        return {"result": await call}
    except AiProviderMisconfigured as error:
        return {"error": {"kind": "config", "message": str(error)}}
    except AiProviderError as error:
        return {"error": {"kind": "provider", "message": error.message, "provider": error.provider}}


# ------------------------------------------------------- server behaviour ---


def test_start_line_and_health(bridge: Bridge) -> None:
    assert bridge.output[-1] == f"engine-bridge listening on http://127.0.0.1:{bridge.port}"
    response = httpx.get(bridge.url + "/health", trust_env=False)
    assert (response.status_code, response.json()) == (200, {"result": {"status": "ok"}})
    assert response.headers["content-type"] == "application/json; charset=utf-8"


def other_addresses_of_this_machine() -> list[tuple[int, str]]:
    """Addresses that reach this machine but are not 127.0.0.1."""
    found = [(socket.AF_INET, "127.0.0.2")]  # also loopback on Linux: reachable only with a wildcard bind
    if socket.has_ipv6:
        found.append((socket.AF_INET6, "::1"))
    try:
        # Connecting a UDP socket sends nothing; it only picks the outgoing interface.
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
            probe.connect(("192.0.2.1", 9))
            address = probe.getsockname()[0]
        if not address.startswith("127."):
            found.append((socket.AF_INET, address))
    except OSError:
        pass  # no network interface besides loopback
    return found


def test_listens_on_127_0_0_1_only(bridge: Bridge) -> None:
    with socket.create_connection(("127.0.0.1", bridge.port), timeout=5):
        pass
    for family, address in other_addresses_of_this_machine():
        with socket.socket(family, socket.SOCK_STREAM) as s:
            s.settimeout(2)
            with pytest.raises(OSError):
                s.connect((address, bridge.port))


def test_invalid_port_setting_stops_the_bridge() -> None:
    done = subprocess.run(
        START_COMMAND,
        cwd=REPO_ROOT,
        env=bridge_env(ENGINE_BRIDGE_PORT="abc"),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 1
    assert 'ENGINE_BRIDGE_PORT must be an integer from 0 to 65535, got "abc"' in done.stderr


def test_port_in_use_stops_the_bridge(bridge: Bridge) -> None:
    done = subprocess.run(
        START_COMMAND,
        cwd=REPO_ROOT,
        env=bridge_env(ENGINE_BRIDGE_PORT=str(bridge.port)),
        capture_output=True,
        text=True,
        timeout=30,
    )
    assert done.returncode == 1
    assert f"cannot listen on 127.0.0.1:{bridge.port}" in done.stderr


async def test_requests_the_client_never_sends(raw: httpx.AsyncClient) -> None:
    def error(response: httpx.Response) -> tuple[int, str, str]:
        e = response.json()["error"]
        return response.status_code, e["kind"], e["message"]

    assert error(await raw.post("/dielines/to-svg", content=b"{"))[:2] == (400, "bad_request")
    assert error(await raw.post("/dielines/to-svg", json=[1])) == (
        400,
        "bad_request",
        "body must be a JSON object",
    )
    assert error(await raw.post("/dielines/to-svg", json={"templateCode": "STE"})) == (
        400,
        "bad_request",
        "missing field: params",
    )
    assert error(await raw.post("/ai/provider-name", json={"env": "AI_PROVIDER=mock"})) == (
        400,
        "bad_request",
        "env must be an object of AI settings",
    )
    assert error(await raw.post("/nope", json={})) == (404, "not_found", "no such endpoint: POST /nope")
    assert error(await raw.post("/constructor", json={})) == (
        404,
        "not_found",
        "no such endpoint: POST /constructor",
    )
    assert error(await raw.get("/dielines/to-svg")) == (405, "bad_request", "use POST /dielines/to-svg")
    assert error(await raw.post("/health")) == (405, "bad_request", "use GET /health")


async def test_bad_requests_are_engine_unavailable_not_domain_errors(engine: HttpEngineClient) -> None:
    with pytest.raises(EngineUnavailable, match=r"bad_request\): missing field: params"):
        await engine._call("/dielines/instantiate", {"templateCode": "STE"})
    with pytest.raises(EngineUnavailable, match="not_found"):
        await engine._call("/dielines/graph-hash", {})


async def test_concurrent_calls(engine: HttpEngineClient) -> None:
    case = DIELINES["cases"][0]
    calls = [engine.to_svg("STE", STE) for _ in range(10)]
    calls += [engine.printed_area_mm2("STE", STE) for _ in range(10)]
    calls += [engine.generate_direction_set(json.loads(AI["directions"][0]["request"])) for _ in range(5)]
    results = await asyncio.gather(*calls)
    assert results[:10] == [case["svg"]["result"]] * 10
    assert results[10:20] == [39000.0] * 10
    assert len({json.dumps(r.directions) for r in results[20:]}) == 1


# A second bridge with a small body limit, started with AI settings in its own
# environment that it must ignore.
@pytest.fixture(scope="module")
def strict_bridge() -> Iterator[Bridge]:
    b = start_bridge(
        ENGINE_BRIDGE_MAX_BODY_BYTES="2000", AI_PROVIDER="flux", OPENAI_API_KEY="from-the-environment"
    )
    yield b
    b.stop()


async def test_body_limit(strict_bridge: Bridge) -> None:
    engine = HttpEngineClient(strict_bridge.url)
    assert await engine.printed_area_mm2("STE", STE) == 39000
    doc = {"panels": [{"panelId": "front", "texts": [{"text": "x" * 3000}]}]}
    with pytest.raises(EngineUnavailable, match="request body is larger than 2000 bytes"):
        await engine.run_preflight(doc)
    # The connection is still usable after the refusal.
    assert await engine.printed_area_mm2("STE", STE) == 39000
    await engine.aclose()


async def test_the_bridge_ignores_ai_settings_in_its_own_environment(strict_bridge: Bridge) -> None:
    engine = HttpEngineClient(strict_bridge.url)  # sends no AI settings: providerFromEnv({}) is the mock
    assert await engine.ai_provider_name() == "mock-procedural-v1"
    await engine.aclose()


@pytest.fixture
def stopped_bridge_url() -> str:
    b = start_bridge()
    b.stop()
    return b.url


async def test_a_stopped_bridge_is_engine_unavailable(stopped_bridge_url: str) -> None:
    engine = HttpEngineClient(stopped_bridge_url)
    with pytest.raises(EngineUnavailable, match="unreachable"):
        await engine.instantiate("STE", STE)
    await engine.aclose()


# ------------------------------------------- every endpoint vs. the fixtures ---


async def test_templates(engine: HttpEngineClient) -> None:
    assert ordered(await engine.templates()) == ordered(DIELINES["templates"])


@pytest.mark.parametrize("case", DIELINES["cases"], ids=lambda case: case["name"])
async def test_dieline_case_matches_typescript(engine: HttpEngineClient, case: dict[str, Any]) -> None:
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
        assert all(same_number(got["result"][k], number(v)) for k, v in expected["result"].items())

    got = await outcome(engine.panel_areas_mm2(code, params))
    expected = case["panelAreas"]
    if "throws" in expected:
        assert got == expected
    else:
        assert list(got["result"]) == [panel_id for panel_id, _ in expected["result"]]
        assert all(same_number(got["result"][i], number(a)) for i, a in expected["result"])

    got = await outcome(engine.printed_area_mm2(code, params))
    expected = case["printedAreaMm2"]
    if "throws" in expected:
        assert got == expected
    else:
        assert same_number(got["result"], number(expected["result"]))

    if "svg" not in case:
        return
    assert await outcome(engine.to_svg(code, params)) == case["svg"]
    assert await outcome(engine.to_dxf(code, params)) == case["dxf"]
    assert await outcome(engine.to_cf2(code, params, DIELINES["orderName"])) == case["cf2"]
    assert await outcome(engine.to_cf2(code, params)) == case["cf2DefaultOrderName"]
    got = await outcome(engine.to_proof_pdf(code, params, DIELINES["orderName"]))
    assert got == {"result": base64.b64decode(case["proofPdfBase64"]["result"])}


@pytest.mark.parametrize("case", DIELINES["pdfTitles"], ids=lambda case: case["title"])
async def test_proof_pdf_bytes_survive_base64(engine: HttpEngineClient, case: dict[str, str]) -> None:
    pdf = await engine.to_proof_pdf("STE", STE, case["title"])
    assert pdf == base64.b64decode(case["pdfBase64"])
    assert pdf.startswith(b"%PDF-1.4\n") and pdf.endswith(b"%%EOF\n")


async def test_proof_pdf_title_bytes_above_ascii(engine: HttpEngineClient) -> None:
    # toProofPdf keeps the low byte of each UTF-16 unit: é stays one byte (0xE9),
    # 中 (U+4E2D) becomes 0x2D, and the two halves of 😀 become 0x3D 0x00.
    pdf = await engine.to_proof_pdf("STE", STE, "Café 中文 😀")
    assert b"dieline proof - Caf\xe9 -\x87 =\x00) Tj" in pdf


async def test_graph_hash_is_the_shared_canonical_hash(engine: HttpEngineClient) -> None:
    # graphHash and canonicalHash are both fnv1a(JSON.stringify(x)), so the
    # Python port of packages/shared gives the same hash for a graph read back
    # from the bridge. The engine port (later) can compute it in Python.
    for case in DIELINES["cases"]:
        if "result" in case["instantiate"]:
            inst = await engine.instantiate(**_dieline_args(case))
            assert canonical_hash(inst.graph) == inst.graph_hash, case["name"]


def _dieline_args(case: dict[str, Any]) -> dict[str, Any]:
    body = json.loads(case["input"])
    return {"template_code": body["templateCode"], "params": body["params"]}


@pytest.mark.parametrize("case", PREFLIGHT["cases"], ids=lambda case: case["name"])
async def test_preflight_case_matches_typescript(engine: HttpEngineClient, case: dict[str, Any]) -> None:
    got = await outcome(engine.run_preflight(json.loads(case["doc"])))
    if "result" in got:
        generated_at = got["result"].pop("generatedAt")
        assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d{3}Z", generated_at)
    assert ordered(got) == ordered({k: v for k, v in case.items() if k in ("result", "throws")})


@pytest.mark.parametrize("case", AI["provider"], ids=lambda case: case["name"])
async def test_ai_provider_name_matches_typescript(bridge: Bridge, case: dict[str, Any]) -> None:
    engine = HttpEngineClient(bridge.url, ai_env=case["env"])
    got = await ai_outcome(engine.ai_provider_name())
    await engine.aclose()
    if "result" in got:
        got = {"result": {"provider": got["result"]}}
    assert got == {k: v for k, v in case.items() if k in ("result", "error")}


@pytest.mark.parametrize("case", AI["directions"], ids=lambda case: case["name"])
async def test_direction_set_matches_typescript(bridge: Bridge, case: dict[str, Any]) -> None:
    engine = HttpEngineClient(bridge.url, ai_env=case["env"])
    got = await ai_outcome(engine.generate_direction_set(json.loads(case["request"])))
    await engine.aclose()
    if "result" in got:
        got = {"result": {"provider": got["result"].provider, "directions": got["result"].directions}}
    assert ordered(got) == ordered({k: v for k, v in case.items() if k in ("result", "error")})


@pytest.mark.parametrize("case", AI["artwork"], ids=lambda case: case["name"])
async def test_panel_artwork_matches_typescript(bridge: Bridge, case: dict[str, Any]) -> None:
    engine = HttpEngineClient(bridge.url, ai_env=case["env"])
    got = await ai_outcome(engine.generate_panel_artwork(json.loads(case["request"])))
    await engine.aclose()
    if "result" in got:
        got = {"result": {"provider": got["result"].provider, "svg": got["result"].svg}}
    assert got == {k: v for k, v in case.items() if k in ("result", "error")}


# --------------------------------------------------------- error mapping ---


async def test_engine_errors_keep_their_message(engine: HttpEngineClient) -> None:
    with pytest.raises(DomainError) as caught:
        await engine.instantiate("NOPE", {})
    assert type(caught.value) is DomainError
    assert str(caught.value) == "Unknown dieline template: NOPE"
    with pytest.raises(DomainError, match="^Param W must be a positive number$"):
        await engine.printed_area_mm2("STE", {"L": 90, "W": 0, "H": 150})
    with pytest.raises(DomainError, match="^doc.panels is not iterable$"):
        await engine.run_preflight({"templateCode": "STE", "params": STE})


async def test_printed_area_sanity_value(engine: HttpEngineClient) -> None:
    # The value the cost port relies on: four body panels, 2 x 90 x 150 + 2 x 40 x 150.
    assert await engine.printed_area_mm2("STE", STE) == 39000.0


async def test_ai_errors(bridge: Bridge) -> None:
    engine = HttpEngineClient(bridge.url)
    request = json.loads(AI["directions"][0]["request"]) | {"count": "x"}
    with pytest.raises(AiProviderError) as caught:
        await engine.generate_direction_set(request)
    assert (caught.value.provider, caught.value.message) == (
        "mock-procedural-v1",
        "provider returned fewer than 6 directions",
    )
    await engine.aclose()
    engine = HttpEngineClient(bridge.url, ai_env={"AI_PROVIDER": "remote"})
    with pytest.raises(
        AiProviderMisconfigured, match="^AI_PROVIDER=remote needs REPLICATE_API_TOKEN or OPENAI_API_KEY$"
    ):
        await engine.generate_panel_artwork(json.loads(AI["artwork"][0]["request"]))
    await engine.aclose()


# ------------------------------------------- ported TypeScript engine tests ---
# packages/dielines/test/golden.test.ts, cf2.test.ts, templates2.test.ts,
# packages/preflight/test/preflight.test.ts, packages/ai/test/directions.test.ts
# and the providerFromEnv part of remote.test.ts, run through the bridge.


def close(a: float, b: float) -> bool:
    """golden.test.ts's eq(): equal to 0.01 mm."""
    return round(a * 100) == round(b * 100)


async def test_golden_ste_sheet_bounds_and_census(engine: HttpEngineClient) -> None:
    sb = await engine.sheet_bounds("STE", STE)
    assert all(close(sb[k], v) for k, v in {"minX": 0, "minY": -38.5, "maxX": 276, "maxY": 188.5}.items())
    graph = (await engine.instantiate("STE", STE)).graph
    assert (len(graph["panels"]), len(graph["creases"])) == (13, 12)


async def test_golden_ste_key_panel_vertices(engine: HttpEngineClient) -> None:
    panels = {p["id"]: p for p in (await engine.instantiate("STE", STE)).graph["panels"]}
    front = panels["front"]["polygon"]
    assert close(front[0]["x"], 56) and close(front[0]["y"], 0)
    assert close(front[2]["x"], 146) and close(front[2]["y"], 150)
    assert close(panels["tuck-top-front"]["polygon"][2]["y"], 188.5)
    assert close(panels["dust-top-left"]["polygon"][2]["y"], 180)


@pytest.mark.parametrize(
    ("code", "params", "bounds", "census"),
    [
        ("MAILER", {"L": 220, "W": 160, "H": 60}, (-60, -60, 280, 418), (7, 6)),
        ("RSC", {"L": 300, "W": 200, "H": 150}, (0, -100, 1035, 250), (13, 12)),
    ],
)
async def test_golden_sheet_bounds_and_census(
    engine: HttpEngineClient,
    code: str,
    params: dict[str, float],
    bounds: tuple[float, ...],
    census: tuple[int, int],
) -> None:
    sb = await engine.sheet_bounds(code, params)
    assert all(close(got, want) for got, want in zip(sb.values(), bounds, strict=True))
    graph = (await engine.instantiate(code, params)).graph
    assert (len(graph["panels"]), len(graph["creases"])) == census


async def test_graph_hash_deterministic_across_instances(engine: HttpEngineClient) -> None:
    a, b = await engine.instantiate("STE", STE), await engine.instantiate("STE", STE)
    assert json.dumps(a.graph) == json.dumps(b.graph) and a.graph_hash == b.graph_hash


async def test_cf2_header_records_and_one_line_per_segment(engine: HttpEngineClient) -> None:
    graph = (await engine.instantiate("STE", STE)).graph
    lines = (await engine.to_cf2("STE", STE, "demo-order")).strip().splitlines()
    assert lines[0] == "RE,1"
    assert any(line.startswith("UN,3,4,1,MM") for line in lines)
    assert any(line.startswith("OI,demo-order") for line in lines)
    assert sum(line.endswith(",CV") for line in lines) == sum(len(loop) for loop in graph["cutLoops"])
    assert sum(line.endswith(",CR") for line in lines) == len(graph["creases"])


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
async def test_template_structure_valid(
    engine: HttpEngineClient, code: str, params: dict[str, float]
) -> None:
    inst = await engine.instantiate(code, params)
    graph = inst.graph
    assert [i for i in inst.issues if i["severity"] == "error"] == []
    # The fold tree reaches every panel from the root panel(s).
    children = {c["childId"] for c in graph["creases"]}
    reached = {p["id"] for p in graph["panels"] if p["id"] not in children}
    assert reached
    grew = True
    while grew:
        grew = False
        for c in graph["creases"]:
            if c["parentId"] in reached and c["childId"] not in reached:
                reached.add(c["childId"])
                grew = True
    assert len(reached) == len(graph["panels"])
    sb = await engine.sheet_bounds(code, params)
    assert sb["maxX"] > sb["minX"] and sb["maxY"] > sb["minY"]
    assert len(graph["cutLoops"]) >= 1 and len(graph["panels"]) >= 2
    assert all(len(p["polygon"]) >= 3 for p in graph["panels"])


async def test_label_requires_wrap_width_or_diameter(engine: HttpEngineClient) -> None:
    with pytest.raises(DomainError, match="^LABEL requires wrapWidth or diameter$"):
        await engine.instantiate("LABEL", {"height": 90})


async def test_sleeve_undersized_lap_errors(engine: HttpEngineClient) -> None:
    inst = await engine.instantiate("SLEEVE", {"L": 200, "W": 120, "bandHeight": 80, "overlap": 10})
    assert any(i["rule"] == "MIN_LAP" and i["severity"] == "error" for i in inst.issues)


def doc_with(texts: list[dict[str, Any]]) -> dict[str, Any]:
    """preflight.test.ts's docWith(), built with the Python port of packages/shared."""
    doc: dict[str, Any] = dict(create_design_document("pf1", "proj", "STE", dict(STE), "SBS", 350))
    doc["panels"] = [
        {
            "panelId": "front",
            "graphics": [
                {"id": f"bc{i}", "kind": "barcode", "svg": "", "source": "engine", "digits": t["digits"]}
                for i, t in enumerate(t for t in texts if t.get("digits"))
            ],
            "texts": [
                {
                    "id": f"tx{i}",
                    "role": "marketing",
                    "text": "Hi",
                    "x": t["x"],
                    "y": t["y"],
                    "fontSizeMm": t["fontSizeMm"],
                    "fontFamily": "Inter",
                    "anchor": "start",
                    "color": "#000",
                }
                for i, t in enumerate(texts)
            ],
            "finishes": [],
        }
    ]
    return doc


async def test_preflight_clean_doc_passes_with_honest_not_run_entries(engine: HttpEngineClient) -> None:
    report = await engine.run_preflight(doc_with([{"x": 10, "y": 10, "fontSizeMm": 2}]))
    assert report["overallPass"]
    assert any(c["state"] == "NOT_RUN" and c["rule"] == "IMAGE_DPI" for c in report["checks"])
    assert any(c["state"] == "NOT_RUN" and c["rule"] == "TOTAL_INK_COVERAGE" for c in report["checks"])


@pytest.mark.parametrize(
    ("text", "rule"),
    [
        ({"x": 2, "y": 10, "fontSizeMm": 2}, "SAFE_ZONE"),
        ({"x": 10, "y": 10, "fontSizeMm": 0.7}, "MIN_FONT"),
        ({"x": 10, "y": 10, "fontSizeMm": 2, "digits": "8901234567891"}, "BARCODE_CHECKSUM"),
    ],
)
async def test_preflight_negative_cases_fail(
    engine: HttpEngineClient, text: dict[str, Any], rule: str
) -> None:
    report = await engine.run_preflight(doc_with([text]))
    assert not report["overallPass"]
    assert any(c["rule"] == rule and c["state"] == "FAIL" for c in report["checks"])


async def test_preflight_good_barcode_passes_checksum(engine: HttpEngineClient) -> None:
    report = await engine.run_preflight(
        doc_with([{"x": 10, "y": 10, "fontSizeMm": 2, "digits": "8901234567890"}])
    )
    assert any(c["rule"] == "BARCODE_CHECKSUM" and c["state"] == "PASS" for c in report["checks"])


DIRECTIONS_REQ: Any = {
    "productName": "Ashwagandha Gummies",
    "category": "supplement",
    "brandPalette": ["#f2ead9", "#23301c", "#c96f4a"],
    "toneWords": ["calm", "earthy"],
    "minimalism": 50,
    "count": 8,
    "baseSeed": 42,
}


async def test_direction_set_sorted_along_the_style_axis(engine: HttpEngineClient) -> None:
    dirs = (await engine.generate_direction_set(DIRECTIONS_REQ)).directions
    assert 6 <= len(dirs) <= 10
    assert all(a["minimalism"] <= b["minimalism"] for a, b in zip(dirs, dirs[1:], strict=False))
    assert all(len(d["rationale"]) > 10 for d in dirs)


async def test_same_seed_reproduces_identical_artwork(engine: HttpEngineClient) -> None:
    first = (await engine.generate_direction_set(DIRECTIONS_REQ)).directions[0]
    request: Any = {
        "direction": first,
        "panelId": "front",
        "role": "body",
        "widthMm": 90,
        "heightMm": 150,
        "productName": "X",
    }
    a1, a2 = await engine.generate_panel_artwork(request), await engine.generate_panel_artwork(request)
    assert a1.svg == a2.svg and a1.svg.startswith("<svg")


async def test_provider_from_env(bridge: Bridge) -> None:
    async def name(env: dict[str, str]) -> str:
        engine = HttpEngineClient(bridge.url, ai_env=env)
        try:
            return await engine.ai_provider_name()
        finally:
            await engine.aclose()

    assert await name({}) == "mock-procedural-v1"
    assert await name({"AI_PROVIDER": "mock", "OPENAI_API_KEY": "k"}) == "mock-procedural-v1"
    with pytest.raises(AiProviderMisconfigured, match="needs REPLICATE_API_TOKEN or OPENAI_API_KEY"):
        await name({"AI_PROVIDER": "remote"})
    with pytest.raises(AiProviderMisconfigured, match="must be mock or remote"):
        await name({"AI_PROVIDER": "flux"})
    assert await name({"AI_PROVIDER": "remote", "OPENAI_API_KEY": "k"}) == "openai:gpt-4o-mini"
    assert (
        await name({"AI_PROVIDER": "remote", "REPLICATE_API_TOKEN": "t", "REPLICATE_MODEL": "a/b"})
        == "replicate:a/b"
    )

    # Directions and (without a Replicate token) artwork stay on the deterministic grammar.
    copy_only = HttpEngineClient(bridge.url, ai_env={"AI_PROVIDER": "remote", "OPENAI_API_KEY": "k"})
    mock = HttpEngineClient(bridge.url)
    request: Any = DIRECTIONS_REQ | {"brandPalette": [], "toneWords": [], "count": 6, "baseSeed": 1}
    from_copy_only = await copy_only.generate_direction_set(request)
    from_mock = await mock.generate_direction_set(request)
    assert from_copy_only.directions == from_mock.directions
    art = json.loads(AI["artwork"][0]["request"])
    assert (await copy_only.generate_panel_artwork(art)).svg == (await mock.generate_panel_artwork(art)).svg
    await copy_only.aclose()
    await mock.aclose()


# --- the cost model through the real engine (prompts 4c and 5 together) ---


@pytest.mark.parametrize(
    "case", [case for case in COST_MODEL["estimate"] if case["engineCalled"]], ids=lambda case: case["name"]
)
async def test_cost_estimates_through_the_bridge_match_typescript(
    engine: HttpEngineClient, case: dict[str, Any]
) -> None:
    """tests/test_cost.py checks the cost maths with recorded areas; this asks the running engine instead."""
    cost_input = CostInput.model_validate(json.loads(case["input"]))
    try:
        result = {"result": encode_cost(await estimate_cost(cost_input, engine))}
    except DomainError as error:
        result = {"throws": str(error)}
    assert result == expected_cost(case)
