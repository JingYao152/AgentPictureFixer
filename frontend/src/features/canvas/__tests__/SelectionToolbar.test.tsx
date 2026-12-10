import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { SelectionToolbar, type SelectionToolbarProps } from "../SelectionToolbar";

const renderToolbar = (overrides: Partial<SelectionToolbarProps> = {}) => {
  const handlers = {
    onClear: vi.fn(),
    onInvert: vi.fn(),
    onApply: vi.fn(),
    onCancel: vi.fn(),
    onUndo: vi.fn(),
    onRedo: vi.fn(),
  };
  render(
    <SelectionToolbar canUndo canRedo canApply isApplying={false} {...handlers} {...overrides} />,
  );
  return handlers;
};

describe("SelectionToolbar", () => {
  afterEach(() => {
    cleanup();
  });

  it("invokes apply and cancel", () => {
    const handlers = renderToolbar();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("selection.apply") }));
    fireEvent.click(screen.getByRole("button", { name: i18n.t("selection.cancel") }));

    expect(handlers.onApply).toHaveBeenCalledOnce();
    expect(handlers.onCancel).toHaveBeenCalledOnce();
  });

  it("disables apply when there are no local strokes", () => {
    renderToolbar({ canApply: false });

    const apply = screen.getByRole("button", {
      name: i18n.t("selection.apply"),
    }) as HTMLButtonElement;
    expect(apply.disabled).toBe(true);
  });

  it("disables undo and redo when no history exists", () => {
    renderToolbar({ canUndo: false, canRedo: false });

    const undo = screen.getByRole("button", {
      name: i18n.t("selection.undo"),
    }) as HTMLButtonElement;
    const redo = screen.getByRole("button", {
      name: i18n.t("selection.redo"),
    }) as HTMLButtonElement;
    expect(undo.disabled).toBe(true);
    expect(redo.disabled).toBe(true);
  });

  it("invokes clear and invert", () => {
    const handlers = renderToolbar();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("selection.clear") }));
    fireEvent.click(screen.getByRole("button", { name: i18n.t("selection.invert") }));

    expect(handlers.onClear).toHaveBeenCalledOnce();
    expect(handlers.onInvert).toHaveBeenCalledOnce();
  });

  it("keeps pointer events enabled when docked inside bottom dock", () => {
    const { container } = render(
      <SelectionToolbar
        docked
        canUndo
        canRedo
        canApply
        isApplying={false}
        onClear={vi.fn()}
        onInvert={vi.fn()}
        onApply={vi.fn()}
        onCancel={vi.fn()}
        onUndo={vi.fn()}
        onRedo={vi.fn()}
      />,
    );

    expect(container.firstElementChild?.className).toContain("pointer-events-auto");
  });

  it("displays SAM hover preview status badges for loading, ready, and fallback", () => {
    const { rerender } = render(
      <SelectionToolbar
        canUndo
        canRedo
        canApply
        isApplying={false}
        samPreviewStatus="loading"
        onClear={vi.fn()}
        onInvert={vi.fn()}
        onApply={vi.fn()}
        onCancel={vi.fn()}
        onUndo={vi.fn()}
        onRedo={vi.fn()}
      />,
    );
    expect(screen.getByTestId("sam-preview-status").textContent).toBe(
      i18n.t("selection.samLoading"),
    );

    rerender(
      <SelectionToolbar
        canUndo
        canRedo
        canApply
        isApplying={false}
        samPreviewStatus="ready"
        samExecutionProvider="webgpu"
        onClear={vi.fn()}
        onInvert={vi.fn()}
        onApply={vi.fn()}
        onCancel={vi.fn()}
        onUndo={vi.fn()}
        onRedo={vi.fn()}
      />,
    );
    expect(screen.getByTestId("sam-preview-status").textContent).toBe(
      i18n.t("selection.samReady", { provider: "WebGPU" }),
    );

    rerender(
      <SelectionToolbar
        canUndo
        canRedo
        canApply
        isApplying={false}
        samPreviewStatus="fallback"
        onClear={vi.fn()}
        onInvert={vi.fn()}
        onApply={vi.fn()}
        onCancel={vi.fn()}
        onUndo={vi.fn()}
        onRedo={vi.fn()}
      />,
    );
    expect(screen.getByTestId("sam-preview-status").textContent).toBe(
      i18n.t("selection.samFallback"),
    );
  });

  it("displays localized SAM2 + Brush Refine badge when refining and uses ScrubberSlider without range inputs", () => {
    const { container } = render(
      <SelectionToolbar
        canUndo
        canRedo
        canApply
        isApplying={false}
        isRefining
        onClear={vi.fn()}
        onInvert={vi.fn()}
        onApply={vi.fn()}
        onCancel={vi.fn()}
        onUndo={vi.fn()}
        onRedo={vi.fn()}
      />,
    );

    expect(screen.getByTestId("sam-brush-refine-badge").textContent).toBe(
      i18n.t("selection.refineBadge"),
    );
    expect(container.querySelectorAll('input[type="range"]').length).toBe(0);
  });
});
