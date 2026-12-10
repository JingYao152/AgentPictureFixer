import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  cancelToolRunApiToolRunsRunIdCancelPost,
  createAgentTurnApiSessionsSessionIdAgentTurnsPost,
} from "../../../api/generated/sdk.gen";
import type {
  AgentMessageResponse,
  AgentTurnResponse,
  PlanResponse,
} from "../../../api/generated/types.gen";
import type { AgentExecutionMode } from "../../../features/agent-bar/AgentBar";
import type { ReactTraceItem } from "../../../features/agent-bar/ReactTraceList";
import {
  type AgentMessageEvent,
  type AgentStepEvent,
  type PlanUpdatedEvent,
  type RevisionUpdatedEvent,
  type SSEConnectionState,
  type SSEOpenMeta,
  type ToolRunEvent,
  useSSE,
} from "../../../features/agent-bar/useSSE";
import type { EditorToastTone } from "../../../features/canvas/EditorToastBanner";
import { resolveErrorMessage } from "../../../i18n/errorMessage";
import { useViewportStore } from "../../../stores/useViewportStore";
import {
  applyAgentTurnSuccess,
  cancelPendingSessionInvalidation,
  invalidateSessionQueries,
} from "../helpers/agentSseEvents";
import { extractTaskRevisionId, extractTraceRevisionIds } from "../helpers/turnRevisionHelpers";
import {
  ACTIVE_PLAN_STATUSES,
  type PlanActionKind,
  TERMINAL_PLAN_STATUSES,
  executePlanAction,
  extractRecoveredAssetIds,
  fetchAgentMessages,
  fetchSessionPlans,
  formatStepCompletionNotice,
  isAbortError,
  isPlanVisibleInMessages,
  patchPlanInMessages,
  upsertAgentMessage,
  upsertReactStep,
} from "./agentSessionHelpers";

export interface AiEditCompletionHint {
  revisionId?: string | null;
  messageId?: string | null;
  planId?: string | null;
  drawerExpanded: boolean;
}

export interface UseEditorAgentSessionOptions {
  sessionId: string;
  hasSelection: boolean;
  includeSelection: boolean;
  isEditingPaused: boolean;
  showNotice: (text: string, tone?: EditorToastTone) => void;
  setRecoverableAssetIds: (ids: string[]) => void;
  onCandidatesProduced: () => void;
  onAiEditCompleted?: (hint: AiEditCompletionHint) => void;
  getLastSavedRevisionId?: () => string | null;
}

export interface UseEditorAgentSessionResult {
  activeTask: ToolRunEvent | null;
  isConnected: boolean;
  connectionState: SSEConnectionState;
  retryConnection: () => void;
  seedActiveTask: ReturnType<typeof useSSE>["seedActiveTask"];
  messages: AgentMessageResponse[];
  activePlan: PlanResponse | null;
  dismissPlan: () => void;
  agentMode: AgentExecutionMode;
  setAgentMode: (mode: AgentExecutionMode) => void;
  liveReactSteps: ReactTraceItem[];
  isSubmittingTurn: boolean;
  effectiveDrawerExpanded: boolean;
  showStandalonePlan: boolean;
  handleDrawerExpandedChange: (open: boolean) => void;
  handleGenerate: (promptText: string, nextIncludeSelection?: boolean) => Promise<boolean>;
  handleCancelTurn: () => void;
  handleCancelTask: () => Promise<void>;
  handleConfirmPlan: (planId?: string) => Promise<void>;
  handleCancelPlan: (planId?: string) => Promise<void>;
  handleRetryPlan: (planId?: string) => Promise<void>;
}

export function useEditorAgentSession({
  sessionId,
  hasSelection,
  includeSelection,
  isEditingPaused,
  showNotice,
  setRecoverableAssetIds,
  onCandidatesProduced,
  onAiEditCompleted,
  getLastSavedRevisionId,
}: Readonly<UseEditorAgentSessionOptions>): UseEditorAgentSessionResult {
  const { t } = useTranslation();
  const queryCache = useQueryClient();
  const activeTool = useViewportStore((state) => state.activeTool);
  const setActiveTool = useViewportStore((state) => state.setActiveTool);

  const turnAbortRef = useRef<AbortController | null>(null);
  const [activePlan, setActivePlan] = useState<PlanResponse | null>(null);
  const [isDrawerExpanded, setIsDrawerExpanded] = useState(false);
  const [agentMode, setAgentMode] = useState<AgentExecutionMode>("auto");
  const [liveReactSteps, setLiveReactSteps] = useState<ReactTraceItem[]>([]);
  const effectiveDrawerExpandedRef = useRef(false);
  effectiveDrawerExpandedRef.current = activeTool !== "brush" && isDrawerExpanded;

  useEffect(() => {
    if (activeTool === "brush") setIsDrawerExpanded(false);
  }, [activeTool]);

  const handleDrawerExpandedChange = useCallback(
    (open: boolean) => {
      setIsDrawerExpanded(open);
      if (open && activeTool === "brush") setActiveTool("select");
    },
    [activeTool, setActiveTool],
  );

  const invalidateSession = useCallback(
    (sid: string) => invalidateSessionQueries(queryCache, sid),
    [queryCache],
  );

  useEffect(() => {
    return () => {
      turnAbortRef.current?.abort();
      turnAbortRef.current = null;
      cancelPendingSessionInvalidation(sessionId);
    };
  }, [sessionId]);

  const messagesQuery = useQuery<AgentMessageResponse[]>({
    queryKey: ["agent-messages", sessionId],
    queryFn: () => fetchAgentMessages(sessionId),
    enabled: !!sessionId,
    retry: 1,
  });
  const plansQuery = useQuery<PlanResponse[]>({
    queryKey: ["plans", sessionId],
    queryFn: () => fetchSessionPlans(sessionId),
    enabled: !!sessionId,
    retry: 1,
  });
  useEffect(() => {
    if (plansQuery.data === undefined) return;
    setActivePlan(plansQuery.data.find((p) => ACTIVE_PLAN_STATUSES.has(p.status)) ?? null);
  }, [plansQuery.data]);

  const onCompleted = useCallback(
    (event: ToolRunEvent) => {
      if (event.session_id && event.session_id !== sessionId) return;
      onCandidatesProduced();
      showNotice(formatStepCompletionNotice(event, t), "status");
      invalidateSession(event.session_id);
      onAiEditCompleted?.({
        revisionId: extractTaskRevisionId(event),
        drawerExpanded: effectiveDrawerExpandedRef.current,
      });
    },
    [invalidateSession, onAiEditCompleted, onCandidatesProduced, sessionId, showNotice, t],
  );

  const onTaskError = useCallback(
    (error: { detail?: string; error_code?: string; params?: Record<string, unknown> }) => {
      setRecoverableAssetIds(extractRecoveredAssetIds(error));
      showNotice(resolveErrorMessage(error, "editor.taskFailed"), "error");
      invalidateSession(sessionId);
    },
    [invalidateSession, sessionId, setRecoverableAssetIds, showNotice],
  );

  const onPlanUpdated = useCallback(
    (event: PlanUpdatedEvent) => {
      setActivePlan((prev) =>
        prev && prev.id === event.plan_id
          ? { ...prev, status: event.status, dag_steps: event.steps }
          : prev,
      );
      if (TERMINAL_PLAN_STATUSES.has(event.status)) {
        void queryCache.invalidateQueries({ queryKey: ["plans", sessionId] });
        void queryCache.invalidateQueries({ queryKey: ["agent-messages", sessionId] });
        invalidateSession(sessionId);
        if (event.status === "completed") {
          onAiEditCompleted?.({
            planId: event.plan_id,
            drawerExpanded: effectiveDrawerExpandedRef.current,
          });
        }
      }
    },
    [invalidateSession, onAiEditCompleted, queryCache, sessionId],
  );

  const onAgentMessage = useCallback(
    (event: AgentMessageEvent) => {
      queryCache.setQueryData<AgentMessageResponse[]>(["agent-messages", sessionId], (prev = []) =>
        upsertAgentMessage(prev, event.message),
      );
      const hasPlanAssociation = Boolean(
        event.message.plan_id ||
          event.message.plan ||
          (event.message.meta && ("plan_id" in event.message.meta || "plan" in event.message.meta)),
      );
      if (hasPlanAssociation) {
        void queryCache.invalidateQueries({ queryKey: ["plans", sessionId] });
      }
      if (event.revision_updated) {
        invalidateSession(sessionId);
        if (event.message.role === "assistant") {
          onAiEditCompleted?.({
            messageId: event.message.id,
            revisionId: event.message.revision_id ?? null,
            drawerExpanded: effectiveDrawerExpandedRef.current,
          });
        }
      }
    },
    [invalidateSession, onAiEditCompleted, queryCache, sessionId],
  );

  const onAgentStep = useCallback(
    (event: AgentStepEvent) => {
      setLiveReactSteps((prev) => upsertReactStep(prev, event));
      if (event.revision_id) invalidateSession(sessionId);
    },
    [invalidateSession, sessionId],
  );

  const onRevisionUpdated = useCallback(
    (event: RevisionUpdatedEvent) => {
      const lastSaved = getLastSavedRevisionId?.();
      if (event.revision_id && lastSaved && event.revision_id === lastSaved) {
        return;
      }
      invalidateSession(sessionId);
    },
    [getLastSavedRevisionId, invalidateSession, sessionId],
  );

  const onSSEOpen = useCallback(
    (meta: SSEOpenMeta) => {
      if (!meta.isReconnect || meta.hasLastEventId) return;
      invalidateSession(sessionId);
      void queryCache.invalidateQueries({ queryKey: ["agent-messages", sessionId] });
      void queryCache.invalidateQueries({ queryKey: ["plans", sessionId] });
    },
    [invalidateSession, queryCache, sessionId],
  );

  const { activeTask, isConnected, connectionState, retryConnection, settleTask, seedActiveTask } =
    useSSE({
      sessionId,
      onStepCompleted: onCompleted,
      onPlanUpdated,
      onAgentMessage,
      onAgentStep,
      onRevisionUpdated,
      onOpen: onSSEOpen,
      onError: onTaskError,
    });

  const turnMutation = useMutation({
    mutationFn: async (vars: {
      promptText: string;
      attachSelection: boolean;
      mode: AgentExecutionMode;
      signal: AbortSignal;
    }) => {
      if (!sessionId || !isConnected) throw new Error(t("editor.sessionNotConnected"));
      const res = await createAgentTurnApiSessionsSessionIdAgentTurnsPost({
        path: { session_id: sessionId },
        body: { prompt: vars.promptText, include_selection: vars.attachSelection, mode: vars.mode },
        signal: vars.signal,
        throwOnError: true as const,
      });
      return res.data as unknown as AgentTurnResponse;
    },
    onMutate: () => setLiveReactSteps([]),
    onSuccess: (turn) => {
      setLiveReactSteps([]);
      applyAgentTurnSuccess(queryCache, sessionId, turn, setActivePlan, invalidateSession);
      const assistantMsg = turn.assistant_message;
      const hasTraceRevs = extractTraceRevisionIds(assistantMsg?.meta).length > 0;
      const planCompleted = turn.plan?.status === "completed";
      if (planCompleted || hasTraceRevs || Boolean(assistantMsg?.revision_id)) {
        onAiEditCompleted?.({
          messageId: assistantMsg?.id ?? null,
          planId: planCompleted ? (turn.plan?.id ?? null) : null,
          revisionId: assistantMsg?.revision_id ?? turn.plan?.completed_revision_id ?? null,
          drawerExpanded: effectiveDrawerExpandedRef.current,
        });
      }
    },
    onError: (error: unknown, variables) => {
      setLiveReactSteps([]);
      if ((messagesQuery.data ?? []).length === 0) setIsDrawerExpanded(false);
      if (isAbortError(error, variables.signal)) {
        showNotice(t("agentBar.turnCancelled"), "status");
        void queryCache.invalidateQueries({ queryKey: ["agent-messages", sessionId] });
        invalidateSession(sessionId);
        return;
      }
      showNotice(resolveErrorMessage(error, "editor.planCreateFailed"), "error");
    },
  });

  const runPlanAction = useCallback(
    async (
      kind: PlanActionKind,
      planId: string | undefined,
      errorKey: "editor.planConfirmFailed" | "editor.planCancelFailed" | "editor.planRetryFailed",
    ) => {
      const targetId = planId ?? activePlan?.id;
      if (!sessionId || !targetId) return;
      try {
        const updated = await executePlanAction(kind, sessionId, targetId);
        setActivePlan(updated);
        queryCache.setQueryData<AgentMessageResponse[]>(["agent-messages", sessionId], (prev) =>
          patchPlanInMessages(prev, updated),
        );
        if (kind !== "cancel" && updated.status === "completed") invalidateSession(sessionId);
      } catch (error: unknown) {
        showNotice(resolveErrorMessage(error, errorKey), "error");
      }
    },
    [activePlan?.id, invalidateSession, queryCache, sessionId, showNotice],
  );

  const handleConfirmPlan = useCallback(
    (id?: string) => runPlanAction("confirm", id, "editor.planConfirmFailed"),
    [runPlanAction],
  );
  const handleCancelPlan = useCallback(
    (id?: string) => runPlanAction("cancel", id, "editor.planCancelFailed"),
    [runPlanAction],
  );
  const handleRetryPlan = useCallback(
    (id?: string) => runPlanAction("retry", id, "editor.planRetryFailed"),
    [runPlanAction],
  );

  const handleGenerate = useCallback(
    async (promptText: string, nextIncludeSelection?: boolean): Promise<boolean> => {
      if (!sessionId || !isConnected) {
        if ((messagesQuery.data ?? []).length === 0) setIsDrawerExpanded(false);
        showNotice(t("editor.sessionNotConnected"), "error");
        return false;
      }
      showNotice("");
      handleDrawerExpandedChange(true);
      const attachSelection = hasSelection ? (nextIncludeSelection ?? includeSelection) : false;
      turnAbortRef.current?.abort();
      const controller = new AbortController();
      turnAbortRef.current = controller;
      try {
        await turnMutation.mutateAsync({
          promptText,
          attachSelection,
          mode: agentMode,
          signal: controller.signal,
        });
        return true;
      } catch {
        return false;
      } finally {
        if (turnAbortRef.current === controller) turnAbortRef.current = null;
      }
    },
    [
      agentMode,
      handleDrawerExpandedChange,
      hasSelection,
      includeSelection,
      isConnected,
      messagesQuery.data,
      sessionId,
      showNotice,
      t,
      turnMutation,
    ],
  );

  const handleCancelTurn = useCallback(() => turnAbortRef.current?.abort(), []);

  const handleCancelTask = useCallback(async () => {
    if (!activeTask) return;
    try {
      const res = await cancelToolRunApiToolRunsRunIdCancelPost({
        path: { run_id: activeTask.tool_run_id },
        throwOnError: true as const,
      });
      settleTask(
        activeTask.tool_run_id,
        (res.data as unknown as { status: ToolRunEvent["status"] }).status,
      );
    } catch (error: unknown) {
      showNotice(resolveErrorMessage(error, "editor.taskCancelFailed"), "error");
    }
  }, [activeTask, settleTask, showNotice]);

  const dismissPlan = useCallback(() => setActivePlan(null), []);
  const messages = messagesQuery.data ?? [];
  const effectiveDrawerExpanded = activeTool !== "brush" && isDrawerExpanded;
  const isActivePlanVisibleInDrawer =
    effectiveDrawerExpanded && isPlanVisibleInMessages(activePlan, messages);
  const showStandalonePlan = Boolean(
    activePlan && !isEditingPaused && !isActivePlanVisibleInDrawer && activeTool !== "brush",
  );

  return {
    activeTask,
    isConnected,
    connectionState,
    retryConnection,
    seedActiveTask,
    messages,
    activePlan,
    dismissPlan,
    agentMode,
    setAgentMode,
    liveReactSteps,
    isSubmittingTurn: turnMutation.isPending,
    effectiveDrawerExpanded,
    showStandalonePlan,
    handleDrawerExpandedChange,
    handleGenerate,
    handleCancelTurn,
    handleCancelTask,
    handleConfirmPlan,
    handleCancelPlan,
    handleRetryPlan,
  };
}
