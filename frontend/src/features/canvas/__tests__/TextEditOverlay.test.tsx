import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LayerNode } from "../../../api/generated/types.gen";
import { useViewportStore } from "../../../stores/useViewportStore";
import { TextEditOverlay } from "../TextEditOverlay";

const makeLayer = (overrides: Partial<LayerNode> = {}): LayerNode => ({
  id: "layer_t",
  name: "Title",
  kind: "text",
  role: "text",
  text_content: "Hello",
  font_family: "Georgia",
  font_size: 24,
  font_color: "#FF0000",
  transform: {
    x: 100,
    y: 50,
    scale_x: 2,
    scale_y: 1.5,
    rotation: 15,
    flip_x: false,
    flip_y: false,
  },
  ...overrides,
});

const setup = (layer = makeLayer()) => {
  const handlers = {
    onChange: vi.fn(),
    onCommit: vi.fn(),
    onCancel: vi.fn(),
  };
  render(<TextEditOverlay layer={layer} {...handlers} />);
  return { handlers, textarea: screen.getByTestId("text-edit-overlay") };
};

describe("TextEditOverlay", () => {
  beforeEach(() => {
    useViewportStore.setState({ zoom: 2, pan: { x: 10, y: 20 } });
  });

  afterEach(() => {
    cleanup();
    useViewportStore.setState({ zoom: 1, pan: { x: 0, y: 0 } });
  });

  it("overlay_matches_transform positions and styles the textarea", () => {
    const { textarea } = setup();

    expect((textarea as HTMLTextAreaElement).value).toBe("Hello");
    expect(textarea.style.left).toBe("210px");
    expect(textarea.style.top).toBe("120px");
    expect(textarea.style.fontSize).toBe("48px");
    expect(textarea.style.fontFamily).toBe("Georgia");
    expect(textarea.style.color).toBe("rgb(255, 0, 0)");
    expect(textarea.style.transform).toBe("rotate(15deg) scale(2, 1.5)");
  });

  it("positions the overlay at 100% and fit zoom levels", () => {
    for (const zoom of [1, 2, 0.82]) {
      cleanup();
      useViewportStore.setState({ zoom, pan: { x: 10, y: 20 } });
      const { textarea } = setup();

      const left = Number.parseFloat(textarea.style.left);
      const top = Number.parseFloat(textarea.style.top);

      expect(Math.abs(left - (10 + 100 * zoom))).toBeLessThanOrEqual(1);
      expect(Math.abs(top - (20 + 50 * zoom))).toBeLessThanOrEqual(1);
    }
  });

  it("mirrors flipped layers with a negative scale", () => {
    const { textarea } = setup(
      makeLayer({
        transform: { x: 0, y: 0, scale_x: 1, scale_y: 1, rotation: 0, flip_x: true, flip_y: true },
      }),
    );

    expect(textarea.style.transform).toBe("rotate(0deg) scale(-1, -1)");
  });

  it("commits_edit on Enter and reports the typed value", () => {
    const { handlers, textarea } = setup();

    fireEvent.change(textarea, { target: { value: "Hello world" } });
    fireEvent.keyDown(textarea, { key: "Enter" });

    expect(handlers.onChange).toHaveBeenCalledWith("Hello world");
    expect(handlers.onCommit).toHaveBeenCalledOnce();
    expect(handlers.onCancel).not.toHaveBeenCalled();
  });

  it("keeps Shift+Enter as a newline", () => {
    const { handlers, textarea } = setup();

    fireEvent.keyDown(textarea, { key: "Enter", shiftKey: true });

    expect(handlers.onCommit).not.toHaveBeenCalled();
  });

  it("does not commit while an IME composition is active", () => {
    const { handlers, textarea } = setup();

    fireEvent.keyDown(textarea, { key: "Enter", isComposing: true });
    expect(handlers.onCommit).not.toHaveBeenCalled();

    fireEvent.compositionStart(textarea);
    fireEvent.keyDown(textarea, { key: "Enter" });
    expect(handlers.onCommit).not.toHaveBeenCalled();

    fireEvent.compositionEnd(textarea);
    fireEvent.keyDown(textarea, { key: "Enter" });
    expect(handlers.onCommit).toHaveBeenCalledOnce();
  });

  it("escape_cancels without committing on blur", () => {
    const { handlers, textarea } = setup();

    fireEvent.keyDown(textarea, { key: "Escape" });
    fireEvent.blur(textarea);

    expect(handlers.onCancel).toHaveBeenCalledOnce();
    expect(handlers.onCommit).not.toHaveBeenCalled();
  });

  it("commits on focus loss", () => {
    const { handlers, textarea } = setup();

    fireEvent.blur(textarea);

    expect(handlers.onCommit).toHaveBeenCalledOnce();
  });
});
