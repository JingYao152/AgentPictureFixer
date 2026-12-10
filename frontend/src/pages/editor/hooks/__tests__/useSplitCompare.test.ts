import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { createElement } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import { useViewportStore } from "../../../../stores/useViewportStore";
import { useSplitCompare } from "../useSplitCompare";

vi.mock("../../../../api/generated/sdk.gen", () => ({
  listSessionRevisionsApiSessionsSessionIdRevisionsGet: vi.fn(async () => ({
    data: [
      {
        id: "rev-0",
        revision_number: 0,
        action_summary: "Initial",
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: "rev-1",
        revision_number: 1,
        action_summary: "Edit",
        created_at: "2026-01-01T00:01:00Z",
      },
    ],
  })),
  getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet: vi.fn(async () => ({
    data: {
      revision: { id: "rev-0", revision_number: 0, action_summary: "Initial" },
      document: {
        schema_version: "1.0",
        canvas_width: 800,
        canvas_height: 600,
        active_layer_id: "l1",
        layers: [{ id: "l1", asset_id: "asset-0" }],
      },
      asset_metadata: [],
    },
  })),
  revertSessionRevisionApiSessionsSessionIdRevisionsRevisionIdRevertPost: vi.fn(async () => ({
    data: {
      id: "sess-1",
      current_revision_id: "rev-2",
      document: {
        schema_version: "1.0",
        canvas_width: 800,
        canvas_height: 600,
        active_layer_id: null,
        layers: [],
      },
    },
  })),
}));

function makeWrapper(client?: QueryClient) {
  const qc = client ?? new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client: qc }, children);
}

describe("useSplitCompare", () => {
  afterEach(() => {
    useViewportStore.setState({ isSplitView: false, isComparing: false, splitRatio: 0.5 });
  });

  it("loads revisions, opens split compare, remaps parent assets, and handles divider keyboard nav", async () => {
    const showNotice = vi.fn();
    const resetHistoryForBranchSwitch = vi.fn();
    const queryClient = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    const invalidateSpy = vi.spyOn(queryClient, "invalidateQueries");
    const { result } = renderHook(
      () =>
        useSplitCompare({
          sessionId: "sess-1",
          currentRevisionId: "rev-1",
          parentRevisionId: "rev-0",
          showNotice,
          resetHistoryForBranchSwitch,
        }),
      { wrapper: makeWrapper(queryClient) },
    );

    await waitFor(() => expect(result.current.originalRevisionId).toBe("rev-0"));
    expect(result.current.canOpenSplit).toBe(true);
    expect(result.current.splitOptions).toHaveLength(1);

    act(() => {
      result.current.handleToggleSplit();
    });

    await waitFor(() => expect(result.current.showsSplit).toBe(true));
    expect(result.current.parentAssetUrlMap["asset-0"]).toBe(
      "/api/sessions/sess-1/assets/asset-0?revision_id=rev-0",
    );

    act(() => {
      result.current.handleDividerKeyDown({
        key: "ArrowRight",
        shiftKey: true,
        preventDefault: vi.fn(),
      } as unknown as React.KeyboardEvent<HTMLElement>);
    });
    expect(useViewportStore.getState().splitRatio).toBeCloseTo(0.6, 5);

    act(() => {
      result.current.handleToggleSplit();
    });
    expect(useViewportStore.getState().isSplitView).toBe(false);

    act(() => {
      result.current.handleRevertRevision("rev-0");
    });
    await waitFor(() => expect(resetHistoryForBranchSwitch).toHaveBeenCalledTimes(1));
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["revision-tree", "sess-1"] });
    expect(invalidateSpy).toHaveBeenCalledWith({ queryKey: ["selection", "sess-1"] });
  });
});
