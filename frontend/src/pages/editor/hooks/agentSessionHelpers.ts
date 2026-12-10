import type { TFunction } from "i18next";
import {
  cancelPlanApiSessionsSessionIdPlansPlanIdCancelPost,
  confirmPlanApiSessionsSessionIdPlansPlanIdConfirmPost,
  listAgentMessagesApiSessionsSessionIdAgentMessagesGet,
  listPlansApiSessionsSessionIdPlansGet,
  retryPlanApiSessionsSessionIdPlansPlanIdRetryPost,
} from "../../../api/generated/sdk.gen";
import type { AgentMessageResponse, PlanResponse } from "../../../api/generated/types.gen";
import type { ReactTraceItem } from "../../../features/agent-bar/ReactTraceList";
import type { AgentStepEvent, ToolRunEvent } from "../../../features/agent-bar/useSSE";

export const ACTIVE_PLAN_STATUSES = new Set(["pending_confirm", "queued", "running", "failed"]);
export const TERMINAL_PLAN_STATUSES = new Set(["completed", "failed", "cancelled"]);

export function upsertReactStep(prev: ReactTraceItem[], event: AgentStepEvent): ReactTraceItem[] {
  const nextItem: ReactTraceItem = {
    iteration: event.iteration,
    tool: event.tool,
    params_summary: event.params_summary,
    status: event.status,
    revision_id: event.revision_id ?? null,
    revision_number: event.revision_number ?? null,
    observation: event.observation,
  };
  const idx = prev.findIndex((item) => item.iteration === event.iteration);
  return idx < 0 ? [...prev, nextItem] : prev.map((it, i) => (i === idx ? nextItem : it));
}

export function extractRecoveredAssetIds(error: {
  error_code?: string;
  params?: Record<string, unknown>;
}): string[] {
  if (error.error_code !== "job.revision_conflict") return [];
  const raw = error.params?.produced_asset_ids;
  return Array.isArray(raw) ? raw.filter((id): id is string => typeof id === "string") : [];
}

export function patchPlanInMessages(
  prev: AgentMessageResponse[] | undefined,
  updated: PlanResponse,
): AgentMessageResponse[] | undefined {
  return prev?.map((m) =>
    m.plan_id === updated.id || m.plan?.id === updated.id ? { ...m, plan: updated } : m,
  );
}

export function isAbortError(error: unknown, signal?: AbortSignal): boolean {
  if (signal?.aborted) return true;
  if (error instanceof DOMException && error.name === "AbortError") return true;
  return Boolean(
    error && typeof error === "object" && (error as { name?: unknown }).name === "AbortError",
  );
}

export function upsertAgentMessage(
  prev: AgentMessageResponse[],
  msg: AgentMessageResponse,
): AgentMessageResponse[] {
  const idx = prev.findIndex((m) => m.id === msg.id);
  if (idx < 0) return [...prev, msg];
  const next = [...prev];
  next[idx] = msg;
  return next;
}

export function formatStepCompletionNotice(event: ToolRunEvent, t: TFunction): string {
  const source = typeof event.data?.source === "string" ? event.data.source : undefined;
  const upstream = source?.startsWith("cloud:") ? source.slice("cloud:".length) : null;
  if (source === "mock") {
    return t("editor.mockResult", {
      reason: String(event.data?.fallback_reason || t("editor.cloudUnavailable")),
    });
  }
  if (upstream) return t("editor.cloudImageCompleteProvider", { provider: upstream });
  if (source?.startsWith("cloud")) return t("editor.cloudImageComplete");
  return t("editor.generationComplete");
}

export type PlanActionKind = "confirm" | "cancel" | "retry";

export async function executePlanAction(
  kind: PlanActionKind,
  sessionId: string,
  planId: string,
): Promise<PlanResponse> {
  if (kind === "confirm") {
    const res = await confirmPlanApiSessionsSessionIdPlansPlanIdConfirmPost({
      path: { session_id: sessionId, plan_id: planId },
      body: { confirmed: true },
      throwOnError: true as const,
    });
    return res.data as unknown as PlanResponse;
  }
  if (kind === "cancel") {
    const res = await cancelPlanApiSessionsSessionIdPlansPlanIdCancelPost({
      path: { session_id: sessionId, plan_id: planId },
      throwOnError: true as const,
    });
    return res.data as unknown as PlanResponse;
  }
  const res = await retryPlanApiSessionsSessionIdPlansPlanIdRetryPost({
    path: { session_id: sessionId, plan_id: planId },
    throwOnError: true as const,
  });
  return res.data as unknown as PlanResponse;
}

export async function fetchAgentMessages(sessionId: string): Promise<AgentMessageResponse[]> {
  const res = await listAgentMessagesApiSessionsSessionIdAgentMessagesGet({
    path: { session_id: sessionId },
    throwOnError: true as const,
  });
  return (res.data as unknown as AgentMessageResponse[]) ?? [];
}

export async function fetchSessionPlans(sessionId: string): Promise<PlanResponse[]> {
  const res = await listPlansApiSessionsSessionIdPlansGet({
    path: { session_id: sessionId },
    throwOnError: true as const,
  });
  return (res.data as unknown as PlanResponse[]) ?? [];
}

export function isPlanVisibleInMessages(
  plan: PlanResponse | null,
  messages: AgentMessageResponse[],
): boolean {
  if (!plan) return false;
  return messages.some(
    (m) => m.role === "assistant" && (m.plan_id === plan.id || m.plan?.id === plan.id),
  );
}
