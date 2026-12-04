// Collaboration (spec 5.12): 2D pins + 3D anchors, @mentions, approval
// workflow with audit trail. Persistence is append-only.

export type AnchorKind = "panel2d" | "point3d";

export interface CommentAnchor {
  kind: AnchorKind;
  panelId?: string;          // 2D pin
  x?: number; y?: number;    // 2D pin position (panel-local mm)
  point3d?: [number, number, number]; // 3D annotation anchor
}
export type CommentStatus = "open" | "resolved";
export interface Comment {
  id: string;
  designVersionHash: string;
  authorId: string;
  body: string;
  mentions: string[]; // extracted @ids
  anchor: CommentAnchor;
  status: CommentStatus;
  createdAtIso: string;
}
export function extractMentions(body: string): string[] {
  const hits = body.match(/@[a-zA-Z0-9_-]+/g) ?? [];
  return [...new Set(hits.map(h => h.slice(1)))];
}
export function postComment(base: Omit<Comment, "mentions" | "status">): Comment {
  if (!base.body.trim()) throw new Error("comment body required");
  if (base.anchor.kind === "panel2d" && (!base.anchor.panelId || base.anchor.x === undefined)) throw new Error("2D pin needs panelId + position");
  if (base.anchor.kind === "point3d" && !base.anchor.point3d) throw new Error("3D anchor needs a point");
  return { ...base, mentions: extractMentions(base.body), status: "open" };
}

export function resolveComment(c: Comment, userId: string): Comment {
  if (c.status === "resolved") throw new Error("already resolved");
  return { ...c, status: "resolved" };
}

export type Role = "Owner" | "Editor" | "Viewer";
export type ApprovalDecision = "approved" | "changes-requested";
export interface ApprovalEvent {
  decision: ApprovalDecision;
  designVersionHash: string;
  actorId: string;
  actorRole: Role;
  note?: string;
  atIso: string;
}
const CAN_APPROVE: Record<Role, boolean> = { Owner: true, Editor: true, Viewer: false };
// Immutable audit trail (Law #6/#7): events are only ever appended.
export function recordApproval(trail: ApprovalEvent[], ev: ApprovalEvent): ApprovalEvent[] {
  if (!CAN_APPROVE[ev.actorRole]) throw new Error("Viewers cannot approve designs");
  return [...trail, ev];
}

export function latestDecision(trail: ApprovalEvent[], versionHash: string): ApprovalDecision | null {
  const evs = trail.filter(e => e.designVersionHash === versionHash);
  return evs.length === 0 ? null : evs[evs.length - 1]!.decision;
}