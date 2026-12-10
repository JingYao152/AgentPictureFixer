import type {
  AgentMessageResponse,
  DagStep,
  PlanResponse,
  RevisionSummary,
} from "../../../api/generated/types.gen";
import type { ToolRunEvent } from "../../../features/agent-bar/useSSE";

export interface TurnRevisionRange {
  beforeRevisionId: string;
  afterRevisionId: string;
  beforeRevisionNumber: number | null;
  afterRevisionNumber: number | null;
}

export type RevisionLookup = RevisionSummary[] | ReadonlyMap<string, RevisionSummary>;

export function indexRevisionsById(
  revisions: RevisionSummary[] | undefined,
): Map<string, RevisionSummary> {
  const map = new Map<string, RevisionSummary>();
  if (!revisions?.length) return map;
  for (const rev of revisions) {
    map.set(rev.id, rev);
  }
  return map;
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === "string" && value.trim().length > 0;
}

function findRevision(
  revisionId: string | null | undefined,
  revisions: RevisionLookup | undefined,
): RevisionSummary | undefined {
  if (!revisionId || !revisions) return undefined;
  if (revisions instanceof Map) {
    return revisions.get(revisionId);
  }
  if (!Array.isArray(revisions) || revisions.length === 0) return undefined;
  return revisions.find((rev) => rev.id === revisionId);
}

function buildRange(
  beforeRevisionId: string | null | undefined,
  afterRevisionId: string | null | undefined,
  revisions: RevisionLookup | undefined,
): TurnRevisionRange | null {
  if (!isNonEmptyString(beforeRevisionId) || !isNonEmptyString(afterRevisionId)) {
    return null;
  }
  if (beforeRevisionId === afterRevisionId) {
    return null;
  }
  const beforeRev = findRevision(beforeRevisionId, revisions);
  const afterRev = findRevision(afterRevisionId, revisions);
  return {
    beforeRevisionId,
    afterRevisionId,
    beforeRevisionNumber: beforeRev?.revision_number ?? null,
    afterRevisionNumber: afterRev?.revision_number ?? null,
  };
}

/** Extract ordered revision IDs produced by a ReAct turn's trace metadata. */
export function extractTraceRevisionIds(meta?: Record<string, unknown>): string[] {
  const raw = meta?.react_trace;
  if (!Array.isArray(raw)) return [];
  const ids: string[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const revId = (entry as Record<string, unknown>).revision_id;
    if (isNonEmptyString(revId)) {
      ids.push(revId);
    }
  }
  return ids;
}

/** Extract ordered revision IDs from completed DAG steps when present on step payloads. */
export function extractPlanStepRevisionIds(plan: PlanResponse | null | undefined): string[] {
  if (!plan?.dag_steps?.length) return [];
  const ids: string[] = [];
  for (const step of plan.dag_steps) {
    const record = step as DagStep & { revision_id?: unknown };
    if (record.status && record.status !== "succeeded") continue;
    if (isNonEmptyString(record.revision_id)) {
      ids.push(record.revision_id);
    }
  }
  return ids;
}

/** Extract a resulting revision ID from a completed async ToolRunEvent, if present. */
export function extractTaskRevisionId(event: ToolRunEvent | null | undefined): string | null {
  if (!event?.data || typeof event.data !== "object") return null;
  const revId = event.data.revision_id;
  return isNonEmptyString(revId) ? revId : null;
}

/** Resolve `(beforeRevisionId, afterRevisionId)` for a single revision using `revisions`. */
export function resolveSingleRevisionRange(
  revisionId: string | null | undefined,
  revisions: RevisionLookup | undefined,
): TurnRevisionRange | null {
  if (!isNonEmptyString(revisionId)) return null;
  const afterRev = findRevision(revisionId, revisions);
  const beforeId = afterRev?.parent_revision_id ?? null;
  return buildRange(beforeId, revisionId, revisions);
}

/** Resolve `(beforeRevisionId, afterRevisionId)` for a completed PlanResponse. */
export function resolvePlanRevisionRange(
  plan: PlanResponse | null | undefined,
  revisions: RevisionLookup | undefined,
): TurnRevisionRange | null {
  if (!plan || plan.status !== "completed") return null;

  const stepRevs = extractPlanStepRevisionIds(plan);
  if (stepRevs.length > 0) {
    const firstRevId = stepRevs[0];
    const afterRevId = stepRevs[stepRevs.length - 1];
    const firstRev = findRevision(firstRevId, revisions);
    const beforeId =
      firstRev?.parent_revision_id ?? plan.started_revision_id ?? plan.base_revision_id ?? null;
    return buildRange(beforeId, afterRevId, revisions);
  }

  if (isNonEmptyString(plan.completed_revision_id)) {
    const afterRev = findRevision(plan.completed_revision_id, revisions);
    const beforeId =
      plan.started_revision_id ?? plan.base_revision_id ?? afterRev?.parent_revision_id ?? null;
    return buildRange(beforeId, plan.completed_revision_id, revisions);
  }

  return null;
}

/**
 * Derive `{ beforeRevisionId, afterRevisionId }` for a completed mutating AI assistant turn.
 *
 * Precedence:
 * 1. ReAct trace revisions (`msg.meta.react_trace`)
 * 2. Completed linked Plan revisions (`linkedPlan.dag_steps` / `completed_revision_id`)
 * 3. Direct message revision (`msg.revision_id`)
 */
export function resolveTurnRevisionRange(
  msg: AgentMessageResponse,
  linkedPlan: PlanResponse | null | undefined,
  revisions: RevisionLookup | undefined,
): TurnRevisionRange | null {
  if (msg.role !== "assistant") return null;

  const traceRevs = extractTraceRevisionIds(msg.meta);
  if (traceRevs.length > 0) {
    const firstRevId = traceRevs[0];
    const afterRevId = traceRevs[traceRevs.length - 1];
    const firstRev = findRevision(firstRevId, revisions);
    return buildRange(firstRev?.parent_revision_id ?? null, afterRevId, revisions);
  }

  if (linkedPlan) {
    const planRange = resolvePlanRevisionRange(linkedPlan, revisions);
    if (planRange) return planRange;
    if (linkedPlan.status !== "completed") return null;
  }

  if (isNonEmptyString(msg.revision_id)) {
    return resolveSingleRevisionRange(msg.revision_id, revisions);
  }

  return null;
}
