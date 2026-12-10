import { act, cleanup, renderHook } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { useSSE } from "../useSSE";

let latest: FakeEventSource | null = null;
const instances: FakeEventSource[] = [];

class FakeEventSource {
  onopen: (() => void) | null = null;
  closed = false;
  url: string;
  private listeners = new Map<string, Array<(event: Event) => void>>();

  constructor(url: string) {
    this.url = url;
    latest = this;
    instances.push(this);
  }

  addEventListener(type: string, listener: (event: Event) => void) {
    const existing = this.listeners.get(type) ?? [];
    this.listeners.set(type, [...existing, listener]);
  }

  removeEventListener() {}

  close() {
    this.closed = true;
  }

  open() {
    this.onopen?.();
  }

  emitTransportError() {
    const event = new Event("error");
    for (const listener of this.listeners.get("error") ?? []) {
      listener(event);
    }
  }

  emit(type: string, payload: Record<string, unknown>, lastEventId?: string) {
    const event = new MessageEvent(type, {
      data: JSON.stringify(payload),
      lastEventId: lastEventId ?? "",
    });
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }
}

function progressEvent(overrides: Record<string, unknown> = {}) {
  return {
    event_type: "progress",
    session_id: "session-1",
    tool_run_id: "run-1",
    tool_name: "remove_background",
    progress: 45,
    status: "running",
    ...overrides,
  };
}

function terminalEvent(status: "succeeded" | "failed" | "cancelled") {
  const errorCode =
    status === "failed"
      ? "task.execution_failed"
      : status === "cancelled"
        ? "job.cancelled"
        : undefined;
  return {
    event_type:
      status === "succeeded" ? "step_completed" : status === "failed" ? "error" : "cancelled",
    session_id: "session-1",
    tool_run_id: "run-1",
    tool_name: "remove_background",
    progress: 100,
    status,
    error_code: errorCode,
  };
}

describe("useSSE terminal handling", () => {
  beforeEach(() => {
    latest = null;
    instances.length = 0;
    vi.stubGlobal("EventSource", FakeEventSource);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
  });

  it("deduplicates a replayed completion by run id and status", () => {
    const onStepCompleted = vi.fn();
    renderHook(() => useSSE({ sessionId: "session-1", onStepCompleted }));
    const source = latest;
    expect(source).not.toBeNull();

    act(() => source?.emit("step_completed", terminalEvent("succeeded")));
    act(() => source?.emit("step_completed", terminalEvent("succeeded")));

    expect(onStepCompleted).toHaveBeenCalledTimes(1);
  });

  it("deduplicates a replayed error by run id and status", () => {
    const onError = vi.fn();
    renderHook(() => useSSE({ sessionId: "session-1", onError }));
    const source = latest;

    act(() => source?.emit("error", terminalEvent("failed")));
    act(() => source?.emit("error", terminalEvent("failed")));

    expect(onError).toHaveBeenCalledTimes(1);
  });

  it("seeds an accepted 202 submission as queued before progress arrives", () => {
    const { result } = renderHook(() => useSSE({ sessionId: "session-1" }));

    act(() =>
      result.current.seedActiveTask({
        tool_run_id: "run-9",
        tool_name: "generate_image",
      }),
    );

    expect(result.current.activeTask?.status).toBe("queued");
    expect(result.current.activeTask?.progress).toBe(0);
    expect(result.current.activeTask?.tool_name).toBe("generate_image");

    act(() =>
      latest?.emit(
        "progress",
        progressEvent({ tool_run_id: "run-9", tool_name: "generate_image", progress: 30 }),
      ),
    );
    expect(result.current.activeTask?.status).toBe("running");
    expect(result.current.activeTask?.progress).toBe(30);
  });

  it("shows a run_queued event as the active queued task", () => {
    const { result } = renderHook(() => useSSE({ sessionId: "session-1" }));

    act(() =>
      latest?.emit(
        "run_queued",
        progressEvent({ status: "queued", progress: 0, tool_run_id: "run-queued" }),
      ),
    );

    expect(result.current.activeTask?.tool_run_id).toBe("run-queued");
    expect(result.current.activeTask?.status).toBe("queued");
  });

  it("clears the active task on cancellation", () => {
    const { result } = renderHook(() => useSSE({ sessionId: "session-1" }));
    const source = latest;

    act(() => source?.emit("progress", progressEvent()));
    expect(result.current.activeTask?.tool_run_id).toBe("run-1");

    act(() => source?.emit("cancelled", terminalEvent("cancelled")));
    expect(result.current.activeTask).toBeNull();
  });

  it("ignores a stale progress replay after the terminal event", () => {
    const { result } = renderHook(() => useSSE({ sessionId: "session-1" }));
    const source = latest;

    act(() => source?.emit("cancelled", terminalEvent("cancelled")));
    act(() => source?.emit("progress", progressEvent({ progress: 70 })));

    expect(result.current.activeTask).toBeNull();
  });

  it("dispatches agent_message events with revision_updated true and false", () => {
    const onAgentMessage = vi.fn();
    const onStepCompleted = vi.fn();
    const onError = vi.fn();
    const { result } = renderHook(() =>
      useSSE({ sessionId: "session-1", onAgentMessage, onStepCompleted, onError }),
    );
    const source = latest;

    const refinedPayload = {
      event_type: "agent_message",
      session_id: "session-1",
      revision_updated: true,
      message: {
        id: "msg-v1",
        session_id: "session-1",
        role: "verify",
        content: "Auto-refined text contrast.",
        plan_id: "plan-1",
        revision_id: "rev-2",
        meta: { verify_status: "refined", suggestions: ["Adjust brightness"] },
        created_at: "2026-01-01T00:00:02Z",
      },
    };

    const passedPayload = {
      event_type: "agent_message",
      session_id: "session-1",
      revision_updated: false,
      message: {
        id: "msg-v2",
        session_id: "session-1",
        role: "verify",
        content: "Visual check passed.",
        plan_id: "plan-2",
        revision_id: "rev-3",
        meta: { verify_status: "passed", suggestions: [] },
        created_at: "2026-01-01T00:00:03Z",
      },
    };

    act(() => source?.emit("agent_message", refinedPayload));
    act(() => source?.emit("agent_message", passedPayload));

    expect(onAgentMessage).toHaveBeenCalledTimes(2);
    expect(onAgentMessage).toHaveBeenNthCalledWith(1, refinedPayload);
    expect(onAgentMessage).toHaveBeenNthCalledWith(2, passedPayload);
    expect(onStepCompleted).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
    expect(result.current.activeTask).toBeNull();
  });

  it("dispatches revision_updated events to onRevisionUpdated", () => {
    const onRevisionUpdated = vi.fn();
    const onError = vi.fn();
    renderHook(() => useSSE({ sessionId: "session-1", onRevisionUpdated, onError }));
    const source = latest;

    const payload = {
      event_type: "revision_updated",
      session_id: "session-1",
      revision_id: "rev-9",
      revision_number: 9,
    };

    act(() => source?.emit("revision_updated", payload));

    expect(onRevisionUpdated).toHaveBeenCalledTimes(1);
    expect(onRevisionUpdated).toHaveBeenCalledWith(payload);
    expect(onError).not.toHaveBeenCalled();
  });

  it("dispatches agent_step events to onAgentStep", () => {
    const onAgentStep = vi.fn();
    const onStepCompleted = vi.fn();
    const onError = vi.fn();
    renderHook(() => useSSE({ sessionId: "session-1", onAgentStep, onStepCompleted, onError }));
    const source = latest;

    const stepPayload = {
      event_type: "agent_step",
      session_id: "session-1",
      turn_id: "msg-1",
      message_id: "msg-1",
      iteration: 1,
      tool: "adjust_color",
      status: "succeeded",
      revision_id: "rev-1",
      revision_number: 1,
      observation: "adjust_color: rev #1; exposure=+0.20",
    };

    act(() => source?.emit("agent_step", stepPayload));

    expect(onAgentStep).toHaveBeenCalledTimes(1);
    expect(onAgentStep).toHaveBeenCalledWith(stepPayload);
    expect(onStepCompleted).not.toHaveBeenCalled();
    expect(onError).not.toHaveBeenCalled();
  });

  it("keeps EventSource open when callback references change and invokes latest callback", () => {
    const firstCb = vi.fn();
    const secondCb = vi.fn();
    const { rerender } = renderHook(
      ({ cb }: { cb: (e: unknown) => void }) =>
        useSSE({ sessionId: "session-1", onRevisionUpdated: cb }),
      { initialProps: { cb: firstCb } },
    );

    expect(instances).toHaveLength(1);
    const initialSource = latest;

    rerender({ cb: secondCb });
    expect(instances).toHaveLength(1);
    expect(initialSource?.closed).toBe(false);

    const payload = {
      event_type: "revision_updated",
      session_id: "session-1",
      revision_id: "rev-2",
      revision_number: 2,
    };
    act(() => initialSource?.emit("revision_updated", payload));

    expect(firstCb).not.toHaveBeenCalled();
    expect(secondCb).toHaveBeenCalledTimes(1);
    expect(secondCb).toHaveBeenCalledWith(payload);
  });

  it("closes EventSource on transport error, applies full-jitter exponential backoff, and enters degraded mode after 10 retries", () => {
    vi.useFakeTimers();
    vi.spyOn(Math, "random").mockReturnValue(0.5);

    const { result } = renderHook(() => useSSE({ sessionId: "session-1" }));
    expect(instances).toHaveLength(1);
    expect(result.current.connectionState).toBe("connecting");

    // 10 reconnect attempts: delays = 0.5 * min(30000, 1000 * 2^attempt)
    const expectedDelays = [500, 1000, 2000, 4000, 8000, 15000, 15000, 15000, 15000, 15000];
    for (let i = 0; i < 10; i++) {
      const current = latest;
      expect(current).not.toBeNull();
      act(() => current?.emitTransportError());
      expect(current?.closed).toBe(true);
      expect(result.current.connectionState).toBe("reconnecting");

      const expectedDelay = expectedDelays[i] ?? 0;
      act(() => {
        vi.advanceTimersByTime(expectedDelay - 1);
      });
      expect(instances).toHaveLength(i + 1);

      act(() => {
        vi.advanceTimersByTime(1);
      });
      expect(instances).toHaveLength(i + 2);
    }

    // 11th failure (after 10 reconnect attempts) enters degraded mode
    const lastAttemptSource = latest;
    expect(lastAttemptSource).not.toBeNull();
    act(() => lastAttemptSource?.emitTransportError());
    expect(lastAttemptSource?.closed).toBe(true);
    expect(result.current.connectionState).toBe("degraded");

    act(() => {
      vi.advanceTimersByTime(60_000);
    });
    expect(instances).toHaveLength(11);

    // Manual retryConnection resets attempts and reconnects immediately
    act(() => result.current.retryConnection());
    expect(instances).toHaveLength(12);
    expect(result.current.connectionState).toBe("reconnecting");

    act(() => latest?.open());
    expect(result.current.connectionState).toBe("connected");
    expect(result.current.isConnected).toBe(true);
  });

  it("disconnects cleanly after 30s hidden and reconnects with last_event_id when visible", () => {
    vi.useFakeTimers();
    const onOpen = vi.fn();
    const { result } = renderHook(() => useSSE({ sessionId: "session-1", onOpen }));

    const firstSource = latest;
    expect(firstSource).not.toBeNull();
    act(() => firstSource?.open());
    expect(onOpen).toHaveBeenLastCalledWith({ isReconnect: false, hasLastEventId: false });

    act(() =>
      firstSource?.emit(
        "revision_updated",
        {
          event_type: "revision_updated",
          session_id: "session-1",
          revision_id: "rev-7",
          revision_number: 7,
        },
        "evt-42",
      ),
    );

    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "hidden",
    });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });

    // Still open before 30s
    act(() => {
      vi.advanceTimersByTime(29_999);
    });
    expect(firstSource?.closed).toBe(false);

    // Closed at 30s
    act(() => {
      vi.advanceTimersByTime(1);
    });
    expect(firstSource?.closed).toBe(true);
    expect(result.current.connectionState).toBe("idle");

    // Return visible -> reconnects with ?last_event_id=evt-42
    Object.defineProperty(document, "visibilityState", {
      configurable: true,
      value: "visible",
    });
    act(() => {
      document.dispatchEvent(new Event("visibilitychange"));
    });

    expect(instances).toHaveLength(2);
    expect(latest?.url).toBe("/api/sessions/session-1/events?last_event_id=evt-42");

    act(() => latest?.open());
    expect(result.current.connectionState).toBe("connected");
    expect(onOpen).toHaveBeenLastCalledWith({ isReconnect: true, hasLastEventId: true });
  });
});
