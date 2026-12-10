import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import {
  SESSION_INVALIDATION_DEBOUNCE_MS,
  cancelPendingSessionInvalidation,
  invalidateSessionQueries,
} from "../../helpers/agentSseEvents";
import { useEditorAgentSession } from "../useEditorAgentSession";

const mocks = vi.hoisted(() => ({
  createTurn: vi.fn(
    async (_opts?: { signal?: AbortSignal }): Promise<unknown> => ({
      data: {
        user_message: { id: "m1", role: "user", content: "hi" },
        assistant_message: { id: "m2", role: "assistant", content: "ok" },
        plan: null,
      },
    }),
  ),
  sseCallbacks: {} as Record<string, (...args: unknown[]) => void>,
}));

vi.mock("../../../../features/agent-bar/useSSE", () => ({
  useSSE: (opts: Record<string, (...args: unknown[]) => void>) => {
    mocks.sseCallbacks = opts;
    return {
      activeTask: null,
      isConnected: true,
      connectionState: "connected" as const,
      retryConnection: vi.fn(),
      settleTask: vi.fn(),
      seedActiveTask: vi.fn(),
    };
  },
}));

vi.mock("../../../../api/generated/sdk.gen", () => ({
  listAgentMessagesApiSessionsSessionIdAgentMessagesGet: vi.fn(async () => ({ data: [] })),
  listPlansApiSessionsSessionIdPlansGet: vi.fn(async () => ({ data: [] })),
  createAgentTurnApiSessionsSessionIdAgentTurnsPost: mocks.createTurn,
  confirmPlanApiSessionsSessionIdPlansPlanIdConfirmPost: vi.fn(async () => ({ data: {} })),
  cancelPlanApiSessionsSessionIdPlansPlanIdCancelPost: vi.fn(async () => ({ data: {} })),
  retryPlanApiSessionsSessionIdPlansPlanIdRetryPost: vi.fn(async () => ({ data: {} })),
  cancelToolRunApiToolRunsRunIdCancelPost: vi.fn(async () => ({ data: { status: "cancelled" } })),
}));

function makeWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children);
}

describe("useEditorAgentSession", () => {
  afterEach(() => {
    cancelPendingSessionInvalidation();
    vi.useRealTimers();
  });
  it("submits agent turns and routes revision_conflict produced_asset_ids to recovery callback", async () => {
    const showNotice = vi.fn();
    const setRecoverableAssetIds = vi.fn();
    const onCandidatesProduced = vi.fn();

    const { result } = renderHook(
      () =>
        useEditorAgentSession({
          sessionId: "sess-1",
          hasSelection: true,
          includeSelection: true,
          isEditingPaused: false,
          showNotice,
          setRecoverableAssetIds,
          onCandidatesProduced,
        }),
      { wrapper: makeWrapper() },
    );

    let ok = false;
    await act(async () => {
      ok = await result.current.handleGenerate("Brighten background");
    });
    expect(ok).toBe(true);
    expect(mocks.createTurn).toHaveBeenCalledTimes(1);

    act(() => {
      mocks.sseCallbacks.onError?.({
        error_code: "job.revision_conflict",
        params: { produced_asset_ids: ["asset-rec-1"] },
      });
    });
    expect(setRecoverableAssetIds).toHaveBeenCalledWith(["asset-rec-1"]);
    expect(showNotice).toHaveBeenCalledWith(expect.any(String), "error");
  });

  it("aborts prior AbortController on re-run, sessionId change, and unmount", async () => {
    const signals: AbortSignal[] = [];
    mocks.createTurn.mockImplementation(
      (opts?: { signal?: AbortSignal }) =>
        new Promise((_resolve, reject) => {
          if (opts?.signal) {
            signals.push(opts.signal);
            opts.signal.addEventListener("abort", () => {
              reject(new DOMException("Aborted", "AbortError"));
            });
          }
        }),
    );

    const baseProps = {
      hasSelection: false,
      includeSelection: false,
      isEditingPaused: false,
      showNotice: vi.fn(),
      setRecoverableAssetIds: vi.fn(),
      onCandidatesProduced: vi.fn(),
    };

    const { result, rerender, unmount } = renderHook(
      ({ sessionId }: { sessionId: string }) => useEditorAgentSession({ sessionId, ...baseProps }),
      { initialProps: { sessionId: "sess-a" }, wrapper: makeWrapper() },
    );

    let firstPromise!: Promise<boolean>;
    let secondPromise!: Promise<boolean>;
    await act(async () => {
      firstPromise = result.current.handleGenerate("Turn 1");
      await Promise.resolve();
    });
    expect(signals).toHaveLength(1);
    expect(signals[0]?.aborted).toBe(false);

    // Re-run aborts first turn
    await act(async () => {
      secondPromise = result.current.handleGenerate("Turn 2");
      await Promise.resolve();
    });
    expect(signals[0]?.aborted).toBe(true);
    expect(signals).toHaveLength(2);
    expect(signals[1]?.aborted).toBe(false);
    await act(async () => {
      await firstPromise;
    });

    // Switching sessionId aborts second turn
    rerender({ sessionId: "sess-b" });
    expect(signals[1]?.aborted).toBe(true);
    await act(async () => {
      await secondPromise;
    });

    // Unmounting aborts active turn
    let thirdPromise!: Promise<boolean>;
    await act(async () => {
      thirdPromise = result.current.handleGenerate("Turn 3");
      await Promise.resolve();
    });
    expect(signals).toHaveLength(3);
    expect(signals[2]?.aborted).toBe(false);
    unmount();
    expect(signals[2]?.aborted).toBe(true);
    await act(async () => {
      await thirdPromise;
    });
  });

  it("skips unconditional query invalidation on initial SSE open and invalidates only on reconnect without lastEventId", () => {
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children);

    renderHook(
      () =>
        useEditorAgentSession({
          sessionId: "sess-open",
          hasSelection: false,
          includeSelection: false,
          isEditingPaused: false,
          showNotice: vi.fn(),
          setRecoverableAssetIds: vi.fn(),
          onCandidatesProduced: vi.fn(),
        }),
      { wrapper },
    );

    // Initial open should NOT trigger invalidation burst
    act(() => {
      mocks.sseCallbacks.onOpen?.({ isReconnect: false, hasLastEventId: false });
    });
    expect(invalidateSpy).not.toHaveBeenCalled();

    // Reconnect WITH lastEventId should also skip unconditional burst
    act(() => {
      mocks.sseCallbacks.onOpen?.({ isReconnect: true, hasLastEventId: true });
    });
    expect(invalidateSpy).not.toHaveBeenCalled();

    // Reconnect WITHOUT lastEventId should trigger calibration invalidation
    act(() => {
      mocks.sseCallbacks.onOpen?.({ isReconnect: true, hasLastEventId: false });
    });
    expect(invalidateSpy).toHaveBeenCalled();
  });

  it("coalesces rapid invalidateSessionQueries calls per sessionId within 200ms", () => {
    vi.useFakeTimers();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");

    invalidateSessionQueries(client, "sess-burst");
    invalidateSessionQueries(client, "sess-burst");
    invalidateSessionQueries(client, "sess-burst");
    invalidateSessionQueries(client, "sess-burst");

    expect(invalidateSpy).not.toHaveBeenCalled();
    vi.advanceTimersByTime(SESSION_INVALIDATION_DEBOUNCE_MS - 1);
    expect(invalidateSpy).not.toHaveBeenCalled();

    vi.advanceTimersByTime(1);
    expect(invalidateSpy).toHaveBeenCalledTimes(3);
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["session", "sess-burst"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["revisions", "sess-burst"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["revision-tree", "sess-burst"] });
  });

  it("does not redundantly invalidate agent-messages after setQueryData in onAgentMessage", () => {
    vi.useFakeTimers();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children);

    renderHook(
      () =>
        useEditorAgentSession({
          sessionId: "sess-msg",
          hasSelection: false,
          includeSelection: false,
          isEditingPaused: false,
          showNotice: vi.fn(),
          setRecoverableAssetIds: vi.fn(),
          onCandidatesProduced: vi.fn(),
        }),
      { wrapper },
    );

    act(() => {
      mocks.sseCallbacks.onAgentMessage?.({
        message: { id: "m-new", role: "assistant", content: "Done" },
        revision_updated: false,
      });
    });

    const cached = client.getQueryData<Array<{ id: string }>>(["agent-messages", "sess-msg"]);
    expect(cached?.some((m) => m.id === "m-new")).toBe(true);
    expect(invalidateSpy).not.toHaveBeenCalledWith({ queryKey: ["agent-messages", "sess-msg"] });
    expect(invalidateSpy).not.toHaveBeenCalledWith({ queryKey: ["plans", "sess-msg"] });

    act(() => {
      mocks.sseCallbacks.onAgentMessage?.({
        message: { id: "m-plan", role: "assistant", content: "Plan created", plan_id: "plan-1" },
        revision_updated: false,
      });
    });

    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["plans", "sess-msg"] });
    expect(invalidateSpy).not.toHaveBeenCalledWith({ queryKey: ["agent-messages", "sess-msg"] });
  });

  it("skips session invalidation in onRevisionUpdated when revision matches local lastSavedRevisionId", () => {
    vi.useFakeTimers();
    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(client, "invalidateQueries");
    const wrapper = ({ children }: { children: ReactNode }) =>
      createElement(QueryClientProvider, { client }, children);

    renderHook(
      () =>
        useEditorAgentSession({
          sessionId: "sess-rev",
          hasSelection: false,
          includeSelection: false,
          isEditingPaused: false,
          showNotice: vi.fn(),
          setRecoverableAssetIds: vi.fn(),
          onCandidatesProduced: vi.fn(),
          getLastSavedRevisionId: () => "rev-local-1",
        }),
      { wrapper },
    );

    // Local self-save echo: should skip invalidation
    act(() => {
      mocks.sseCallbacks.onRevisionUpdated?.({ revision_id: "rev-local-1" });
      vi.advanceTimersByTime(SESSION_INVALIDATION_DEBOUNCE_MS + 10);
    });
    expect(invalidateSpy).not.toHaveBeenCalled();

    // Remote revision update: should trigger coalesced invalidation
    act(() => {
      mocks.sseCallbacks.onRevisionUpdated?.({ revision_id: "rev-remote-2" });
      vi.advanceTimersByTime(SESSION_INVALIDATION_DEBOUNCE_MS);
    });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["session", "sess-rev"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["revisions", "sess-rev"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["revision-tree", "sess-rev"] });
  });
});
