import { act, renderHook } from "@testing-library/react";
import { beforeEach, describe, expect, it, vi } from "vitest";
import type { LayerDocument } from "../../../api/generated/types.gen";
import { useViewportStore } from "../../../stores/useViewportStore";
import { type UseTextEditingOptions, useTextEditing } from "../useTextEditing";

const makeDoc = (text = "Hello"): LayerDocument => ({
  schema_version: "1.0",
  canvas_width: 800,
  canvas_height: 600,
  active_layer_id: "layer_t",
  layers: [
    {
      id: "layer_t",
      name: "Text",
      kind: "text",
      role: "text",
      text_content: text,
      font_family: "Inter",
      font_size: 32,
      font_color: "#FFFFFF",
      transform: { x: 0, y: 0, scale_x: 1, scale_y: 1, rotation: 0, flip_x: false, flip_y: false },
    },
  ],
});

const setup = (overrides: Partial<UseTextEditingOptions> = {}) => {
  const callbacks = {
    addTextLayer: vi.fn(() => "layer_new"),
    updateTextLayer: vi.fn(),
    removeEmptyTextLayer: vi.fn(() => true),
    commitPreview: vi.fn(),
    discardPreview: vi.fn(),
  };
  const view = renderHook(() =>
    useTextEditing({
      document: makeDoc(),
      defaultName: "Text Layer",
      ...callbacks,
      ...overrides,
    }),
  );
  return { view, ...callbacks };
};

describe("useTextEditing", () => {
  beforeEach(() => {
    useViewportStore.setState({ activeTool: "select", selectedLayerId: null });
  });

  it("creates a text layer at the clamped canvas point and selects it", () => {
    const { view, addTextLayer } = setup();

    act(() => view.result.current.startCreating({ x: 123.4, y: 900 }, 800, 600));

    expect(addTextLayer).toHaveBeenCalledWith({
      x: 123,
      y: 600,
      name: "Text Layer",
    });
    expect(view.result.current.editingLayerId).toBe("layer_new");
    expect(useViewportStore.getState().selectedLayerId).toBe("layer_new");
  });

  it("commit_returns_to_select and keeps the layer selected", () => {
    const { view, commitPreview } = setup();
    act(() => {
      useViewportStore.setState({ activeTool: "text" });
      view.result.current.startEditing("layer_t");
    });

    act(() => view.result.current.finish(true));

    expect(commitPreview).toHaveBeenCalledOnce();
    expect(useViewportStore.getState().activeTool).toBe("select");
    expect(useViewportStore.getState().selectedLayerId).toBe("layer_t");
    expect(view.result.current.editingLayerId).toBeNull();
  });

  it("escape_cancels leaves the document and tool untouched", () => {
    const { view, commitPreview, discardPreview } = setup();
    act(() => {
      useViewportStore.setState({ activeTool: "text" });
      view.result.current.startEditing("layer_t");
    });

    act(() => view.result.current.finish(false));

    expect(discardPreview).toHaveBeenCalledOnce();
    expect(commitPreview).not.toHaveBeenCalled();
    expect(useViewportStore.getState().activeTool).toBe("text");
    expect(useViewportStore.getState().selectedLayerId).toBe("layer_t");
  });

  it("commits an empty new layer as a discarded preview", () => {
    const { view, discardPreview, commitPreview } = setup({
      addTextLayer: vi.fn(() => "layer_missing"),
    });

    act(() => view.result.current.startCreating({ x: 0, y: 0 }, 800, 600));
    act(() => view.result.current.finish(true));

    expect(discardPreview).toHaveBeenCalled();
    expect(commitPreview).not.toHaveBeenCalled();
    expect(useViewportStore.getState().selectedLayerId).toBeNull();
  });

  it("removes an existing layer emptied by the edit", () => {
    const { view, removeEmptyTextLayer, commitPreview } = setup({
      document: makeDoc(""),
    });
    act(() => view.result.current.startEditing("layer_t"));

    act(() => view.result.current.finish(true));

    expect(removeEmptyTextLayer).toHaveBeenCalledWith("layer_t");
    expect(commitPreview).toHaveBeenCalledOnce();
    expect(useViewportStore.getState().selectedLayerId).toBeNull();
  });

  it("ignores non-text layers when starting an edit", () => {
    const document = makeDoc();
    document.layers = [{ ...document.layers?.[0], kind: "raster", role: "base", name: "Base" }];
    const { view } = setup({ document });

    act(() => view.result.current.startEditing("layer_t"));

    expect(view.result.current.editingLayerId).toBeNull();
  });
});
