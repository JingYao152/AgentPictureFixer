import { act, renderHook, waitFor } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LayerDocument } from "../../../api/generated/types.gen";
import { resolveCompareDocument, useDocumentHistory } from "../useDocumentHistory";

const { updateSessionMock } = vi.hoisted(() => ({ updateSessionMock: vi.fn() }));

vi.mock("../../../api/generated/sdk.gen", () => ({
  updateSessionApiSessionsSessionIdPatch: updateSessionMock,
}));

beforeEach(() => {
  updateSessionMock.mockReset();
  updateSessionMock.mockResolvedValue({ data: { id: "session_1" } });
});

const makeDoc = (x: number, exposure: number): LayerDocument => ({
  schema_version: "1.0",
  canvas_width: 1000,
  canvas_height: 800,
  active_layer_id: "layer_1",
  layers: [
    {
      id: "layer_1",
      name: "Base",
      kind: "raster",
      transform: { x, y: 0, scale_x: 1, scale_y: 1, rotation: 0, flip_x: false, flip_y: false },
      adjustments: { exposure },
    },
  ],
});

describe("useDocumentHistory", () => {
  it("records one history entry per preview commit", () => {
    const initial = makeDoc(0, 0);
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: initial }));

    for (const exposure of [0.1, 0.2, 0.3, 0.62]) {
      act(() => result.current.previewColor("layer_1", { exposure }));
    }
    expect(result.current.canUndo).toBe(false);
    expect(result.current.document.layers?.[0]?.adjustments?.exposure).toBe(0.62);

    act(() => result.current.commitPreview());
    expect(result.current.canUndo).toBe(true);

    act(() => result.current.undo());
    expect(result.current.document.layers?.[0]?.adjustments?.exposure).toBe(0);
    expect(result.current.canUndo).toBe(false);
  });

  it("discards preview without touching history", () => {
    const initial = makeDoc(0, 0);
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: initial }));

    act(() => result.current.previewColor("layer_1", { exposure: 0.5 }));
    act(() => result.current.discardPreview());

    expect(result.current.document.layers?.[0]?.adjustments?.exposure).toBe(0);
    expect(result.current.canUndo).toBe(false);
  });

  it("crop shrinks the canvas and re-origins layers as one undoable entry", () => {
    const initial = makeDoc(120, 0);
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: initial }));

    act(() => result.current.cropCanvas({ x: 100, y: 50, width: 400, height: 300 }));

    expect(result.current.document.canvas_width).toBe(400);
    expect(result.current.document.canvas_height).toBe(300);
    expect(result.current.document.layers?.[0]?.transform?.x).toBe(20);
    expect(result.current.document.layers?.[0]?.transform?.y).toBe(-50);

    act(() => result.current.undo());
    expect(result.current.document.canvas_width).toBe(1000);
    expect(result.current.document.layers?.[0]?.transform?.x).toBe(120);
    expect(result.current.document.layers?.[0]?.transform?.y).toBe(0);
  });

  it("rejects a degenerate crop", () => {
    const initial = makeDoc(0, 0);
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: initial }));

    act(() => result.current.cropCanvas({ x: 0, y: 0, width: 0.4, height: 10 }));

    expect(result.current.document.canvas_width).toBe(1000);
    expect(result.current.canUndo).toBe(false);
  });
  it("commits a transform gesture as one undoable entry", () => {
    const initial = makeDoc(0, 0);
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: initial }));

    act(() =>
      result.current.updateLayerTransform("layer_1", {
        x: 40,
        y: 20,
        scale_x: 2,
        scale_y: 1.5,
        rotation: 15,
      }),
    );

    const committed = result.current.document.layers?.[0]?.transform;
    expect(committed?.x).toBe(40);
    expect(committed?.scale_x).toBe(2);
    expect(committed?.rotation).toBe(15);

    act(() => result.current.undo());
    const restored = result.current.document.layers?.[0]?.transform;
    expect(restored?.x).toBe(0);
    expect(restored?.scale_x).toBe(1);
    expect(restored?.rotation).toBe(0);
  });

  it("compare swaps to revision 0 without touching history", () => {
    const original: LayerDocument = {
      ...makeDoc(0, 0),
      layers: [
        ...(makeDoc(0, 0).layers || []),
        {
          id: "layer_text",
          name: "Original Text",
          kind: "text",
          role: "text",
          text_content: "Original",
          z_index: 1,
        },
      ],
    };
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: original }));

    act(() => result.current.updateLayerTransform("layer_1", { x: 80, scale_x: 3 }));

    const comparing = resolveCompareDocument(result.current.document, original, true);
    expect(comparing.layers?.[0]?.transform?.x).toBe(0);
    expect(comparing.layers?.some((layer) => layer.id === "layer_text")).toBe(true);

    const released = resolveCompareDocument(result.current.document, original, false);
    expect(released).toBe(result.current.document);
    expect(result.current.document.layers?.[0]?.transform?.x).toBe(80);
    expect(result.current.canUndo).toBe(true);
  });

  it("creates a text layer preview without a history entry", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    let layerId = "";
    act(() => {
      layerId = result.current.addTextLayer({
        x: 40,
        y: 60,
        name: "Text Layer",
        text: "Hello",
      });
    });

    const layer = result.current.document.layers?.find((item) => item.id === layerId);
    expect(layer?.kind).toBe("text");
    expect(layer?.role).toBe("text");
    expect(layer?.transform?.x).toBe(40);
    expect(layer?.transform?.y).toBe(60);
    expect(result.current.canUndo).toBe(false);

    act(() => result.current.commitPreview());
    expect(result.current.canUndo).toBe(true);
  });

  it("undo removes a newly committed text layer", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    let layerId = "";
    act(() => {
      layerId = result.current.addTextLayer({ x: 0, y: 0, name: "Text", text: "Hello" });
    });
    act(() => result.current.commitPreview());
    expect(result.current.document.layers?.some((layer) => layer.id === layerId)).toBe(true);

    act(() => result.current.undo());

    expect(result.current.document.layers?.some((layer) => layer.id === layerId)).toBe(false);
  });

  it("preview text updates stay out of history until committed", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    let layerId = "";
    act(() => {
      layerId = result.current.addTextLayer({ x: 0, y: 0, name: "Text" });
    });
    act(() => result.current.updateTextLayer(layerId, { text_content: "Draft" }, true));

    expect(result.current.document.layers?.at(-1)?.text_content).toBe("Draft");
    expect(result.current.canUndo).toBe(false);

    act(() => result.current.commitPreview());
    expect(result.current.canUndo).toBe(true);
  });

  it("undo_text_edit restores the previous content", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    let layerId = "";
    act(() => {
      layerId = result.current.addTextLayer({ x: 0, y: 0, name: "Text", text: "Hello" });
    });
    act(() => result.current.commitPreview());
    act(() => result.current.updateTextLayer(layerId, { text_content: "Edited" }));

    expect(
      result.current.document.layers?.find((layer) => layer.id === layerId)?.text_content,
    ).toBe("Edited");

    act(() => result.current.undo());

    expect(
      result.current.document.layers?.find((layer) => layer.id === layerId)?.text_content,
    ).toBe("Hello");
  });

  it("empty_text_layer_removed drops a blank layer as one entry", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    let layerId = "";
    act(() => {
      layerId = result.current.addTextLayer({ x: 0, y: 0, name: "Text", text: "Hello" });
    });
    act(() => result.current.commitPreview());
    act(() => result.current.updateTextLayer(layerId, { text_content: "" }));

    let removed = false;
    act(() => {
      removed = result.current.removeEmptyTextLayer(layerId);
    });
    expect(removed).toBe(true);

    act(() => result.current.commitPreview());

    expect(result.current.document.layers?.some((layer) => layer.id === layerId)).toBe(false);
    expect(result.current.document.active_layer_id).not.toBe(layerId);
  });

  it("does not remove a text layer that still has content", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    let layerId = "";
    act(() => {
      layerId = result.current.addTextLayer({ x: 0, y: 0, name: "Text", text: "Keep" });
    });
    act(() => result.current.commitPreview());

    let removed = true;
    act(() => {
      removed = result.current.removeEmptyTextLayer(layerId);
    });

    expect(removed).toBe(false);
    expect(result.current.document.layers?.some((layer) => layer.id === layerId)).toBe(true);
  });

  it("text_edit_persists through the debounced session save", async () => {
    const { result } = renderHook(() =>
      useDocumentHistory({
        initialDocument: makeDoc(0, 0),
        sessionId: "session_1",
        debounceMs: 0,
      }),
    );

    act(() => {
      result.current.addTextLayer({ x: 10, y: 20, name: "Text", text: "Hi" });
      result.current.commitPreview();
    });

    await waitFor(() => expect(updateSessionMock).toHaveBeenCalled());
    const lastCall = updateSessionMock.mock.calls.at(-1)?.[0] as {
      body: { document: LayerDocument };
    };
    expect(lastCall.body.document.layers?.some((layer) => layer.kind === "text")).toBe(true);
    expect(lastCall.body.document.layers?.at(-1)?.text_content).toBe("Hi");
  });

  it("sets blend mode and layer mask as undoable entries", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    act(() => result.current.setLayerBlendMode("layer_1", "multiply"));
    expect(result.current.document.layers?.[0]?.blend_mode).toBe("multiply");
    expect(result.current.canUndo).toBe(true);

    act(() => result.current.setLayerMask("layer_1", "mask_1", true));
    expect(result.current.document.layers?.[0]?.mask_asset_id).toBe("mask_1");
    expect(result.current.document.layers?.[0]?.mask_inverted).toBe(true);

    act(() => result.current.setLayerMask("layer_1", null));
    expect(result.current.document.layers?.[0]?.mask_asset_id).toBeNull();
    expect(result.current.document.layers?.[0]?.mask_inverted).toBe(false);

    act(() => result.current.undo());
    expect(result.current.document.layers?.[0]?.mask_asset_id).toBe("mask_1");
  });

  it("adds an imported raster layer centered on the canvas", () => {
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: makeDoc(0, 0) }));

    let layerId = "";
    act(() => {
      layerId = result.current.addRasterLayer({
        assetId: "asset_9",
        name: "photo.png",
        assetWidth: 400,
        assetHeight: 300,
      });
    });

    const layer = result.current.document.layers?.find((item) => item.id === layerId);
    expect(layer?.kind).toBe("raster");
    expect(layer?.asset_id).toBe("asset_9");
    expect(layer?.transform?.x).toBe(300);
    expect(layer?.transform?.y).toBe(250);
    expect(layer?.z_index).toBe(1);
    expect(result.current.document.active_layer_id).toBe(layerId);
    expect(result.current.canUndo).toBe(true);

    act(() => result.current.undo());
    expect(result.current.document.layers?.some((item) => item.id === layerId)).toBe(false);
  });

  it("adopts a new server revision when there are no local edits", () => {
    const initial = makeDoc(0, 0);
    const remote = makeDoc(50, 0.5);
    const { result, rerender } = renderHook(
      (props: { serverRevisionId: string; serverDocument: LayerDocument }) =>
        useDocumentHistory({
          initialDocument: initial,
          serverRevisionId: props.serverRevisionId,
          serverDocument: props.serverDocument,
        }),
      { initialProps: { serverRevisionId: "rev_0", serverDocument: initial } },
    );

    expect(result.current.canUndo).toBe(false);

    rerender({ serverRevisionId: "rev_1", serverDocument: remote });

    expect(result.current.document.layers?.[0]?.transform?.x).toBe(50);
    expect(result.current.document.layers?.[0]?.adjustments?.exposure).toBe(0.5);
    expect(result.current.canUndo).toBe(false);
  });

  it("keeps local edits and reports a conflict when the server advances", () => {
    const initial = makeDoc(0, 0);
    const remote = makeDoc(50, 0.5);
    const { result, rerender } = renderHook(
      (props: { serverRevisionId: string; serverDocument: LayerDocument }) =>
        useDocumentHistory({
          initialDocument: initial,
          serverRevisionId: props.serverRevisionId,
          serverDocument: props.serverDocument,
        }),
      { initialProps: { serverRevisionId: "rev_0", serverDocument: initial } },
    );

    act(() => result.current.updateLayerTransform("layer_1", { x: 25 }));
    rerender({ serverRevisionId: "rev_1", serverDocument: remote });

    expect(result.current.revisionConflict).not.toBeNull();
    expect(result.current.document.layers?.[0]?.transform?.x).toBe(25);

    act(() => result.current.resolveRevisionConflict("load"));

    expect(result.current.revisionConflict).toBeNull();
    expect(result.current.document.layers?.[0]?.transform?.x).toBe(50);
  });

  it("persists only committed states, never slider previews", async () => {
    const { result } = renderHook(() =>
      useDocumentHistory({
        initialDocument: makeDoc(0, 0),
        sessionId: "session_1",
        debounceMs: 0,
      }),
    );

    act(() => result.current.previewColor("layer_1", { exposure: 0.7 }));
    await new Promise((resolve) => setTimeout(resolve, 20));
    expect(updateSessionMock).not.toHaveBeenCalled();

    act(() => result.current.commitPreview());

    await waitFor(() => expect(updateSessionMock).toHaveBeenCalledTimes(1));
    const lastCall = updateSessionMock.mock.calls.at(-1)?.[0] as {
      body: { document: LayerDocument };
    };
    expect(lastCall.body.document.layers?.[0]?.adjustments?.exposure).toBe(0.7);
  });

  it("coalesces edits into one trailing save with the returned base revision", async () => {
    let resolveFirst: ((value: unknown) => void) | undefined;
    updateSessionMock.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveFirst = resolve;
        }),
    );
    const { result } = renderHook(() =>
      useDocumentHistory({
        initialDocument: makeDoc(0, 0),
        sessionId: "session_1",
        debounceMs: 0,
      }),
    );

    act(() => result.current.setLayerOpacity("layer_1", 0.5));
    await waitFor(() => expect(updateSessionMock).toHaveBeenCalledTimes(1));

    act(() => result.current.setLayerOpacity("layer_1", 0.4));
    act(() => result.current.setLayerOpacity("layer_1", 0.3));
    expect(updateSessionMock).toHaveBeenCalledTimes(1);

    await act(async () => {
      resolveFirst?.({ data: { id: "session_1", current_revision_id: "rev_1" } });
      await Promise.resolve();
      await Promise.resolve();
    });

    await waitFor(() => expect(updateSessionMock).toHaveBeenCalledTimes(2));
    const secondCall = updateSessionMock.mock.calls[1]?.[0] as {
      body: { base_revision_id?: string; document: LayerDocument };
    };
    expect(secondCall.body.base_revision_id).toBe("rev_1");
    expect(secondCall.body.document.layers?.[0]?.opacity).toBe(0.3);
    expect(result.current.revisionConflict).toBeNull();
  });

  it("ignores its own announcement arriving before the save response", async () => {
    let resolveSave: ((value: unknown) => void) | undefined;
    updateSessionMock.mockImplementationOnce(
      () =>
        new Promise((resolve) => {
          resolveSave = resolve;
        }),
    );
    const initial = makeDoc(0, 0);
    const saved = makeDoc(0, 0);
    if (saved.layers?.[0]) saved.layers[0].opacity = 0.5;
    const { result, rerender } = renderHook(
      (props: { revision: string; document: LayerDocument }) =>
        useDocumentHistory({
          initialDocument: initial,
          sessionId: "session_1",
          debounceMs: 0,
          serverRevisionId: props.revision,
          serverDocument: props.document,
        }),
      { initialProps: { revision: "rev_0", document: initial } },
    );

    act(() => result.current.setLayerOpacity("layer_1", 0.5));
    await waitFor(() => expect(updateSessionMock).toHaveBeenCalledTimes(1));

    rerender({ revision: "rev_1", document: saved });
    expect(result.current.revisionConflict).toBeNull();

    await act(async () => {
      resolveSave?.({ data: { id: "session_1", current_revision_id: "rev_1" } });
      await Promise.resolve();
      await Promise.resolve();
    });

    await waitFor(() => expect(result.current.revisionConflict).toBeNull());
    expect(result.current.document.layers?.[0]?.opacity).toBe(0.5);
  });

  it("silently retries a conflict caused by its own previous save", async () => {
    updateSessionMock
      .mockResolvedValueOnce({
        data: { id: "session_1", current_revision_id: "rev_1" },
      })
      .mockResolvedValueOnce({
        error: {
          error_code: "session.revision_conflict",
          params: { current_revision_id: "rev_1" },
        },
      })
      .mockResolvedValueOnce({
        data: { id: "session_1", current_revision_id: "rev_2" },
      });
    const onPersistError = vi.fn();
    const { result } = renderHook(() =>
      useDocumentHistory({
        initialDocument: makeDoc(0, 0),
        sessionId: "session_1",
        debounceMs: 0,
        onPersistError,
      }),
    );

    act(() => result.current.setLayerOpacity("layer_1", 0.5));
    await waitFor(() => expect(updateSessionMock).toHaveBeenCalledTimes(1));

    act(() => result.current.setLayerOpacity("layer_1", 0.2));

    await waitFor(() => expect(updateSessionMock).toHaveBeenCalledTimes(3));
    expect(onPersistError).not.toHaveBeenCalled();
    const retryCall = updateSessionMock.mock.calls[2]?.[0] as {
      body: { base_revision_id?: string };
    };
    expect(retryCall.body.base_revision_id).toBe("rev_1");
  });

  it("surfaces a conflict when the server revision is not its own last save", async () => {
    updateSessionMock.mockResolvedValueOnce({
      error: {
        error_code: "session.revision_conflict",
        params: { current_revision_id: "rev_9" },
      },
    });
    const onPersistError = vi.fn();
    const { result } = renderHook(() =>
      useDocumentHistory({
        initialDocument: makeDoc(0, 0),
        sessionId: "session_1",
        debounceMs: 0,
        serverRevisionId: "rev_0",
        onPersistError,
      }),
    );

    act(() => result.current.setLayerOpacity("layer_1", 0.5));

    await waitFor(() => expect(onPersistError).toHaveBeenCalledTimes(1));
    expect(updateSessionMock).toHaveBeenCalledTimes(1);
    expect(result.current.revisionConflict).toBeNull();
  });

  it("overwrites the remote revision only after explicit resolution", async () => {
    const initial = makeDoc(0, 0);
    const remote = makeDoc(50, 0.5);
    const { result, rerender } = renderHook(
      (props: { serverRevisionId: string; serverDocument: LayerDocument }) =>
        useDocumentHistory({
          initialDocument: initial,
          sessionId: "session_1",
          debounceMs: 0,
          serverRevisionId: props.serverRevisionId,
          serverDocument: props.serverDocument,
        }),
      { initialProps: { serverRevisionId: "rev_0", serverDocument: initial } },
    );

    act(() => result.current.updateLayerTransform("layer_1", { x: 25 }));
    rerender({ serverRevisionId: "rev_1", serverDocument: remote });

    expect(updateSessionMock).not.toHaveBeenCalled();

    act(() => result.current.resolveRevisionConflict("overwrite"));

    await waitFor(() => expect(updateSessionMock).toHaveBeenCalled());
    const lastCall = updateSessionMock.mock.calls.at(-1)?.[0] as {
      body: { base_revision_id?: string; document: LayerDocument };
    };
    expect(lastCall.body.base_revision_id).toBe("rev_1");
    expect(lastCall.body.document.layers?.[0]?.transform?.x).toBe(25);
  });
});

describe("useDocumentHistory style presets", () => {
  it("applies a partial preset as one undoable entry and keeps refinements", () => {
    const initial = makeDoc(0, 0);
    if (initial.layers?.[0]) {
      initial.layers[0].adjustments = { contrast: 0.5 };
    }
    const { result } = renderHook(() => useDocumentHistory({ initialDocument: initial }));

    act(() => {
      result.current.previewColor("layer_1", {
        temperature: -0.15,
        saturation: -0.1,
        exposure: 0.1,
        highlights: 0.2,
        shadows: 0.15,
      });
      result.current.commitPreview();
    });

    let adjustments = result.current.document.layers?.[0]?.adjustments;
    expect(adjustments?.contrast).toBe(0.5);
    expect(adjustments?.temperature).toBe(-0.15);
    expect(adjustments?.shadows).toBe(0.15);
    expect(result.current.canUndo).toBe(true);

    // A later slider edit keeps the other preset values.
    act(() => {
      result.current.previewColor("layer_1", {
        ...(result.current.document.layers?.[0]?.adjustments ?? {}),
        exposure: 0.4,
      });
      result.current.commitPreview();
    });

    adjustments = result.current.document.layers?.[0]?.adjustments;
    expect(adjustments?.exposure).toBe(0.4);
    expect(adjustments?.temperature).toBe(-0.15);
    expect(adjustments?.contrast).toBe(0.5);

    // Undo the slider edit, then the preset application.
    act(() => result.current.undo());
    adjustments = result.current.document.layers?.[0]?.adjustments;
    expect(adjustments?.exposure).toBe(0.1);
    expect(adjustments?.temperature).toBe(-0.15);

    act(() => result.current.undo());
    adjustments = result.current.document.layers?.[0]?.adjustments;
    expect(adjustments?.contrast).toBe(0.5);
    expect(adjustments?.temperature).toBeUndefined();
    expect(result.current.canUndo).toBe(false);
  });

  it("resets local undo/redo stack on branch switch so prior-branch edits cannot be undone", () => {
    const mainDoc = makeDoc(0, 0);
    const warmDoc: LayerDocument = {
      ...makeDoc(0, 0),
      canvas_width: 900,
    };
    const { result } = renderHook(() =>
      useDocumentHistory({
        initialDocument: mainDoc,
        sessionId: "sess-1",
        serverRevisionId: "rev-1",
      }),
    );

    act(() => {
      result.current.adjustColor("layer_1", { exposure: 0.3 });
    });
    expect(result.current.canUndo).toBe(true);

    act(() => {
      result.current.resetHistoryForBranchSwitch(warmDoc, "rev-5");
    });

    expect(result.current.document.canvas_width).toBe(900);
    expect(result.current.canUndo).toBe(false);
    expect(result.current.canRedo).toBe(false);

    // Pressing undo must NOT replay main branch document
    act(() => result.current.undo());
    expect(result.current.document.canvas_width).toBe(900);
  });

  it("isolates superseded prior-branch 409 errors and still persists immediate new-branch edits", async () => {
    vi.useFakeTimers();
    try {
      let resolveOldPatch!: (val: unknown) => void;
      updateSessionMock
        .mockImplementationOnce(
          () =>
            new Promise((resolve) => {
              resolveOldPatch = resolve;
            }),
        )
        .mockResolvedValueOnce({
          data: { current_revision_id: "rev-6" },
        });

      const onPersistError = vi.fn();
      const { result } = renderHook(() =>
        useDocumentHistory({
          initialDocument: makeDoc(0, 0),
          sessionId: "sess-branch",
          debounceMs: 50,
          serverRevisionId: "rev-1",
          onPersistError,
        }),
      );

      // Edit on branch A and trigger in-flight PATCH
      act(() => {
        result.current.adjustColor("layer_1", { exposure: 0.2 });
      });
      await act(async () => {
        vi.advanceTimersByTime(60);
      });
      expect(updateSessionMock).toHaveBeenCalledTimes(1);
      expect(result.current.isPersisting).toBe(true);

      // Switch to branch B while branch A PATCH is still in flight
      const branchBDoc: LayerDocument = { ...makeDoc(0, 0), canvas_width: 900 };
      act(() => {
        result.current.resetHistoryForBranchSwitch(branchBDoc, "rev-5");
      });
      expect(result.current.isPersisting).toBe(false);

      // Immediately edit on branch B BEFORE branch A's PATCH settles
      act(() => {
        result.current.adjustColor("layer_1", { contrast: 0.3 });
      });
      await act(async () => {
        vi.advanceTimersByTime(60);
      });
      expect(updateSessionMock).toHaveBeenCalledTimes(2);
      expect(updateSessionMock.mock.calls[1]?.[0]?.body?.base_revision_id).toBe("rev-5");

      // Now branch A's superseded PATCH settles with 409 -> silently ignored
      await act(async () => {
        resolveOldPatch({
          error: {
            error_code: "session.revision_conflict",
            params: { current_revision_id: "rev-5" },
          },
        });
      });
      expect(result.current.persistError).toBeNull();
      expect(onPersistError).not.toHaveBeenCalled();

      // flushNow returns latest saved revisionId cleanly
      let flushResult!: { flushed: boolean; revisionId: string | null };
      await act(async () => {
        flushResult = await result.current.flushNow();
      });
      expect(flushResult).toEqual({ flushed: true, revisionId: "rev-6" });
    } finally {
      vi.useRealTimers();
    }
  });

  it("computes isDirty via monotonic docVersion without calling JSON.stringify during render and aborts in-flight PATCH on branch switch or unmount", async () => {
    vi.useFakeTimers();
    try {
      const signals: AbortSignal[] = [];
      updateSessionMock.mockImplementation(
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

      const stringifySpy = vi.spyOn(JSON, "stringify");
      const { result, unmount } = renderHook(() =>
        useDocumentHistory({
          initialDocument: makeDoc(0, 0),
          sessionId: "sess-abort",
          debounceMs: 50,
          serverRevisionId: "rev-0",
        }),
      );

      expect(result.current.isDirty).toBe(false);
      // Preview updates must not call JSON.stringify during render
      stringifySpy.mockClear();
      act(() => {
        result.current.previewLayerOpacity("layer_1", 0.5);
        result.current.previewLayerTransform("layer_1", { rotation: 30 });
      });
      expect(result.current.isDirty).toBe(true);
      expect(stringifySpy).not.toHaveBeenCalled();

      act(() => {
        result.current.commitPreview();
      });
      expect(result.current.canUndo).toBe(true);
      expect(result.current.document.layers?.[0]?.opacity).toBe(0.5);
      expect(result.current.document.layers?.[0]?.transform?.rotation).toBe(30);

      // Trigger auto-save PATCH
      await act(async () => {
        vi.advanceTimersByTime(60);
      });
      expect(signals).toHaveLength(1);
      expect(signals[0]?.aborted).toBe(false);

      // Branch switch aborts in-flight PATCH silently
      act(() => {
        result.current.resetHistoryForBranchSwitch(makeDoc(5, 0), "rev-2");
      });
      expect(signals[0]?.aborted).toBe(true);
      expect(result.current.persistError).toBeNull();
      expect(result.current.isDirty).toBe(false);

      // Start another PATCH and unmount -> must abort
      act(() => {
        result.current.setLayerOpacity("layer_1", 0.8);
      });
      await act(async () => {
        vi.advanceTimersByTime(60);
      });
      expect(signals).toHaveLength(2);
      expect(signals[1]?.aborted).toBe(false);

      unmount();
      expect(signals[1]?.aborted).toBe(true);
      stringifySpy.mockRestore();
    } finally {
      vi.useRealTimers();
    }
  });
});
