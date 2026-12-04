"""Comments and approvals (packages/collab/src/comments.ts, spec 5.12).

2D pins and 3D anchors, @mentions, and the approval workflow with its audit
trail. Persistence is append-only: these functions return new values and never
change the ones they are given.

Values are plain dicts with the TS field names. A field the TS type marks
optional (`panelId?`) is left out of the dict when not given; that is
JavaScript's `undefined`. None stands for JSON null, which is different:
`postComment` checks `anchor.x === undefined`, so an anchor with `"x": None`
passes and one without "x" does not.
"""

import re
from typing import Literal, NotRequired, TypedDict

from app.domain.collab._js import js_get
from app.domain.shared.errors import DomainError
from app.domain.shared.js import js_trim, js_truthy

AnchorKind = Literal["panel2d", "point3d"]


class CommentAnchor(TypedDict):
    kind: AnchorKind
    panelId: NotRequired[str]  # 2D pin
    x: NotRequired[float]  # 2D pin position (panel-local mm)
    y: NotRequired[float]
    point3d: NotRequired[list[float]]  # 3D annotation anchor: [x, y, z]


CommentStatus = Literal["open", "resolved"]


class Comment(TypedDict):
    id: str
    designVersionHash: str
    authorId: str
    body: str
    mentions: list[str]  # extracted @ids
    anchor: CommentAnchor
    status: CommentStatus
    createdAtIso: str


class NewComment(TypedDict):
    """`Omit<Comment, "mentions" | "status">`: what post_comment takes."""

    id: str
    designVersionHash: str
    authorId: str
    body: str
    anchor: CommentAnchor
    createdAtIso: str


# `/@[a-zA-Z0-9_-]+/g`: ASCII letters and digits only, so "@josé" mentions "jos".
_MENTION = re.compile(r"@[a-zA-Z0-9_-]+")


def extract_mentions(body: str) -> list[str]:
    """The @ids in the text, without the @, each once, in order of first appearance."""
    # `[...new Set(...)]`: dict.fromkeys keeps the first position of each id, as a Set does.
    return list(dict.fromkeys(hit[1:] for hit in _MENTION.findall(body)))


def post_comment(base: NewComment) -> Comment:
    """A new open comment with its mentions. The API turns the errors into 422s.

    Keys come out in the order of `base`, then mentions and status (`{...base, mentions, status}`).
    """
    # JavaScript's trim(), not str.strip(): they disagree on a few characters (see shared/js.py).
    if not js_trim(base["body"]):
        raise DomainError("comment body required")
    anchor = base["anchor"]
    # Only panelId and x are checked for a 2D pin; a pin without y is accepted.
    if anchor["kind"] == "panel2d" and (not js_truthy(anchor.get("panelId")) or "x" not in anchor):
        raise DomainError("2D pin needs panelId + position")
    # js_truthy, not `not ...`: an empty list is a point in JavaScript (arrays are truthy).
    if anchor["kind"] == "point3d" and not js_truthy(anchor.get("point3d")):
        raise DomainError("3D anchor needs a point")
    return {**base, "mentions": extract_mentions(base["body"]), "status": "open"}


def resolve_comment(c: Comment, user_id: str) -> Comment:
    """The comment, resolved. The API turns the error into a 409.

    `user_id` is not used: who resolved a comment is not recorded (as in the TS code).
    """
    if c.get("status") == "resolved":
        raise DomainError("already resolved")
    return {**c, "status": "resolved"}


Role = Literal["Owner", "Editor", "Viewer"]
ApprovalDecision = Literal["approved", "changes-requested"]


class ApprovalEvent(TypedDict):
    decision: ApprovalDecision
    designVersionHash: str
    actorId: str
    actorRole: Role
    note: NotRequired[str]
    atIso: str


_CAN_APPROVE: dict[str, bool] = {"Owner": True, "Editor": True, "Viewer": False}


def record_approval(trail: list[ApprovalEvent], ev: ApprovalEvent) -> list[ApprovalEvent]:
    """A new trail with `ev` appended (Law #6/#7: events are only ever appended).

    Any role that is not Owner or Editor is refused with the Viewer message. The
    API calls it with an empty trail, only for this check, and answers 403
    (shape B) with the message.
    """
    # js_get: in JavaScript, _CAN_APPROVE["constructor"] is a (truthy) function, so it would pass.
    if not js_truthy(js_get(_CAN_APPROVE, ev["actorRole"])):
        raise DomainError("Viewers cannot approve designs")
    return [*trail, ev]


def latest_decision(trail: list[ApprovalEvent], version_hash: str) -> ApprovalDecision | None:
    """The decision of the last event for this version, or None (null) if it has none."""
    events = [e for e in trail if e["designVersionHash"] == version_hash]
    return events[-1]["decision"] if events else None
