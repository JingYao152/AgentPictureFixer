import { useCallback, useEffect, useRef, useState } from "react";
import type { AgentMessageResponse, DagStep, PlanResponse } from "../../api/generated/types.gen";

type PlanStatus = PlanResponse["status"];

export interface ToolRunEvent {
  event_type:
    | "progress"
    | "run_queued"
    | "step_completed"
    | "cancelled"
    | "plan_completed"
    | "error";
  session_id: string;
  tool_run_id: string;
  tool_name: string;
  progress: number;
  status: "queued" | "running" | "succeeded" | "failed" | "cancelled";
  data?: Record<string, unknown>;
  error?: string;
  error_code?: string;
  params?: Record<string, unknown>;
}

export interface PlanUpdatedEvent {
  event_type: "plan_updated";
  session_id: string;
  plan_id: string;
  status: PlanStatus;
  steps: DagStep[];
}

export interface AgentMessageEvent {
  event_type: "agent_message";
  session_id: string;
  message: AgentMessageResponse;
  revision_updated: boolean;
}

export interface AgentStepEvent {
  event_type: "agent_step";
  session_id: string;
  turn_id: string;
  message_id: string;
  iteration: number;
  tool: string;
  params_summary?: Record<string, unknown>;
  status: "succeeded" | "failed" | "blocked" | "handoff";
  revision_id?: string | null;
  revision_number?: number | null;
  observation: string;
}

export interface RevisionUpdatedEvent {
  event_type: "revision_updated";
  session_id: string;
  revision_id: string;
  revision_number: number;
}

export type SSEEvent =
  | ToolRunEvent
  | PlanUpdatedEvent
  | AgentMessageEvent
  | AgentStepEvent
  | RevisionUpdatedEvent;

export type SSEConnectionState = "idle" | "connecting" | "connected" | "reconnecting" | "degraded";

export interface SSEOpenMeta {
  isReconnect: boolean;
  hasLastEventId: boolean;
}

export interface UseSSEOptions {
  sessionId?: string | null;
  baseUrl?: string;
  onStepCompleted?: (event: ToolRunEvent) => void;
  onPlanUpdated?: (event: PlanUpdatedEvent) => void;
  onAgentMessage?: (event: AgentMessageEvent) => void;
  onAgentStep?: (event: AgentStepEvent) => void;
  onRevisionUpdated?: (event: RevisionUpdatedEvent) => void;
  onOpen?: (meta: SSEOpenMeta) => void;
  onError?: (error: {
    detail?: string;
    error_code?: string;
    params?: Record<string, unknown>;
  }) => void;
}

const TERMINAL_STATUSES = new Set<ToolRunEvent["status"]>(["succeeded", "failed", "cancelled"]);
const MAX_RETRIES = 10;
const BASE_RETRY_DELAY_MS = 1_000;
const MAX_RETRY_DELAY_MS = 30_000;
const VISIBILITY_DISCONNECT_DELAY_MS = 30_000;

export function useSSE({
  sessionId,
  baseUrl = "/api",
  onStepCompleted,
  onPlanUpdated,
  onAgentMessage,
  onAgentStep,
  onRevisionUpdated,
  onOpen,
  onError,
}: UseSSEOptions) {
  const [connectionState, setConnectionState] = useState<SSEConnectionState>("idle");
  const [activeTask, setActiveTask] = useState<ToolRunEvent | null>(null);

  const eventSourceRef = useRef<EventSource | null>(null);
  const lastEventIdRef = useRef<string | null>(null);
  const connectRef = useRef<(() => void) | null>(null);
  const callbacksRef = useRef({
    onStepCompleted,
    onPlanUpdated,
    onAgentMessage,
    onAgentStep,
    onRevisionUpdated,
    onOpen,
    onError,
  });
  callbacksRef.current = {
    onStepCompleted,
    onPlanUpdated,
    onAgentMessage,
    onAgentStep,
    onRevisionUpdated,
    onOpen,
    onError,
  };

  const terminalState = useRef<{
    sessionId: string | null;
    byRun: Map<string, string>;
  }>({ sessionId: null, byRun: new Map() });

  const settleTask = useCallback((runId: string, status: ToolRunEvent["status"]) => {
    terminalState.current.byRun.set(runId, status);
    setActiveTask((previous) => (previous?.tool_run_id === runId ? null : previous));
  }, []);

  /** Show an accepted 202 submission as queued before the worker reports. */
  const seedActiveTask = useCallback(
    (task: { tool_run_id: string; tool_name: string; progress?: number }) => {
      if (terminalState.current.byRun.has(task.tool_run_id)) return;
      setActiveTask({
        event_type: "run_queued",
        session_id: sessionId ?? "",
        tool_run_id: task.tool_run_id,
        tool_name: task.tool_name,
        progress: task.progress ?? 0,
        status: "queued",
      });
    },
    [sessionId],
  );

  const retryConnection = useCallback(() => {
    connectRef.current?.();
  }, []);

  useEffect(() => {
    if (!sessionId) {
      lastEventIdRef.current = null;
      setConnectionState("idle");
      setActiveTask(null);
      return;
    }

    if (terminalState.current.sessionId !== sessionId) {
      terminalState.current = { sessionId, byRun: new Map() };
      lastEventIdRef.current = null;
    }
    const terminalByRun = terminalState.current.byRun;

    let disposed = false;
    let retryAttempt = 0;
    let wasDisconnected = false;
    let pausedByVisibility = false;
    let reconnectTimer: ReturnType<typeof setTimeout> | null = null;
    let visibilityTimer: ReturnType<typeof setTimeout> | null = null;

    const clearReconnectTimer = () => {
      if (reconnectTimer !== null) {
        clearTimeout(reconnectTimer);
        reconnectTimer = null;
      }
    };

    const clearVisibilityTimer = () => {
      if (visibilityTimer !== null) {
        clearTimeout(visibilityTimer);
        visibilityTimer = null;
      }
    };

    const handleMessage = (evt: MessageEvent) => {
      if (evt.lastEventId) {
        lastEventIdRef.current = evt.lastEventId;
      }
      try {
        const payload: SSEEvent = JSON.parse(evt.data);

        if (payload.event_type === "plan_updated") {
          callbacksRef.current.onPlanUpdated?.(payload);
          return;
        }

        if (payload.event_type === "agent_message") {
          callbacksRef.current.onAgentMessage?.(payload);
          return;
        }

        if (payload.event_type === "agent_step") {
          callbacksRef.current.onAgentStep?.(payload);
          return;
        }

        if (payload.event_type === "revision_updated") {
          callbacksRef.current.onRevisionUpdated?.(payload);
          return;
        }

        const isTerminal = TERMINAL_STATUSES.has(payload.status);

        if (!isTerminal) {
          if (terminalByRun.has(payload.tool_run_id)) {
            return;
          }
          if (payload.event_type === "progress" || payload.event_type === "run_queued") {
            setActiveTask(payload);
          }
          return;
        }

        const resolvedStatus: ToolRunEvent["status"] =
          payload.status === "succeeded" ||
          payload.status === "failed" ||
          payload.status === "cancelled"
            ? payload.status
            : payload.event_type === "step_completed"
              ? "succeeded"
              : "failed";

        if (terminalByRun.get(payload.tool_run_id) === resolvedStatus) {
          return;
        }
        terminalByRun.set(payload.tool_run_id, resolvedStatus);
        setActiveTask(null);

        if (resolvedStatus === "succeeded") {
          callbacksRef.current.onStepCompleted?.(payload);
        } else if (resolvedStatus === "failed") {
          callbacksRef.current.onError?.({
            detail: payload.error,
            error_code: payload.error_code,
            params: payload.params,
          });
        }
      } catch (err) {
        console.warn("Failed to parse SSE payload:", err, evt.data);
      }
    };

    const connect = () => {
      if (disposed) return;
      if (eventSourceRef.current) {
        eventSourceRef.current.close();
        eventSourceRef.current = null;
      }

      setConnectionState(wasDisconnected ? "reconnecting" : "connecting");

      const baseEndpoint = `${baseUrl}/sessions/${sessionId}/events`;
      const lastEventId = lastEventIdRef.current;
      const url = lastEventId
        ? `${baseEndpoint}?last_event_id=${encodeURIComponent(lastEventId)}`
        : baseEndpoint;

      const es = new EventSource(url, { withCredentials: true });
      eventSourceRef.current = es;

      es.onopen = () => {
        if (disposed || eventSourceRef.current !== es) return;
        const isReconnect = wasDisconnected;
        const hasLastEventId = Boolean(lastEventIdRef.current);
        retryAttempt = 0;
        wasDisconnected = false;
        pausedByVisibility = false;
        setConnectionState("connected");
        callbacksRef.current.onOpen?.({ isReconnect, hasLastEventId });
      };

      es.addEventListener("progress", handleMessage);
      es.addEventListener("run_queued", handleMessage);
      es.addEventListener("step_completed", handleMessage);
      es.addEventListener("cancelled", handleMessage);
      es.addEventListener("plan_updated", handleMessage);
      es.addEventListener("agent_message", handleMessage);
      es.addEventListener("agent_step", handleMessage);
      es.addEventListener("revision_updated", handleMessage);
      es.addEventListener("error", (event) => {
        if (event instanceof MessageEvent) {
          handleMessage(event);
          return;
        }
        if (disposed || eventSourceRef.current !== es) return;
        es.close();
        eventSourceRef.current = null;
        wasDisconnected = true;

        if (pausedByVisibility) return;

        if (retryAttempt >= MAX_RETRIES) {
          clearReconnectTimer();
          setConnectionState("degraded");
          return;
        }

        const cap = Math.min(MAX_RETRY_DELAY_MS, BASE_RETRY_DELAY_MS * 2 ** retryAttempt);
        const delay = Math.random() * cap;
        retryAttempt += 1;
        setConnectionState("reconnecting");
        clearReconnectTimer();
        reconnectTimer = setTimeout(() => {
          reconnectTimer = null;
          connect();
        }, delay);
      });
    };

    connectRef.current = () => {
      if (disposed) return;
      retryAttempt = 0;
      pausedByVisibility = false;
      clearReconnectTimer();
      clearVisibilityTimer();
      connect();
    };

    const handleVisibilityChange = () => {
      if (disposed || typeof document === "undefined") return;
      if (document.visibilityState === "hidden") {
        clearVisibilityTimer();
        visibilityTimer = setTimeout(() => {
          visibilityTimer = null;
          if (disposed || document.visibilityState !== "hidden") return;
          pausedByVisibility = true;
          wasDisconnected = true;
          clearReconnectTimer();
          if (eventSourceRef.current) {
            eventSourceRef.current.close();
            eventSourceRef.current = null;
          }
          setConnectionState("idle");
        }, VISIBILITY_DISCONNECT_DELAY_MS);
      } else if (document.visibilityState === "visible") {
        clearVisibilityTimer();
        if (pausedByVisibility) {
          pausedByVisibility = false;
          connect();
        }
      }
    };

    if (typeof document !== "undefined") {
      document.addEventListener("visibilitychange", handleVisibilityChange);
    }

    connect();

    return () => {
      disposed = true;
      connectRef.current = null;
      clearReconnectTimer();
      clearVisibilityTimer();
      if (typeof document !== "undefined") {
        document.removeEventListener("visibilitychange", handleVisibilityChange);
      }
      if (eventSourceRef.current) {
        eventSourceRef.current.close();
        eventSourceRef.current = null;
      }
      setConnectionState("idle");
    };
  }, [sessionId, baseUrl]);

  return {
    isConnected: connectionState === "connected",
    connectionState,
    retryConnection,
    activeTask,
    settleTask,
    seedActiveTask,
  };
}

export default useSSE;
