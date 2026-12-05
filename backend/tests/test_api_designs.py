"""The project and design routes (app/routers/designs.py, CONTRACT.md section 5.3) over HTTP.

Ports these cases of apps/api/test/e2e.test.mjs:
- "design versions are append-only and guarded against stale parents"
- "review trail: comments, approvals, Viewer cannot approve"
- "reorder forks a new head from a pinned version"
- "FREE plan allows 3 projects, then 402"
and adds a test for every other route and error path in 5.3, plus tests that
pin the TS oddities listed in PORTING_NOTES.md (prompt 7).
"""

import asyncio
from dataclasses import dataclass
from typing import Any

import httpx
import pytest

from app.auth import RequestCtx
from app.db.engine import create_engine
from app.db.session import create_sessionmaker
from app.design_store import append_version
from app.errors import HttpError
from tests.dbtools import fetch, run_script
from tests.helpers import who


def T(text_id: str, role: str, text: str, y: int) -> dict[str, Any]:  # noqa: N802  (the e2e test's name)
    return {
        "id": text_id, "role": role, "text": text, "x": 10, "y": y, "fontSizeMm": 2, "fontFamily": "Inter",
        "anchor": "start", "color": "#000",
    }  # fmt: skip


PANELS = [
    {
        "panelId": "back",
        "graphics": [
            {"id": "bc1", "kind": "barcode", "svg": "", "source": "engine", "digits": "8901234567890"}
        ],
        "texts": [
            T("t1", "net-quantity", "Net Qty: 100 g", 10),
            T("t2", "mrp", "MRP Rs. 299 incl. of all taxes", 20),
            T("t3", "manufacturer", "Mfd by ACME", 30),
            T("t4", "consumer-care", "care@acme.in", 40),
            T("t5", "country-of-origin", "Origin: India", 50),
            T("t6", "fssai-license", "FSSAI Lic. No. 10012345678901", 60),
            T("t7", "veg-mark", "[Veg]", 70),
            T("t8", "ingredients", "Ingredients: ...", 80),
        ],
        "finishes": [{"id": "f1", "kind": "foil", "path": "M0 0 L10 10"}],
    }
]
STE = {"templateCode": "STE", "params": {"L": 90, "W": 40, "H": 150}, "substrate": "SBS", "gsm": 350}
BRIEF = {
    "productName": "Masala",
    "category": "food",
    "fragile": False,
    "storage": "ambient",
    "channel": "retail_shelf",
    "quantityTiers": [1000],
    "style": {"minimalism": 50, "moodChips": [], "styleTransferOnly": False},
    "clarifications": [],
}


@dataclass
class Made:
    project_id: str
    design_id: str
    v1: str
    v2: str


async def make_design(api: httpx.AsyncClient, h: dict[str, str]) -> Made:
    """A project and a design with one content version (`makeDesign` in the e2e test)."""
    project = await api.post("/projects", headers=h, json={"name": "Masala box"})
    assert project.status_code == 201, project.json()
    design = await api.post("/projects/" + project.json()["id"] + "/designs", headers=h, json=STE)
    assert design.status_code == 201, design.json()
    v1 = design.json()["document"]["versionHash"]
    saved = await api.post(
        "/designs/" + design.json()["id"] + "/versions",
        headers=h,
        json={"parentVersionHash": v1, "panels": PANELS},
    )
    assert saved.status_code == 201, saved.json()
    return Made(project.json()["id"], design.json()["id"], v1, saved.json()["document"]["versionHash"])


def shape_a(status: int, message: str) -> dict[str, Any]:
    reasons = {
        400: "Bad Request",
        403: "Forbidden",
        404: "Not Found",
        409: "Conflict",
        422: "Unprocessable Entity",
    }
    return {"message": message, "error": reasons[status], "statusCode": status}


async def audit_rows(tables_url: str, action_prefix: str) -> list[tuple[Any, ...]]:
    return await fetch(
        tables_url,
        """SELECT "orgId", "actorId", action, "entityType", "entityId", data FROM "AuditEvent"
           WHERE action LIKE :prefix ORDER BY seq""",
        prefix=action_prefix + "%",
    )


# --- e2e cases ---


async def test_design_versions_are_append_only_and_guarded_against_stale_parents(
    engine_api: httpx.AsyncClient,
) -> None:
    h = who("u-d", "org-d")
    d = await make_design(engine_api, h)
    stale = await engine_api.post(
        "/designs/" + d.design_id + "/versions", headers=h, json={"parentVersionHash": d.v1, "panels": []}
    )
    assert stale.status_code == 409
    bad = await engine_api.post(
        "/designs/" + d.design_id + "/versions",
        headers=h,
        json={"parentVersionHash": d.v2, "panels": [{"panelId": "no-such-panel"}]},
    )
    assert bad.status_code == 422
    versions = (await engine_api.get("/designs/" + d.design_id + "/versions", headers=h)).json()
    assert [v["version"] for v in versions] == [1, 2]
    head = (await engine_api.get("/designs/" + d.design_id, headers=h)).json()
    assert head["document"]["versionHash"] == d.v2
    assert head["document"]["parentVersionHash"] == d.v1
    diff = await engine_api.get("/designs/" + d.design_id + "/diff?from=" + d.v1 + "&to=" + d.v2, headers=h)
    assert diff.status_code == 200
    # another org cannot see it
    assert (await engine_api.get("/designs/" + d.design_id, headers=who("u-x", "org-x"))).status_code == 404


async def test_review_trail_comments_approvals_viewer_cannot_approve(engine_api: httpx.AsyncClient) -> None:
    h = who("u-r", "org-r")
    d = await make_design(engine_api, h)
    comment = await engine_api.post(
        "/designs/" + d.design_id + "/comments",
        headers=h,
        json={
            "designVersionHash": d.v2,
            "body": "Logo too small @priya",
            "anchor": {"kind": "panel2d", "panelId": "back", "x": 5, "y": 5},
        },
    )
    assert comment.status_code == 201, comment.json()
    assert comment.json()["mentions"] == ["priya"]
    resolved = await engine_api.post("/comments/" + comment.json()["id"] + "/resolve", headers=h)
    assert resolved.json()["status"] == "resolved"
    viewer = who("u-r-view", "org-r", "Viewer")
    url = "/designs/" + d.design_id + "/approvals"
    assert (
        await engine_api.post(url, headers=viewer, json={"designVersionHash": d.v2, "decision": "approved"})
    ).status_code == 403
    changes = {"designVersionHash": d.v2, "decision": "changes-requested"}
    assert (await engine_api.post(url, headers=h, json=changes)).status_code == 201
    assert (
        await engine_api.post(url, headers=h, json={"designVersionHash": d.v2, "decision": "approved"})
    ).status_code == 201
    trail = (await engine_api.get(url, headers=viewer)).json()
    assert len(trail["trail"]) == 2
    assert trail["headDecision"] == "approved"


async def test_reorder_forks_a_new_head_from_a_pinned_version(engine_api: httpx.AsyncClient) -> None:
    h = who("u-o", "org-o")
    d = await make_design(engine_api, h)
    re = await engine_api.post(
        "/designs/" + d.design_id + "/reorder", headers=h, json={"pinnedVersionHash": d.v1, "qty": 5000}
    )
    assert re.status_code == 201, re.json()
    assert re.json()["document"]["version"] == 3
    assert re.json()["document"]["versionHash"] != d.v1
    assert re.json()["document"]["panels"] == []
    nope = await engine_api.post(
        "/designs/" + d.design_id + "/reorder", headers=h, json={"pinnedVersionHash": "nope", "qty": 1}
    )
    assert nope.status_code == 404
    versions = (await engine_api.get("/designs/" + d.design_id + "/versions", headers=h)).json()
    assert [v["version"] for v in versions] == [1, 2, 3]


async def test_free_plan_allows_3_projects_then_402(api: httpx.AsyncClient) -> None:
    h = who("u-p", "org-p")
    for i in range(3):
        assert (await api.post("/projects", headers=h, json={"name": "P" + str(i)})).status_code == 201
    refused = await api.post("/projects", headers=h, json={"name": "P4"})
    assert refused.status_code == 402
    assert refused.json() == {"statusCode": 402, "message": "Free plan allows 3 projects"}


# --- 17: POST /projects ---


async def test_create_project_returns_the_raw_row(api: httpx.AsyncClient, tables_url: str) -> None:
    response = await api.post("/projects", headers=who("u-p1", "org-p1"), json={"name": "Box"})
    assert response.status_code == 201
    row = response.json()
    assert list(row) == ["id", "orgId", "name", "brief", "createdAt"]
    assert (row["orgId"], row["name"], row["brief"]) == ("org-p1", "Box", None)
    assert row["createdAt"].endswith("Z")
    # The brief column is SQL NULL when no brief is sent.
    assert await fetch(tables_url, """SELECT brief IS NULL FROM "Project" """) == [(True,)]
    assert await audit_rows(tables_url, "project.") == [
        ("org-p1", "u-p1", "project.create", "Project", row["id"], None)
    ]


async def test_create_project_with_a_brief_returns_it_in_postgres_key_order(api: httpx.AsyncClient) -> None:
    response = await api.post(
        "/projects", headers=who("u-p2", "org-p2"), json={"name": "Box", "brief": BRIEF}
    )
    assert response.status_code == 201, response.json()
    brief = response.json()["brief"]
    assert brief == BRIEF
    # Prisma returns what jsonb stored: keys shortest first, then by bytes.
    assert list(brief) == [
        "style",
        "channel",
        "fragile",
        "storage",
        "category",
        "productName",
        "quantityTiers",
        "clarifications",
    ]
    assert list(brief["style"]) == ["moodChips", "minimalism", "styleTransferOnly"]


async def test_create_project_refusals_in_order(api: httpx.AsyncClient) -> None:
    viewer = who("u-p3v", "org-p3", "Viewer")
    h = who("u-p3", "org-p3")
    too_long = await api.post("/projects", headers=viewer, json={"name": "x" * 121})
    assert too_long.status_code == 400  # bad input before the role check
    assert [i["path"] for i in too_long.json()["issues"]] == ["name"]
    assert (await api.post("/projects", headers=viewer, json={"name": "a"})).json() == shape_a(
        403, "Viewers have read-only access"
    )
    # A Viewer with a bad brief is refused for the role first.
    assert (await api.post("/projects", headers=viewer, json={"name": "a", "brief": {}})).status_code == 403
    bad = await api.post("/projects", headers=h, json={"name": "a", "brief": {**BRIEF, "category": "toys"}})
    assert bad.status_code == 422
    assert bad.json() == {
        "message": "brief failed schema validation",
        "issues": [{"path": "$.category", "keyword": "enum", "message": "$.category: value not in enum"}],
    }
    # Any value that was sent is checked, null included: it is not an object.
    null = await api.post("/projects", headers=h, json={"name": "a", "brief": None})
    assert null.status_code == 422
    assert null.json()["message"] == "brief failed schema validation"
    assert (await api.get("/projects", headers=h)).json() == []


async def test_create_project_with_an_unknown_plan_is_404(api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-p4", "org-p4")
    await api.get("/me", headers=h)
    await run_script(tables_url, """UPDATE "Org" SET "planCode" = 'GOLD'""")
    assert (await api.post("/projects", headers=h, json={"name": "a"})).json() == shape_a(
        404, "plan not found"
    )


async def test_create_project_without_an_org_row_is_404(api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-p5", "org-p5")
    await api.get("/me", headers=h)
    await run_script(
        tables_url,
        """ALTER TABLE "User" DROP CONSTRAINT "User_orgId_fkey";
           DELETE FROM "LedgerEntry"; DELETE FROM "Org";""",
    )
    assert (await api.post("/projects", headers=h, json={"name": "a"})).json() == shape_a(
        404, "org not found"
    )


async def test_pro_plan_limit_message(api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-p6", "org-p6")
    await api.get("/me", headers=h)
    await run_script(
        tables_url,
        """UPDATE "Org" SET "planCode" = 'PRO';
           INSERT INTO "Project" (id, "orgId", name)
           SELECT 'p' || n, 'org-p6', 'x' FROM generate_series(1, 25) AS n""",
    )
    assert (await api.post("/projects", headers=h, json={"name": "a"})).json() == {
        "statusCode": 402,
        "message": "Pro plan allows 25 projects",
    }


async def test_concurrent_project_creation_respects_the_plan_limit(api: httpx.AsyncClient) -> None:
    # The per-org advisory lock makes the count-then-insert steps take turns.
    h = who("u-p7", "org-p7")
    await api.get("/me", headers=h)
    responses = await asyncio.gather(
        *(api.post("/projects", headers=h, json={"name": str(n)}) for n in range(6))
    )
    assert sorted(r.status_code for r in responses) == [201, 201, 201, 402, 402, 402]
    assert len((await api.get("/projects", headers=h)).json()) == 3


# --- 18-19: listing projects ---


async def test_list_projects_newest_first_with_short_designs(engine_api: httpx.AsyncClient) -> None:
    h = who("u-l", "org-l")
    d = await make_design(engine_api, h)
    second = (await engine_api.post("/projects", headers=h, json={"name": "Second"})).json()
    await engine_api.post("/projects", headers=who("u-l2", "org-l2"), json={"name": "Other org"})
    projects = (await engine_api.get("/projects", headers=h)).json()
    assert [p["id"] for p in projects] == [second["id"], d.project_id]
    assert list(projects[1]) == ["id", "orgId", "name", "brief", "createdAt", "designs"]
    assert projects[0]["designs"] == []
    assert projects[1]["designs"] == [
        {"id": d.design_id, "templateCode": "STE", "headVersion": 2, "headVersionHash": d.v2}
    ]


async def test_get_project_with_full_design_rows(engine_api: httpx.AsyncClient) -> None:
    h = who("u-g", "org-g")
    d = await make_design(engine_api, h)
    response = await engine_api.get("/projects/" + d.project_id, headers=h)
    assert response.status_code == 200
    project = response.json()
    assert list(project) == ["id", "orgId", "name", "brief", "createdAt", "designs"]
    (design,) = project["designs"]
    assert list(design) == [
        "id",
        "projectId",
        "orgId",
        "templateCode",
        "headVersion",
        "headVersionHash",
        "createdAt",
        "updatedAt",
    ]
    assert (design["id"], design["headVersion"], design["headVersionHash"]) == (d.design_id, 2, d.v2)
    # Saving version 2 moved updatedAt on (Prisma's @updatedAt).
    assert design["updatedAt"] >= design["createdAt"]
    other = await engine_api.get("/projects/" + d.project_id, headers=who("u-g2", "org-g2"))
    assert other.json() == shape_a(404, "project not found")
    assert (await engine_api.get("/projects/nope", headers=h)).json() == shape_a(404, "project not found")


# --- 20: POST /projects/:id/designs ---


async def test_create_design_returns_version_1(engine_api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-c", "org-c")
    project = (await engine_api.post("/projects", headers=h, json={"name": "Box"})).json()
    response = await engine_api.post("/projects/" + project["id"] + "/designs", headers=h, json=STE)
    assert response.status_code == 201
    body = response.json()
    assert list(body) == ["id", "document", "issues"]
    doc = body["document"]
    assert list(doc) == [
        "id",
        "projectId",
        "templateCode",
        "params",
        "panels",
        "materials",
        "version",
        "versionHash",
    ]
    assert (doc["id"], doc["projectId"], doc["version"], doc["templateCode"]) == (
        body["id"],
        project["id"],
        1,
        "STE",
    )
    assert doc["materials"] == {"substrate": "SBS", "gsm": 350}
    assert doc["panels"] == []
    assert (
        await engine_api.get("/designs/" + body["id"] + "/versions/" + doc["versionHash"], headers=h)
    ).json() == doc
    assert await audit_rows(tables_url, "design.") == [
        ("org-c", "u-c", "design.create", "Design", body["id"], {"versionHash": doc["versionHash"]})
    ]


async def test_create_design_refusals_in_order(engine_api: httpx.AsyncClient) -> None:
    h = who("u-c2", "org-c2")
    viewer = who("u-c2v", "org-c2", "Viewer")
    project = (await engine_api.post("/projects", headers=h, json={"name": "Box"})).json()
    url = "/projects/" + project["id"] + "/designs"
    bad = await engine_api.post(url, headers=viewer, json={**STE, "gsm": 0})
    assert [i["path"] for i in bad.json()["issues"]] == ["gsm"]
    assert (await engine_api.post(url, headers=viewer, json=STE)).json() == shape_a(
        403, "Viewers have read-only access"
    )
    assert (await engine_api.post("/projects/nope/designs", headers=h, json=STE)).json() == shape_a(
        404, "project not found"
    )
    other_org = await engine_api.post(url, headers=who("u-c3", "org-c3"), json=STE)
    assert other_org.json() == shape_a(404, "project not found")
    # The substrate is checked before the template.
    both = await engine_api.post(url, headers=h, json={**STE, "substrate": "GOLD", "templateCode": "NOPE"})
    assert both.json() == shape_a(422, "unknown substrate: GOLD")
    nope = await engine_api.post(url, headers=h, json={**STE, "templateCode": "NOPE"})
    assert nope.json() == shape_a(422, "Unknown dieline template: NOPE")
    invalid = await engine_api.post(
        url, headers=h, json={**STE, "params": {**STE["params"], "glueTabWidth": 10}}
    )
    assert invalid.status_code == 422
    assert invalid.json() == {
        "message": "dieline failed validation",
        "issues": [{"rule": "MIN_GLUE_TAB", "severity": "error", "message": "Glue tab below 15 mm minimum"}],
    }
    assert (await engine_api.get("/projects/" + project["id"], headers=h)).json()["designs"] == []


async def test_create_design_returns_warnings_too(engine_api: httpx.AsyncClient) -> None:
    h = who("u-c4", "org-c4")
    project = (await engine_api.post("/projects", headers=h, json={"name": "Box"})).json()
    tall = {**STE, "params": {"L": 40, "W": 40, "H": 150}}  # H > 3 L: the ASPECT warning
    response = await engine_api.post("/projects/" + project["id"] + "/designs", headers=h, json=tall)
    assert response.status_code == 201
    assert [i["rule"] for i in response.json()["issues"]] == ["ASPECT"]


# --- 21-23: reading designs and versions ---


async def test_get_design_versions_and_version(engine_api: httpx.AsyncClient) -> None:
    h = who("u-v", "org-v")
    d = await make_design(engine_api, h)
    viewer = who("u-vv", "org-v", "Viewer")
    head = (await engine_api.get("/designs/" + d.design_id, headers=viewer)).json()
    assert list(head) == ["id", "projectId", "document"]
    assert (head["id"], head["projectId"]) == (d.design_id, d.project_id)
    versions = (await engine_api.get("/designs/" + d.design_id + "/versions", headers=viewer)).json()
    assert [list(v) for v in versions] == [
        ["version", "versionHash", "parentVersionHash", "createdById", "createdAt"]
    ] * 2
    assert [(v["versionHash"], v["parentVersionHash"], v["createdById"]) for v in versions] == [
        (d.v1, None, "u-v"),
        (d.v2, d.v1, "u-v"),
    ]
    v2 = (await engine_api.get("/designs/" + d.design_id + "/versions/" + d.v2, headers=viewer)).json()
    assert v2 == head["document"]
    # The stored panels are the request's panels in zod's order: `digits` kept, defaults filled in.
    assert v2["panels"] == PANELS
    for url in ("", "/versions", "/versions/" + d.v1):
        other = await engine_api.get("/designs/" + d.design_id + url, headers=who("u-x", "org-x"))
        assert other.json() == shape_a(404, "design not found")
    missing = await engine_api.get("/designs/" + d.design_id + "/versions/nope", headers=h)
    assert missing.json() == shape_a(404, "design version not found")


# --- 24: POST /designs/:id/versions ---


async def test_save_version_replaces_panels_params_and_materials(
    engine_api: httpx.AsyncClient, tables_url: str
) -> None:
    h = who("u-s", "org-s")
    d = await make_design(engine_api, h)
    body = {
        "parentVersionHash": d.v2,
        "panels": [{"panelId": "back"}],
        "params": {"L": 95, "W": 40, "H": 150},
        "materials": {"substrate": "KRAFT", "gsm": 300},
    }
    response = await engine_api.post("/designs/" + d.design_id + "/versions", headers=h, json=body)
    assert response.status_code == 201, response.json()
    assert list(response.json()) == ["id", "document"]
    doc = response.json()["document"]
    assert (doc["version"], doc["parentVersionHash"]) == (3, d.v2)
    assert doc["panels"] == [{"panelId": "back", "graphics": [], "texts": [], "finishes": []}]
    assert doc["params"] == {"L": 95, "W": 40, "H": 150}
    assert doc["materials"] == {"substrate": "KRAFT", "gsm": 300}
    stored = (
        await engine_api.get("/designs/" + d.design_id + "/versions/" + doc["versionHash"], headers=h)
    ).json()
    assert stored == doc
    rows = await audit_rows(tables_url, "design.version")
    assert rows[-1] == (
        "org-s",
        "u-s",
        "design.version",
        "Design",
        d.design_id,
        {"versionHash": doc["versionHash"], "parent": d.v2},
    )


async def test_save_version_refusals_in_order(engine_api: httpx.AsyncClient) -> None:
    h = who("u-s2", "org-s2")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/versions"
    viewer = who("u-s2v", "org-s2", "Viewer")
    bad_role = await engine_api.post(
        url,
        headers=viewer,
        json={
            "parentVersionHash": d.v2,
            "panels": [{"panelId": "back", "texts": [{**T("t", "boss", "x", 1)}]}],
        },
    )
    assert [i["path"] for i in bad_role.json()["issues"]] == ["panels.0.texts.0.role"]
    assert (
        await engine_api.post(url, headers=viewer, json={"parentVersionHash": d.v2, "panels": []})
    ).status_code == 403
    other = await engine_api.post(
        url, headers=who("u-x", "org-x"), json={"parentVersionHash": d.v2, "panels": []}
    )
    assert other.json() == shape_a(404, "design not found")
    stale = await engine_api.post(url, headers=h, json={"parentVersionHash": d.v1, "panels": []})
    assert stale.json() == shape_a(409, "parentVersionHash is not the current head " + d.v2)
    unknown_panels = await engine_api.post(
        url,
        headers=h,
        json={
            "parentVersionHash": d.v2,
            "panels": [{"panelId": "lid"}, {"panelId": "back"}, {"panelId": "x"}],
        },
    )
    assert unknown_panels.json() == shape_a(422, "unknown panelId: lid, x")
    gold = await engine_api.post(
        url,
        headers=h,
        json={"parentVersionHash": d.v2, "panels": [], "materials": {"substrate": "GOLD", "gsm": 1}},
    )
    assert gold.json() == shape_a(422, "unknown substrate: GOLD")
    invalid = await engine_api.post(
        url,
        headers=h,
        json={
            "parentVersionHash": d.v2,
            "panels": [],
            "params": {"L": 90, "W": 40, "H": 150, "glueTabWidth": 10},
        },
    )
    assert invalid.json() == shape_a(422, "dieline invalid: Glue tab below 15 mm minimum")
    missing = await engine_api.post(
        url, headers=h, json={"parentVersionHash": d.v2, "panels": [], "params": {}}
    )
    assert missing.status_code == 422  # the engine's own message
    versions = (await engine_api.get(url, headers=h)).json()
    assert [v["version"] for v in versions] == [1, 2]


async def test_save_version_with_empty_params_replaces_them(engine_api: httpx.AsyncClient) -> None:
    # `if (b.params)`: {} is truthy in JavaScript, so it replaces the params (and the engine then refuses).
    h = who("u-s3", "org-s3")
    d = await make_design(engine_api, h)
    response = await engine_api.post(
        "/designs/" + d.design_id + "/versions",
        headers=h,
        json={"parentVersionHash": d.v2, "panels": [], "params": {}},
    )
    assert response.status_code == 422
    assert response.json()["message"] != "unknown panelId: "


async def test_concurrent_saves_one_wins_the_other_gets_409(engine_api: httpx.AsyncClient) -> None:
    h = who("u-s4", "org-s4")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/versions"
    responses = await asyncio.gather(
        *(engine_api.post(url, headers=h, json={"parentVersionHash": d.v2, "panels": []}) for _ in range(4))
    )
    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409]
    (winner,) = [r.json()["document"]["versionHash"] for r in responses if r.status_code == 201]
    # A loser either read the head before the winner saved (the guarded UPDATE
    # refuses it) or after (the parentVersionHash check refuses it).
    messages = {r.json()["message"] for r in responses if r.status_code == 409}
    assert messages <= {
        "design head moved; reload and retry",
        "parentVersionHash is not the current head " + winner,
    }
    assert [v["version"] for v in (await engine_api.get(url, headers=h)).json()] == [1, 2, 3]


async def test_append_version_refuses_when_the_head_moved(
    engine_api: httpx.AsyncClient, tables_url: str
) -> None:
    h = who("u-s5", "org-s5")
    d = await make_design(engine_api, h)
    doc = (await engine_api.get("/designs/" + d.design_id, headers=h)).json()["document"]
    ctx = RequestCtx(user_id="u-s5", org_id="org-s5", role="Owner", is_admin=False)
    engine = create_engine(tables_url)
    try:
        async with create_sessionmaker(engine)() as session:
            with pytest.raises(HttpError) as caught:
                async with session.begin():
                    await append_version(
                        session, ctx, d.design_id, d.v1, {**doc, "version": 3, "versionHash": "h3"}
                    )
            assert caught.value.body == shape_a(409, "design head moved; reload and retry")
            # Another org's design does not move either.
            other = RequestCtx(user_id="u", org_id="org-x", role="Owner", is_admin=False)
            with pytest.raises(HttpError):
                async with session.begin():
                    await append_version(
                        session, other, d.design_id, d.v2, {**doc, "version": 3, "versionHash": "h3"}
                    )
    finally:
        await engine.dispose()


# --- 25: diff ---


async def test_diff_between_two_versions(engine_api: httpx.AsyncClient) -> None:
    h = who("u-df", "org-df")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/diff"
    response = await engine_api.get(url, headers=h, params={"from": d.v1, "to": d.v2})
    assert response.status_code == 200
    diff = response.json()
    assert list(diff) == ["materialChanged", "paramsChanged", "textChanges"]
    assert (diff["materialChanged"], diff["paramsChanged"]) == (False, [])
    assert [(c["textId"], c["field"]) for c in diff["textChanges"]] == [
        ("t" + str(n), "added") for n in range(1, 9)
    ]
    same = await engine_api.get(url, headers=h, params={"from": d.v2, "to": d.v2})
    assert same.json() == {"materialChanged": False, "paramsChanged": [], "textChanges": []}


async def test_diff_without_from_or_to_is_404(engine_api: httpx.AsyncClient) -> None:
    # TS oddity kept: a missing query parameter is looked up as "", so 404 rather than 400.
    h = who("u-df2", "org-df2")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/diff"
    for params in ({}, {"from": d.v1}, {"to": d.v1}, {"from": d.v1, "to": "nope"}):
        response = await engine_api.get(url, headers=h, params=params)
        assert response.json() == shape_a(404, "design version not found"), params
    other = await engine_api.get(url, headers=who("u-x", "org-x"), params={"from": d.v1, "to": d.v2})
    assert other.json() == shape_a(404, "design not found")


async def test_diff_with_a_repeated_query_parameter_uses_the_last_value(
    engine_api: httpx.AsyncClient,
) -> None:
    # Not copied from TS (PORTING_NOTES.md, prompt 7): Express turns ?from=a&from=b
    # into a list, Prisma refuses it and the TS API answers 500. Here the last value counts.
    h = who("u-df3", "org-df3")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/diff?from=nope&from=" + d.v2 + "&to=" + d.v2
    response = await engine_api.get(url, headers=h)
    assert response.json() == {"materialChanged": False, "paramsChanged": [], "textChanges": []}


# --- 26: reorder ---


async def test_reorder_details(engine_api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-ro", "org-ro")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/reorder"
    response = await engine_api.post(
        url, headers=h, json={"pinnedVersionHash": d.v2, "qty": 100, "note": "again"}
    )
    assert list(response.json()) == ["id", "document", "qty"]
    doc = response.json()["document"]
    assert (response.json()["id"], response.json()["qty"], doc["version"]) == (d.design_id, 100, 3)
    # The parent is the pinned version, not the old head (here they are the same).
    assert doc["parentVersionHash"] == d.v2
    assert doc["panels"] == PANELS
    again = (await engine_api.post(url, headers=h, json={"pinnedVersionHash": d.v1, "qty": 5})).json()[
        "document"
    ]
    assert (again["version"], again["parentVersionHash"]) == (4, d.v1)
    head = (await engine_api.get("/designs/" + d.design_id, headers=h)).json()["document"]
    assert head == again
    rows = await audit_rows(tables_url, "design.reorder")
    assert [r[5] for r in rows] == [
        {"pinned": d.v2, "versionHash": doc["versionHash"], "qty": 100},
        {"pinned": d.v1, "versionHash": again["versionHash"], "qty": 5},
    ]


async def test_reorder_refusals_in_order(engine_api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-ro2", "org-ro2")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/reorder"
    viewer = who("u-ro2v", "org-ro2", "Viewer")
    for bad in (
        {"pinnedVersionHash": d.v1, "qty": 0},
        {"pinnedVersionHash": d.v1, "qty": 1.5},
        {"pinnedVersionHash": "", "qty": 1},
    ):
        assert (await engine_api.post(url, headers=viewer, json=bad)).status_code == 400
    assert (
        await engine_api.post(url, headers=viewer, json={"pinnedVersionHash": d.v1, "qty": 1})
    ).status_code == 403
    other = await engine_api.post(
        url, headers=who("u-x", "org-x"), json={"pinnedVersionHash": d.v1, "qty": 1}
    )
    assert other.json() == shape_a(404, "design not found")
    nope = await engine_api.post(url, headers=h, json={"pinnedVersionHash": "nope", "qty": 1})
    assert nope.json() == shape_a(404, "design version not found")
    # A damaged snapshot whose stored hash disagrees with its row: 409 transition.
    await run_script(
        tables_url,
        f"""UPDATE "DesignVersion" SET doc = jsonb_set(doc, '{{versionHash}}', '"tampered"')
            WHERE "versionHash" = '{d.v1}'""",
    )
    tampered = await engine_api.post(url, headers=h, json={"pinnedVersionHash": d.v1, "qty": 1})
    assert tampered.json() == shape_a(
        409, "version hash mismatch: pinned " + d.v1 + " but snapshot is tampered"
    )


# --- 27-29: comments ---


async def test_comments_viewers_may_comment_and_rows_are_raw(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cm", "org-cm")
    d = await make_design(engine_api, h)
    viewer = who("u-cmv", "org-cm", "Viewer")
    url = "/designs/" + d.design_id + "/comments"
    pin = {"kind": "panel2d", "panelId": "back", "x": 5, "y": 5}
    first = await engine_api.post(
        url, headers=viewer, json={"designVersionHash": d.v1, "body": "hi @a @b @a", "anchor": pin}
    )
    assert first.status_code == 201, first.json()
    row = first.json()
    assert list(row) == [
        "id",
        "designId",
        "orgId",
        "designVersionHash",
        "authorId",
        "body",
        "mentions",
        "anchor",
        "status",
        "createdAt",
    ]
    assert (row["designId"], row["orgId"], row["authorId"], row["mentions"], row["status"]) == (
        d.design_id, "org-cm", "u-cmv", ["a", "b"], "open",
    )  # fmt: skip
    # The anchor as jsonb stored it: keys shortest first.
    assert list(row["anchor"]) == ["x", "y", "kind", "panelId"]
    point = {"kind": "point3d", "point3d": [1, 2, 3]}
    second = await engine_api.post(
        url, headers=h, json={"designVersionHash": d.v2, "body": "3d", "anchor": point}
    )
    assert second.status_code == 201, second.json()
    assert second.json()["anchor"] == point
    listed = (await engine_api.get(url, headers=viewer)).json()
    assert [c["id"] for c in listed] == [row["id"], second.json()["id"]]
    assert listed[0] == row
    assert (await engine_api.get(url, headers=who("u-x", "org-x"))).json() == shape_a(404, "design not found")


async def test_comment_refusals_in_order(engine_api: httpx.AsyncClient) -> None:
    h = who("u-cm2", "org-cm2")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/comments"
    pin = {"kind": "panel2d", "panelId": "back", "x": 5, "y": 5}
    for bad, path in (
        ({"designVersionHash": d.v2, "body": "x", "anchor": {"kind": "pin"}}, "anchor.kind"),
        (
            {"designVersionHash": d.v2, "body": "x", "anchor": {"kind": "point3d", "point3d": [1, 2, 3, 4]}},
            "anchor.point3d",
        ),
        ({"designVersionHash": d.v2, "body": "x", "anchor": {**pin, "panelId": None}}, "anchor.panelId"),
        ({"designVersionHash": "", "body": "x", "anchor": pin}, "designVersionHash"),
    ):
        response = await engine_api.post(url, headers=h, json=bad)
        assert [i["path"] for i in response.json()["issues"]] == [path], bad
    other = await engine_api.post(
        url, headers=who("u-x", "org-x"), json={"designVersionHash": d.v2, "body": "x", "anchor": pin}
    )
    assert other.json() == shape_a(404, "design not found")
    unknown = await engine_api.post(
        url, headers=h, json={"designVersionHash": "nope", "body": "x", "anchor": pin}
    )
    assert unknown.json() == shape_a(404, "design version not found")
    refusals = [
        ({"body": " \n ", "anchor": pin}, "comment body required"),
        ({"body": "x", "anchor": {"kind": "panel2d", "x": 1, "y": 1}}, "2D pin needs panelId + position"),
        (
            {"body": "x", "anchor": {"kind": "panel2d", "panelId": "", "x": 1}},
            "2D pin needs panelId + position",
        ),
        (
            {"body": "x", "anchor": {"kind": "panel2d", "panelId": "back", "y": 1}},
            "2D pin needs panelId + position",
        ),
        ({"body": "x", "anchor": {"kind": "point3d"}}, "3D anchor needs a point"),
    ]
    for body, message in refusals:
        response = await engine_api.post(url, headers=h, json={"designVersionHash": d.v2, **body})
        assert response.json() == shape_a(422, message), body
    # Only panelId and x are checked for a 2D pin: a pin without y is accepted.
    no_y = await engine_api.post(
        url,
        headers=h,
        json={"designVersionHash": d.v2, "body": "x", "anchor": {"kind": "panel2d", "panelId": "p", "x": 0}},
    )
    assert no_y.status_code == 201
    assert no_y.json()["anchor"] == {"x": 0, "kind": "panel2d", "panelId": "p"}


async def test_resolve_a_comment(engine_api: httpx.AsyncClient) -> None:
    h = who("u-rs", "org-rs")
    d = await make_design(engine_api, h)
    pin = {"kind": "panel2d", "panelId": "back", "x": 5, "y": 5}
    created = (
        await engine_api.post(
            "/designs/" + d.design_id + "/comments",
            headers=h,
            json={"designVersionHash": d.v2, "body": "x", "anchor": pin},
        )
    ).json()
    url = "/comments/" + created["id"] + "/resolve"
    assert (await engine_api.post(url, headers=who("u-rsv", "org-rs", "Viewer"))).json() == shape_a(
        403, "Viewers have read-only access"
    )
    assert (await engine_api.post(url, headers=who("u-x", "org-x"))).json() == shape_a(
        404, "comment not found"
    )
    assert (await engine_api.post("/comments/nope/resolve", headers=h)).json() == shape_a(
        404, "comment not found"
    )
    resolved = await engine_api.post(url, headers=h)
    # 201: NestJS's default for POST, though nothing is created.
    assert resolved.status_code == 201
    assert resolved.json() == {**created, "status": "resolved"}
    assert (await engine_api.post(url, headers=h)).json() == shape_a(409, "already resolved")
    listed = (await engine_api.get("/designs/" + d.design_id + "/comments", headers=h)).json()
    assert listed[0]["status"] == "resolved"


async def test_concurrent_resolves_one_wins(engine_api: httpx.AsyncClient) -> None:
    h = who("u-rs2", "org-rs2")
    d = await make_design(engine_api, h)
    pin = {"kind": "panel2d", "panelId": "back", "x": 5, "y": 5}
    created = (
        await engine_api.post(
            "/designs/" + d.design_id + "/comments",
            headers=h,
            json={"designVersionHash": d.v2, "body": "x", "anchor": pin},
        )
    ).json()
    responses = await asyncio.gather(
        *(engine_api.post("/comments/" + created["id"] + "/resolve", headers=h) for _ in range(4))
    )
    assert sorted(r.status_code for r in responses) == [201, 409, 409, 409]
    assert {r.json()["message"] for r in responses if r.status_code == 409} == {"already resolved"}


# --- 30-31: approvals ---


async def test_approvals_rows_trail_and_audit(engine_api: httpx.AsyncClient, tables_url: str) -> None:
    h = who("u-ap", "org-ap")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/approvals"
    empty = (await engine_api.get(url, headers=h)).json()
    assert empty == {"trail": [], "headVersionHash": d.v2, "headDecision": None}
    first = await engine_api.post(
        url, headers=h, json={"designVersionHash": d.v1, "decision": "approved", "note": "ok"}
    )
    assert first.status_code == 201
    row = first.json()
    assert list(row) == [
        "seq",
        "designId",
        "orgId",
        "decision",
        "designVersionHash",
        "actorId",
        "actorRole",
        "note",
        "at",
    ]
    assert (row["designId"], row["orgId"], row["actorId"], row["actorRole"], row["note"]) == (
        d.design_id, "org-ap", "u-ap", "Owner", "ok",
    )  # fmt: skip
    # An empty note counts as none: stored as null and left out of the trail.
    second = await engine_api.post(
        url,
        headers=who("u-ap2", "org-ap", "Editor"),
        json={"designVersionHash": d.v2, "decision": "changes-requested", "note": ""},
    )
    assert second.json()["note"] is None
    trail = (await engine_api.get(url, headers=h)).json()
    assert trail["trail"] == [
        {
            "decision": "approved",
            "designVersionHash": d.v1,
            "actorId": "u-ap",
            "actorRole": "Owner",
            "atIso": row["at"],
            "note": "ok",
        },
        {
            "decision": "changes-requested",
            "designVersionHash": d.v2,
            "actorId": "u-ap2",
            "actorRole": "Editor",
            "atIso": second.json()["at"],
        },
    ]
    assert trail["headDecision"] == "changes-requested"
    rows = await audit_rows(tables_url, "design.approval")
    assert rows == [
        ("org-ap", "u-ap", "design.approval.approved", "Design", d.design_id, {"versionHash": d.v1}),
        (
            "org-ap",
            "u-ap2",
            "design.approval.changes-requested",
            "Design",
            d.design_id,
            {"versionHash": d.v2},
        ),
    ]


async def test_approval_refusals_in_order(engine_api: httpx.AsyncClient) -> None:
    h = who("u-ap3", "org-ap3")
    d = await make_design(engine_api, h)
    url = "/designs/" + d.design_id + "/approvals"
    viewer = who("u-ap3v", "org-ap3", "Viewer")
    bad = await engine_api.post(url, headers=viewer, json={"designVersionHash": d.v2, "decision": "maybe"})
    assert [i["path"] for i in bad.json()["issues"]] == ["decision"]
    other = await engine_api.post(
        url, headers=who("u-x", "org-x"), json={"designVersionHash": d.v2, "decision": "approved"}
    )
    assert other.json() == shape_a(404, "design not found")
    unknown = await engine_api.post(
        url, headers=viewer, json={"designVersionHash": "nope", "decision": "approved"}
    )
    assert unknown.json() == shape_a(404, "design version not found")
    # The only 403 in shape B (Jobs-style HttpException with a string).
    refused = await engine_api.post(
        url, headers=viewer, json={"designVersionHash": d.v2, "decision": "approved"}
    )
    assert refused.json() == {"statusCode": 403, "message": "Viewers cannot approve designs"}
    assert (await engine_api.get(url, headers=who("u-x", "org-x"))).json() == shape_a(404, "design not found")
