"""Projects, designs and their append-only version history, plus the review trail
(comments, approvals) on a design version (apps/api/src/designs.controller.ts).

CONTRACT.md section 5.3 lists each route; the numbers below are its numbers.

Design documents are plain dicts, never Pydantic models, because the version
hash depends on the order of their keys (PORTING_NOTES.md, prompt 3, "The
version hash"). The parts of a request that go into a document are dumped
from the request models in zod's order: fields in schema order, unknown
fields dropped, records (params) in the order they were sent.

Several routes return database rows as they are ("raw row" in CONTRACT.md):
`row.to_row()` gives Prisma's field names and order with dates as "...Z"
strings. After inserting a row with a JSON column, the route reads the row
back (`session.refresh`) before returning it: Prisma returns what Postgres
stored, and Postgres's jsonb reorders object keys (shortest first), so the
answer shows them in that order. Measured with Prisma 6.19.3.
"""

from collections.abc import Callable
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from fastapi import APIRouter, Depends, Query
from pydantic import Field
from sqlalchemy import func, select, update
from sqlalchemy.ext.asyncio import AsyncSession

from app.audit import audit
from app.auth import CurrentCtx, require_editor
from app.db.locks import advisory_xact_lock
from app.db.models import ApprovalEvent, Comment, Design, DesignVersion, Org, Project
from app.db.session import get_session
from app.design_store import append_version, check_materials, load_design, load_doc
from app.domain.collab import (
    PLANS,
    diff_documents,
    latest_decision,
    post_comment,
    record_approval,
    reorder_from_snapshot,
    resolve_comment,
)
from app.domain.shared import (
    BRIEF_SCHEMA,
    DomainError,
    TextRole,
    bump_version,
    create_design_document,
    stamp_hash,
    validate_against_schema,
)
from app.domain.shared.js import js_clone, js_number_to_string
from app.engine import DielineInstance, EngineClient, get_engine_client
from app.errors import BodyHttpError, HttpError, PlainHttpError, invalid, must, transition
from app.routers.support import FiniteRecord, invalid_async, transaction
from app.schema import ApiModel, iso_ms
from app.zod import ZFinite, ZInt, ZNumber, ZStr, zstr

router = APIRouter()

Session = Annotated[AsyncSession, Depends(get_session)]
Engine = Annotated[EngineClient, Depends(get_engine_client)]

# --- request bodies (the zod schemas at the top of designs.controller.ts) ---
#
# Field order matters for the panel models: a saved version stores the panels
# exactly as these models dump them, and the version hash depends on key order.

NonEmptyStr = zstr(min_len=1)
PositiveNumber = Annotated[ZNumber, Field(gt=0)]  # z.number().positive(): Infinity passes, as in zod


class GraphicIn(ApiModel):
    id: NonEmptyStr  # type: ignore[valid-type]
    kind: Literal["svg", "barcode"]
    svg: ZStr
    source: Literal["ai", "stock", "manual", "engine"]
    digits: ZStr = None  # type: ignore[assignment]  # optional: left out of the document when not sent


class TextIn(ApiModel):
    id: NonEmptyStr  # type: ignore[valid-type]
    role: TextRole
    text: ZStr
    x: ZFinite
    y: ZFinite
    font_size_mm: PositiveNumber
    font_family: NonEmptyStr  # type: ignore[valid-type]
    anchor: Literal["start", "middle", "end"]
    color: NonEmptyStr  # type: ignore[valid-type]


class FinishIn(ApiModel):
    id: NonEmptyStr  # type: ignore[valid-type]
    kind: Literal["foil", "emboss", "spot-uv"]
    path: ZStr


class PanelIn(ApiModel):
    panel_id: NonEmptyStr  # type: ignore[valid-type]
    graphics: list[GraphicIn] = Field(default_factory=list)
    texts: list[TextIn] = Field(default_factory=list)
    finishes: list[FinishIn] = Field(default_factory=list)

    def document_part(self) -> dict[str, Any]:
        """The panel as zod returns it: schema order, `digits` only when it was sent.

        exclude_none is safe here: no field may be null (zod refuses null for
        all of them), so the only None is an unsent `digits`.
        """
        return self.model_dump(by_alias=True, exclude_none=True)


class NewProjectIn(ApiModel):
    name: zstr(min_len=1, max_len=120)  # type: ignore[valid-type]
    # z.unknown().optional(): any JSON value, null included. Whether it was
    # sent at all is read from model_fields_set, as TS checks `!== undefined`.
    brief: Any = None


class NewDesignIn(ApiModel):
    template_code: NonEmptyStr  # type: ignore[valid-type]
    params: FiniteRecord
    substrate: NonEmptyStr  # type: ignore[valid-type]
    gsm: PositiveNumber


class MaterialsIn(ApiModel):
    substrate: NonEmptyStr  # type: ignore[valid-type]
    gsm: PositiveNumber


class NewVersionIn(ApiModel):
    parent_version_hash: NonEmptyStr  # type: ignore[valid-type]
    panels: list[PanelIn]
    params: FiniteRecord = None  # type: ignore[assignment]
    materials: MaterialsIn = None  # type: ignore[assignment]


class ReorderIn(ApiModel):
    pinned_version_hash: NonEmptyStr  # type: ignore[valid-type]
    qty: Annotated[ZInt, Field(gt=0)]
    note: ZStr = None  # type: ignore[assignment]  # accepted and never used, as in TS


class AnchorIn(ApiModel):
    kind: Literal["panel2d", "point3d"]
    panel_id: ZStr = None  # type: ignore[assignment]
    x: ZNumber = None  # type: ignore[assignment]
    y: ZNumber = None  # type: ignore[assignment]
    # z.tuple([z.number(), z.number(), z.number()]): exactly three numbers. The
    # alias is spelled out because the camelCase generator would make it
    # "point3D" (it capitalises a letter after a digit).
    point3d: Annotated[list[ZNumber], Field(min_length=3, max_length=3, alias="point3d")] = None  # type: ignore[assignment]


class CommentIn(ApiModel):
    design_version_hash: NonEmptyStr  # type: ignore[valid-type]
    body: ZStr
    anchor: AnchorIn


class ApprovalIn(ApiModel):
    design_version_hash: NonEmptyStr  # type: ignore[valid-type]
    decision: Literal["approved", "changes-requested"]
    note: ZStr = None  # type: ignore[assignment]


def _now_iso() -> str:
    """`new Date().toISOString()`."""
    return iso_ms(datetime.now(UTC))


# --- 17-19: projects ---


@router.post("/projects", status_code=201)
async def create_project(ctx: CurrentCtx, body: NewProjectIn, session: Session) -> Any:
    """17. Editor+. A new project, limited by the plan's project count (FREE: 3)."""
    require_editor(ctx)
    brief_sent = "brief" in body.model_fields_set
    if brief_sent:
        # Any value that was sent is checked, null included: null is not an
        # object, so `"brief": null` gets this 422 too.
        issues = validate_against_schema(body.brief, BRIEF_SCHEMA)
        if issues:
            raise BodyHttpError(422, {"message": "brief failed schema validation", "issues": issues})
    async with transaction(session):
        org = must(await session.get(Org, ctx.org_id), "org")
        plan = must(PLANS.get(org.plan_code), "plan")
        # Two concurrent creations must not both see "2 projects" and both
        # insert a third and fourth: the per-org lock makes them count one at a time.
        await advisory_xact_lock(session, "projects:" + ctx.org_id)
        count_query = select(func.count()).select_from(Project).where(Project.org_id == ctx.org_id)
        count = (await session.execute(count_query)).scalar_one()
        if count >= plan["maxProjects"]:
            limit = js_number_to_string(plan["maxProjects"])
            raise PlainHttpError(402, plan["name"] + " plan allows " + limit + " projects")
        project = Project(org_id=ctx.org_id, name=body.name)
        if brief_sent:
            project.brief = js_clone(body.brief)  # `json(b.brief)`; only a valid brief (an object) gets here
        session.add(project)
        await session.flush()
        await audit(session, ctx, "project.create", "Project", project.id)  # no data
        await session.refresh(project)  # brief as Postgres stored it (see the module docstring)
    return project.to_row()


@router.get("/projects")
async def list_projects(ctx: CurrentCtx, session: Session) -> Any:
    """18. The org's projects, newest first, each with a short list of its designs."""
    query = select(Project).where(Project.org_id == ctx.org_id).order_by(Project.created_at.desc())
    projects = (await session.execute(query)).scalars().all()
    designs = await _designs_by_project(
        session,
        [p.id for p in projects],
        lambda d: {
            "id": d.id,
            "templateCode": d.template_code,
            "headVersion": d.head_version,
            "headVersionHash": d.head_version_hash,
        },
    )
    return [{**p.to_row(), "designs": designs.get(p.id, [])} for p in projects]


@router.get("/projects/{project_id}")
async def get_project(ctx: CurrentCtx, project_id: str, session: Session) -> Any:
    """19. One of the org's projects with its designs as full rows. Other org's or missing → 404."""
    query = select(Project).where(Project.id == project_id, Project.org_id == ctx.org_id).limit(1)
    project = must((await session.execute(query)).scalar_one_or_none(), "project")
    designs = await _designs_by_project(session, [project.id], lambda d: d.to_row())
    return {**project.to_row(), "designs": designs.get(project.id, [])}


async def _designs_by_project(
    session: AsyncSession, project_ids: list[str], shape: Callable[[Design], Any]
) -> dict[str, list[Any]]:
    """Prisma's `include: { designs: ... }`: one query for all the projects' designs.

    Like Prisma's query, it has no ORDER BY, so designs come in the order
    Postgres returns them (in practice, the order they were created).
    """
    if not project_ids:
        return {}
    rows = (await session.execute(select(Design).where(Design.project_id.in_(project_ids)))).scalars().all()
    grouped: dict[str, list[Any]] = {}
    for design in rows:
        grouped.setdefault(design.project_id, []).append(shape(design))
    return grouped


# --- 20-25: designs and versions ---


@router.post("/projects/{project_id}/designs", status_code=201)
async def create_design(
    ctx: CurrentCtx, project_id: str, body: NewDesignIn, session: Session, engine: Engine
) -> Any:
    """20. Editor+. A new design with its version 1 (no artwork yet): {id, document, issues}."""
    require_editor(ctx)
    query = select(Project).where(Project.id == project_id, Project.org_id == ctx.org_id).limit(1)
    must((await session.execute(query)).scalar_one_or_none(), "project")

    async def build_dieline() -> DielineInstance:
        # The substrate is checked first, so "unknown substrate" wins over a template error.
        check_materials(body.substrate)
        return await engine.instantiate(body.template_code, body.params)

    inst = await invalid_async(build_dieline())
    errors = [issue for issue in inst.issues if issue["severity"] == "error"]
    if errors:
        raise BodyHttpError(422, {"message": "dieline failed validation", "issues": errors})
    async with transaction(session):
        # Created with an empty head; append_version then moves the head to version 1.
        design = Design(
            project_id=project_id,
            org_id=ctx.org_id,
            template_code=body.template_code,
            head_version=0,
            head_version_hash="",
        )
        session.add(design)
        await session.flush()  # gives the design its id
        doc = create_design_document(
            design.id, project_id, body.template_code, body.params, body.substrate, body.gsm
        )
        await append_version(session, ctx, design.id, "", doc)
        await audit(session, ctx, "design.create", "Design", design.id, {"versionHash": doc["versionHash"]})
    # All issues, warnings included.
    return {"id": design.id, "document": doc, "issues": inst.issues}


@router.get("/designs/{design_id}")
async def get_design(ctx: CurrentCtx, design_id: str, session: Session) -> Any:
    """21. The design's head version: {id, projectId, document}."""
    design = await load_design(session, ctx, design_id)
    return {
        "id": design.id,
        "projectId": design.project_id,
        "document": await load_doc(session, design.id, design.head_version_hash),
    }


@router.get("/designs/{design_id}/versions")
async def list_versions(ctx: CurrentCtx, design_id: str, session: Session) -> Any:
    """22. Every version of the design, oldest first, without the documents."""
    await load_design(session, ctx, design_id)
    query = (
        select(
            DesignVersion.version,
            DesignVersion.version_hash,
            DesignVersion.parent_version_hash,
            DesignVersion.created_by_id,
            DesignVersion.created_at,
        )
        .where(DesignVersion.design_id == design_id)
        .order_by(DesignVersion.version.asc())
    )
    return [
        {
            "version": row.version,
            "versionHash": row.version_hash,
            "parentVersionHash": row.parent_version_hash,
            "createdById": row.created_by_id,
            "createdAt": iso_ms(row.created_at),
        }
        for row in (await session.execute(query)).all()
    ]


@router.get("/designs/{design_id}/versions/{version_hash}")
async def get_version(ctx: CurrentCtx, design_id: str, version_hash: str, session: Session) -> Any:
    """23. One version's document itself (not wrapped)."""
    await load_design(session, ctx, design_id)
    return await load_doc(session, design_id, version_hash)


@router.post("/designs/{design_id}/versions", status_code=201)
async def save_version(
    ctx: CurrentCtx, design_id: str, body: NewVersionIn, session: Session, engine: Engine
) -> Any:
    """24. Editor+. Save new artwork (and optionally new params or materials) as the next version.

    Versions are never changed, only added. `parentVersionHash` must be the
    current head, so someone saving on top of an old version gets 409 instead
    of silently overwriting another person's work.
    """
    require_editor(ctx)
    design = await load_design(session, ctx, design_id)
    if design.head_version_hash != body.parent_version_hash:
        raise HttpError(409, "parentVersionHash is not the current head " + design.head_version_hash)
    head = await load_doc(session, design_id, design.head_version_hash)

    def change(doc: dict[str, Any]) -> None:
        # `x.panels = b.panels; if (b.params) ...; if (b.materials) ...`. Assigning
        # to an existing key keeps its position in the dict, as in JavaScript.
        doc["panels"] = [panel.document_part() for panel in body.panels]
        if body.params is not None:  # `if (b.params)`: any object is truthy, even {}
            doc["params"] = body.params
        if body.materials is not None:
            doc["materials"] = body.materials.model_dump(by_alias=True)

    async def build_next() -> dict[str, Any]:
        # Everything here is inside TS's invalid(): any failure is a 422 with its message.
        doc = bump_version(head, change)
        check_materials(doc["materials"]["substrate"])
        inst = await engine.instantiate(doc["templateCode"], doc["params"])
        errors = [issue for issue in inst.issues if issue["severity"] == "error"]
        if errors:
            raise DomainError("dieline invalid: " + "; ".join(issue["message"] for issue in errors))
        known = {panel["id"] for panel in inst.graph["panels"]}
        unknown = [panel["panelId"] for panel in doc["panels"] if panel["panelId"] not in known]
        if unknown:
            raise DomainError("unknown panelId: " + ", ".join(unknown))
        return doc

    next_doc = await invalid_async(build_next())
    async with transaction(session):
        await append_version(session, ctx, design_id, design.head_version_hash, next_doc)
        await audit(
            session,
            ctx,
            "design.version",
            "Design",
            design_id,
            {"versionHash": next_doc["versionHash"], "parent": next_doc["parentVersionHash"]},
        )
    return {"id": design_id, "document": next_doc}


@router.get("/designs/{design_id}/diff")
async def diff(
    ctx: CurrentCtx,
    design_id: str,
    session: Session,
    # `from` is a Python keyword, so the parameter has another name and reads the query's "from".
    from_hash: Annotated[str | None, Query(alias="from")] = None,
    to_hash: Annotated[str | None, Query(alias="to")] = None,
) -> Any:
    """25. What changed from version `from` to version `to` (both version hashes, in the query string).

    A missing `from` or `to` is looked up as "" and so answers 404 "design
    version not found", not 400 (PORTING_NOTES.md, prompt 0, note 12).
    """
    await load_design(session, ctx, design_id)
    older = await load_doc(session, design_id, from_hash if from_hash is not None else "")
    newer = await load_doc(session, design_id, to_hash if to_hash is not None else "")
    return diff_documents(older, newer)


@router.post("/designs/{design_id}/reorder", status_code=201)
async def reorder(ctx: CurrentCtx, design_id: str, body: ReorderIn, session: Session) -> Any:
    """26. Editor+. Reorder from a pinned version: its content becomes a NEW head version.

    History is untouched. The restored document gets the next version number
    on this design (head + 1) and a new hash; its parentVersionHash is the
    pinned version's hash, not the old head's.
    """
    require_editor(ctx)
    design = await load_design(session, ctx, design_id)
    snapshot = await load_doc(session, design_id, body.pinned_version_hash)
    restored = transition(
        lambda: reorder_from_snapshot(snapshot, {"pinnedVersionHash": body.pinned_version_hash})
    )
    restored["version"] = design.head_version + 1  # keep version numbers increasing on the design
    restored["versionHash"] = stamp_hash(restored)
    async with transaction(session):
        await append_version(session, ctx, design_id, design.head_version_hash, restored)
        await audit(
            session,
            ctx,
            "design.reorder",
            "Design",
            design_id,
            {"pinned": body.pinned_version_hash, "versionHash": restored["versionHash"], "qty": body.qty},
        )
    return {"id": design_id, "document": restored, "qty": body.qty}


# --- 27-31: comments and approvals ---


@router.post("/designs/{design_id}/comments", status_code=201)
async def add_comment(ctx: CurrentCtx, design_id: str, body: CommentIn, session: Session) -> Any:
    """27. Any member, Viewers included (reviewers comment). Returns the new comment row."""
    await load_design(session, ctx, design_id)
    await load_doc(session, design_id, body.design_version_hash)
    # Only the anchor fields that were sent: post_comment checks `"x" in anchor`
    # (TS: `anchor.x === undefined`), so a missing x must stay missing.
    anchor = body.anchor.model_dump(by_alias=True, exclude_unset=True)
    comment = invalid(
        lambda: post_comment(
            {
                "id": "new",
                "designVersionHash": body.design_version_hash,
                "authorId": ctx.user_id,
                "body": body.body,
                "anchor": anchor,  # type: ignore[typeddict-item]
                "createdAtIso": _now_iso(),
            }
        )
    )
    row = Comment(
        design_id=design_id,
        org_id=ctx.org_id,
        design_version_hash=comment["designVersionHash"],
        author_id=comment["authorId"],
        body=comment["body"],
        mentions=comment["mentions"],
        anchor=js_clone(comment["anchor"]),  # `json(c.anchor)`: Infinity is stored as null
        status=comment["status"],
    )
    async with transaction(session):  # a single insert (TS writes it without $transaction)
        session.add(row)
        await session.flush()
        await session.refresh(row)  # the anchor as Postgres stored it (see the module docstring)
    return row.to_row()


@router.get("/designs/{design_id}/comments")
async def list_comments(ctx: CurrentCtx, design_id: str, session: Session) -> Any:
    """28. All of the design's comments (every version, open and resolved), oldest first."""
    await load_design(session, ctx, design_id)
    query = select(Comment).where(Comment.design_id == design_id).order_by(Comment.created_at.asc())
    return [row.to_row() for row in (await session.execute(query)).scalars().all()]


@router.post("/comments/{comment_id}/resolve", status_code=201)
async def resolve(ctx: CurrentCtx, comment_id: str, session: Session) -> Any:
    """29. Editor+. Mark a comment resolved. Answers 201 (the NestJS default for POST): nothing is created."""
    require_editor(ctx)
    query = select(Comment).where(Comment.id == comment_id, Comment.org_id == ctx.org_id).limit(1)
    row = must((await session.execute(query)).scalar_one_or_none(), "comment")
    found = row.to_row()  # the row as read, before the update
    resolved = transition(
        lambda: resolve_comment({**found, "createdAtIso": found["createdAt"]}, ctx.user_id)  # type: ignore[typeddict-item]
    )
    # Only an open comment changes: if someone resolved it meanwhile, this updates nothing → 409.
    done = await session.execute(
        update(Comment)
        .where(Comment.id == comment_id, Comment.status == "open")
        .values(status=resolved["status"])
        .execution_options(synchronize_session=False)
    )
    if done.rowcount != 1:  # type: ignore[attr-defined]
        raise HttpError(409, "already resolved")
    await session.commit()
    # `{ ...row, status: next.status }`: the row as read, with the new status (not read again).
    return {**found, "status": resolved["status"]}


@router.post("/designs/{design_id}/approvals", status_code=201)
async def approve(ctx: CurrentCtx, design_id: str, body: ApprovalIn, session: Session) -> Any:
    """30. Record an approval or a change request on a version. Viewers are refused with 403 in
    shape B (every other 403 is shape A). Returns the new ApprovalEvent row."""
    await load_design(session, ctx, design_id)
    await load_doc(session, design_id, body.design_version_hash)
    event: dict[str, Any] = {
        "decision": body.decision,
        "designVersionHash": body.design_version_hash,
        "actorId": ctx.user_id,
        "actorRole": ctx.role,
        "atIso": _now_iso(),
    }
    if body.note:  # `...(b.note ? { note } : {})`: an empty note counts as none
        event["note"] = body.note
    try:
        record_approval([], event)  # type: ignore[arg-type]  # only for its role check
    except Exception as exc:
        raise PlainHttpError(403, str(exc)) from exc
    async with transaction(session):
        row = ApprovalEvent(
            design_id=design_id,
            org_id=ctx.org_id,
            decision=event["decision"],
            design_version_hash=event["designVersionHash"],
            actor_id=event["actorId"],
            actor_role=event["actorRole"],
            note=event.get("note"),
        )
        session.add(row)
        await session.flush()
        action = "design.approval." + event["decision"]
        await audit(session, ctx, action, "Design", design_id, {"versionHash": event["designVersionHash"]})
    return row.to_row()


@router.get("/designs/{design_id}/approvals")
async def list_approvals(ctx: CurrentCtx, design_id: str, session: Session) -> Any:
    """31. The approval trail, oldest first, and the latest decision on the head version (or null)."""
    design = await load_design(session, ctx, design_id)
    query = (
        select(ApprovalEvent).where(ApprovalEvent.design_id == design_id).order_by(ApprovalEvent.seq.asc())
    )
    trail = []
    for row in (await session.execute(query)).scalars().all():
        event: dict[str, Any] = {
            "decision": row.decision,
            "designVersionHash": row.design_version_hash,
            "actorId": row.actor_id,
            "actorRole": row.actor_role,
            "atIso": iso_ms(row.at),
        }
        if row.note:  # left out when empty or null
            event["note"] = row.note
        trail.append(event)
    return {
        "trail": trail,
        "headVersionHash": design.head_version_hash,
        "headDecision": latest_decision(trail, design.head_version_hash),  # type: ignore[arg-type]
    }
