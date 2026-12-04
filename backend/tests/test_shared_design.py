"""Design documents and versions (packages/shared/test/design.test.ts, plus fixtures from the TS code)."""

import json

import pytest
from sqlalchemy import select

from app.db.engine import create_engine
from app.db.migrate import PRISMA_MIRRORED
from app.db.models import Design, DesignVersion, Org, Project
from app.db.session import create_sessionmaker
from app.domain.shared import (
    DesignDocument,
    bump_version,
    create_design_document,
    stamp_hash,
)
from app.domain.shared.js import js_stringify
from tests.dbtools import prisma_sql, run_script
from tests.helpers import load_fixture

CASES = load_fixture("shared_design.json")["cases"]


def apply_sets(doc: dict, sets: list) -> None:
    """The fixture's mutations: [path, value-as-JSON-text] assignments, in order."""
    for path, value_json in sets:
        target = doc
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = json.loads(value_json)


# --- ported from design.test.ts ---


def test_version_bump_chains_hashes_immutably() -> None:
    d1 = create_design_document("d1", "p1", "STE", {"L": 90, "W": 40, "H": 150}, "SBS", 350)
    assert d1["version"] == 1
    assert d1["versionHash"] == stamp_hash(d1)

    def change_gsm(doc: dict) -> None:
        doc["materials"]["gsm"] = 400

    d2 = bump_version(d1, change_gsm)
    assert d2["version"] == 2
    assert d2["parentVersionHash"] == d1["versionHash"]
    assert d2["versionHash"] != d1["versionHash"]
    assert d1["materials"]["gsm"] == 350, "original untouched"


# --- against the TS output ---


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["args"][:30])
def test_created_documents_match_typescript(case: dict) -> None:
    doc = create_design_document(*json.loads(case["args"]))
    assert js_stringify(doc) == case["created"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["args"][:30])
def test_version_chains_match_typescript(case: dict) -> None:
    doc = create_design_document(*json.loads(case["args"]))
    for step in case["chain"]:
        doc = bump_version(doc, lambda d, sets=step["sets"]: apply_sets(d, sets))
        assert js_stringify(doc) == step["document"], step["name"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["args"][:30])
def test_documents_read_back_from_the_database_match_typescript(case: dict) -> None:
    """Postgres returns keys in its own order, which changes the hash; Python must follow it."""
    for step in case["fromDatabase"]:
        loaded = json.loads(step["stored"])  # what asyncpg hands over for a jsonb column
        next_doc = bump_version(loaded, lambda d, sets=step["sets"]: apply_sets(d, sets))
        assert js_stringify(next_doc) == step["document"], step["name"]


@pytest.mark.parametrize("case", CASES, ids=lambda case: case["args"][:30])
def test_reorder_rehash_matches_typescript(case: dict) -> None:
    reorder = case["reorder"]
    restored = bump_version(json.loads(reorder["stored"]), lambda d: None)
    restored["version"] = reorder["version"]
    restored["versionHash"] = stamp_hash(restored)
    assert js_stringify(restored) == reorder["document"]


def test_key_order_changes_the_hash() -> None:
    doc = create_design_document("d1", "p1", "STE", {"L": 90}, "SBS", 350)
    reordered = dict(reversed(list(doc.items())))
    assert reordered == doc
    assert stamp_hash(reordered) != stamp_hash(doc)


def test_pydantic_model_reads_a_document() -> None:
    doc = json.loads(CASES[0]["chain"][1]["document"])
    model = DesignDocument.model_validate(doc)
    assert model.panels[0].graphics[1].digits == "8901234567890"
    assert model.params == {"L": 90, "W": 40, "H": 150}
    assert isinstance(model.materials.gsm, int)  # 350 stays 350, not 350.0
    # A dump has the same content (keys in model order, which is why hashing uses the dict).
    assert json.loads(model.model_dump_json(exclude_unset=True)) == doc


async def test_documents_stored_and_read_back_hash_like_prisma(new_schema) -> None:
    """Through the real database: the order Postgres returns is the order the TS API hashed."""
    url = await new_schema()
    for name in PRISMA_MIRRORED:
        await run_script(url, prisma_sql(name))
    engine = create_engine(url)
    sessions = create_sessionmaker(engine)
    case = CASES[1]
    try:
        created = create_design_document(*json.loads(case["args"]))
        async with sessions() as session, session.begin():
            session.add_all([Org(id="org_1", name="Acme"), Project(id="p", org_id="org_1", name="P")])
            await session.flush()
            session.add(
                Design(
                    id="d",
                    project_id="p",
                    org_id="org_1",
                    template_code="MAILER",
                    head_version=1,
                    head_version_hash="h",
                )
            )
            await session.flush()
            session.add(
                DesignVersion(
                    design_id="d",
                    version=1,
                    version_hash=created["versionHash"],
                    doc=created,
                    created_by_id="u",
                )
            )
        async with sessions() as session:
            loaded = (await session.scalars(select(DesignVersion.doc))).one()
        assert js_stringify(loaded) == js_stringify(json.loads(case["fromDatabase"][0]["stored"]))
        step = case["fromDatabase"][0]
        assert js_stringify(bump_version(loaded, lambda d: apply_sets(d, step["sets"]))) == step["document"]
    finally:
        await engine.dispose()
