import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { createElement } from "react";
import { describe, expect, it, vi } from "vitest";
import { useEditorSelection } from "../useEditorSelection";

const mocks = vi.hoisted(() => ({
  commitMutate: vi.fn(async () => undefined),
  undoMutate: vi.fn(async () => undefined),
  redoMutate: vi.fn(async () => undefined),
  clearMutate: vi.fn(async () => undefined),
  segmentPoint: vi.fn(async () => ({ data: {} })),
}));

vi.mock("../../../../features/canvas/useSelection", () => ({
  useSelection: () => ({
    selection: { mask_asset_id: "mask-1", can_undo: true, can_redo: false, simulated: false },
    commit: { mutateAsync: mocks.commitMutate, isPending: false },
    undo: { mutateAsync: mocks.undoMutate, isPending: false },
    redo: { mutateAsync: mocks.redoMutate, isPending: false },
    clear: { mutateAsync: mocks.clearMutate, isPending: false },
  }),
}));

vi.mock("../../../../features/canvas/useSamHoverPreview", () => ({
  useSamHoverPreview: () => ({
    status: "idle",
    executionProvider: null,
    previewCanvas: null,
    previewRevision: 0,
    previewSize: null,
    predictHoverPoint: vi.fn(),
    clearPreview: vi.fn(),
  }),
}));

vi.mock("../../../../api/generated/sdk.gen", () => ({
  segmentPointApiSessionsSessionIdSegmentPointPost: mocks.segmentPoint,
}));

function makeWrapper() {
  const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
  return ({ children }: { children: ReactNode }) =>
    createElement(QueryClientProvider, { client }, children);
}

describe("useEditorSelection", () => {
  it("tracks selection toggle, AI tool handoff, and clear/undo actions", async () => {
    const showNotice = vi.fn();
    const { result } = renderHook(
      () =>
        useEditorSelection({
          sessionId: "sess-1",
          currentRevisionId: "rev-1",
          activeLayer: { id: "layer-1" } as never,
          isEditingPaused: false,
          showNotice,
        }),
      { wrapper: makeWrapper() },
    );

    expect(result.current.hasSelection).toBe(true);
    expect(result.current.includeSelection).toBe(true);

    act(() => {
      result.current.toggleIncludeSelection();
    });
    expect(result.current.includeSelection).toBe(false);

    act(() => {
      result.current.handleSelectionToolHandoff("erase_selection");
    });
    expect(result.current.inspectorTabRequest?.tab).toBe("ai");
    expect(result.current.focusedAiTool?.tool).toBe("erase_selection");

    await act(async () => {
      await result.current.handleUndoSelection();
      await result.current.handleClearCommittedSelection();
    });
    expect(mocks.undoMutate).toHaveBeenCalledTimes(1);
    expect(mocks.clearMutate).toHaveBeenCalledTimes(1);
  });

  it("aborts prior segmentPoint request on new click or unmount and ignores AbortError silently", async () => {
    const signals: AbortSignal[] = [];
    mocks.segmentPoint.mockImplementation(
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

    const showNotice = vi.fn();
    const { result, unmount } = renderHook(
      () =>
        useEditorSelection({
          sessionId: "sess-seg",
          currentRevisionId: "rev-1",
          activeLayer: { id: "layer-1", transform: { x: 0, y: 0 } } as never,
          isEditingPaused: false,
          showNotice,
        }),
      { wrapper: makeWrapper() },
    );

    let first!: Promise<void>;
    let second!: Promise<void>;
    await act(async () => {
      first = result.current.handleSelectionPointClick({ x: 10, y: 20 });
      await Promise.resolve();
    });
    expect(signals).toHaveLength(1);
    expect(signals[0]?.aborted).toBe(false);

    // Second click aborts first request without error toast
    await act(async () => {
      second = result.current.handleSelectionPointClick({ x: 30, y: 40 });
      await Promise.resolve();
    });
    expect(signals[0]?.aborted).toBe(true);
    expect(signals).toHaveLength(2);
    expect(signals[1]?.aborted).toBe(false);

    await act(async () => {
      await first;
    });
    expect(showNotice).not.toHaveBeenCalled();

    // Unmount aborts active request silently
    unmount();
    expect(signals[1]?.aborted).toBe(true);
    await act(async () => {
      await second;
    });
    expect(showNotice).not.toHaveBeenCalled();
  });
});
