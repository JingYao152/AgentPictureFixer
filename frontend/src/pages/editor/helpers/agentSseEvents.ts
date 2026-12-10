import type { QueryClient } from "@tanstack/react-query";
import type {
  AgentMessageResponse,
  AgentTurnResponse,
  PlanResponse,
} from "../../../api/generated/types.gen";
import { ACTIVE_PLAN_STATUSES, upsertAgentMessage } from "../hooks/agentSessionHelpers";

export const SESSION_INVALIDATION_DEBOUNCE_MS = 200;

const pendingInvalidationTimers = new Map<string, ReturnType<typeof setTimeout>>();

export function cancelPendingSessionInvalidation(sid?: string): void {
  if (sid !== undefined) {
    const timer = pendingInvalidationTimers.get(sid);
    if (timer !== undefined) {
      clearTimeout(timer);
      pendingInvalidationTimers.delete(sid);
    }
    return;
  }
  for (const timer of pendingInvalidationTimers.values()) {
    clearTimeout(timer);
  }
  pendingInvalidationTimers.clear();
}

export function invalidateSessionQueries(queryCache: QueryClient, sid: string): void {
  const existing = pendingInvalidationTimers.get(sid);
  if (existing !== undefined) {
    clearTimeout(existing);
  }
  const timer = setTimeout(() => {
    pendingInvalidationTimers.delete(sid);
    void queryCache.invalidateQueries({ queryKey: ["session", sid] });
    void queryCache.invalidateQueries({ queryKey: ["revisions", sid] });
    void queryCache.invalidateQueries({ queryKey: ["revision-tree", sid] });
  }, SESSION_INVALIDATION_DEBOUNCE_MS);
  pendingInvalidationTimers.set(sid, timer);
}

export function applyAgentTurnSuccess(
  queryCache: QueryClient,
  sessionId: string,
  turn: AgentTurnResponse,
  setActivePlan: (plan: PlanResponse) => void,
  invalidateSession: (sid: string) => void,
): void {
  if (turn.user_message && turn.assistant_message) {
    queryCache.setQueryData<AgentMessageResponse[]>(["agent-messages", sessionId], (prev = []) =>
      upsertAgentMessage(upsertAgentMessage(prev, turn.user_message), turn.assistant_message),
    );
  } else {
    void queryCache.invalidateQueries({ queryKey: ["agent-messages", sessionId] });
  }
  if (turn.plan) {
    if (ACTIVE_PLAN_STATUSES.has(turn.plan.status)) setActivePlan(turn.plan);
    void queryCache.invalidateQueries({ queryKey: ["plans", sessionId] });
    if (turn.plan.status === "completed") invalidateSession(sessionId);
  }
  if (turn.resolved_mode === "react" || (turn.iterations ?? 0) > 0) {
    invalidateSession(sessionId);
  }
}
