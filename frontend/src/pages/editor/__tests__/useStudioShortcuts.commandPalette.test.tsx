import { act, cleanup, fireEvent, render, renderHook, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LayerDocument } from "../../../api/generated/types.gen";
import { useDocumentHistory } from "../../../features/canvas/useDocumentHistory";
import { useStudioShortcuts } from "../useStudioShortcuts";

function makeBaseOptions(overrides?: Partial<Parameters<typeof useStudioShortcuts>[0]>) {
  return {
    disabled: false,
    commandPaletteDisabled: false,
    activeTool: "select" as const,
    activeLayer: null,
    brushSize: 28,
    setActiveTool: vi.fn(),
    setBrushSize: vi.fn(),
    setIsComparing: vi.fn(),
    zoomIn: vi.fn(),
    zoomOut: vi.fn(),
    zoomTo: vi.fn(),
    onZoomToFit: vi.fn(),
    onDeleteLayer: vi.fn(),
    onUpdateLayerTransform: vi.fn(),
    onToggleCommandPalette: vi.fn(),
    ...overrides,
  };
}

describe("useStudioShortcuts ⌘K / Ctrl+K command palette guards", () => {
  afterEach(() => {
    cleanup();
  });

  it("opens command palette on ⌘K / Ctrl+K even when canvas shortcuts are disabled (Split Compare)", () => {
    const onToggleCommandPalette = vi.fn();
    const setActiveTool = vi.fn();

    renderHook(() =>
      useStudioShortcuts(
        makeBaseOptions({
          disabled: true,
          commandPaletteDisabled: false,
          setActiveTool,
          onToggleCommandPalette,
        }),
      ),
    );

    // Canvas shortcut stays disabled
    fireEvent.keyDown(window, { key: "b" });
    expect(setActiveTool).not.toHaveBeenCalled();

    // ⌘K and Ctrl+K still fire
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    fireEvent.keyDown(window, { key: "k", ctrlKey: true });
    expect(onToggleCommandPalette).toHaveBeenCalledTimes(2);
  });

  it("blocks ⌘K when commandPaletteDisabled is true, Shift/Alt held, or focus is in text input/dialog", () => {
    const onToggleCommandPalette = vi.fn();

    const { rerender } = renderHook(
      ({ commandPaletteDisabled }) =>
        useStudioShortcuts(
          makeBaseOptions({
            commandPaletteDisabled,
            onToggleCommandPalette,
          }),
        ),
      { initialProps: { commandPaletteDisabled: false } },
    );

    // Shift+⌘K or Alt+⌘K ignored
    fireEvent.keyDown(window, { key: "k", metaKey: true, shiftKey: true });
    fireEvent.keyDown(window, { key: "k", metaKey: true, altKey: true });
    expect(onToggleCommandPalette).not.toHaveBeenCalled();

    // Text input blocked, range input allowed
    render(
      <div>
        <input data-testid="text-input" type="text" />
        <input data-testid="range-input" type="range" />
        <dialog open>
          <button type="button" data-testid="dialog-btn">
            Inside Dialog
          </button>
        </dialog>
      </div>,
    );

    fireEvent.keyDown(screen.getByTestId("text-input"), {
      key: "k",
      metaKey: true,
    });
    fireEvent.keyDown(screen.getByTestId("dialog-btn"), {
      key: "k",
      metaKey: true,
    });
    expect(onToggleCommandPalette).not.toHaveBeenCalled();

    fireEvent.keyDown(screen.getByTestId("range-input"), {
      key: "k",
      metaKey: true,
    });
    expect(onToggleCommandPalette).toHaveBeenCalledTimes(1);

    // Blocked when commandPaletteDisabled=true
    rerender({ commandPaletteDisabled: true });
    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(onToggleCommandPalette).toHaveBeenCalledTimes(1);
  });

  it("toggles shortcuts cheatsheet on ? while guarding editable inputs, IME, and open dialogs", () => {
    const onToggleShortcutsModal = vi.fn();

    const { rerender } = renderHook(
      ({ shortcutsModalDisabled }) =>
        useStudioShortcuts(
          makeBaseOptions({
            disabled: true,
            shortcutsModalDisabled,
            onToggleShortcutsModal,
          }),
        ),
      { initialProps: { shortcutsModalDisabled: false } },
    );

    // Works on canvas (even when canvas shortcuts are disabled in Split Compare)
    fireEvent.keyDown(window, { key: "?" });
    expect(onToggleShortcutsModal).toHaveBeenCalledTimes(1);

    // Modifier combos ignored
    fireEvent.keyDown(window, { key: "?", metaKey: true });
    fireEvent.keyDown(window, { key: "?", ctrlKey: true });
    fireEvent.keyDown(window, { key: "?", altKey: true });
    expect(onToggleShortcutsModal).toHaveBeenCalledTimes(1);

    // IME ignored
    fireEvent.keyDown(window, { key: "?", isComposing: true });
    fireEvent.keyDown(window, { key: "?", keyCode: 229 });
    expect(onToggleShortcutsModal).toHaveBeenCalledTimes(1);

    // Editable inputs and open dialogs block ?
    render(
      <div>
        <input data-testid="q-input" type="text" />
        <textarea data-testid="q-textarea" />
        <div data-testid="q-editable" contentEditable suppressContentEditableWarning />
      </div>,
    );
    fireEvent.keyDown(screen.getByTestId("q-input"), { key: "?" });
    fireEvent.keyDown(screen.getByTestId("q-textarea"), { key: "?" });
    fireEvent.keyDown(screen.getByTestId("q-editable"), { key: "?" });
    expect(onToggleShortcutsModal).toHaveBeenCalledTimes(1);

    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    document.body.appendChild(dialog);
    fireEvent.keyDown(window, { key: "?" });
    expect(onToggleShortcutsModal).toHaveBeenCalledTimes(1);
    dialog.remove();

    // Blocked when shortcutsModalDisabled=true
    rerender({ shortcutsModalDisabled: true });
    fireEvent.keyDown(window, { key: "?" });
    expect(onToggleShortcutsModal).toHaveBeenCalledTimes(1);
  });
});

describe("useDocumentHistory dialog undo guard", () => {
  afterEach(() => {
    cleanup();
  });

  it("does not trigger undo on ⌘Z when focus is inside a role=dialog overlay", () => {
    const initialDoc: LayerDocument = {
      schema_version: "1.0",
      canvas_width: 100,
      canvas_height: 100,
      active_layer_id: "l1",
      layers: [],
    };
    const nextDoc: LayerDocument = {
      ...initialDoc,
      canvas_width: 200,
    };

    const { result } = renderHook(() => useDocumentHistory({ initialDocument: initialDoc }));

    act(() => {
      result.current.pushDocument(nextDoc);
    });
    expect(result.current.canUndo).toBe(true);
    expect(result.current.document.canvas_width).toBe(200);

    render(
      <dialog open>
        <button type="button" data-testid="modal-btn">
          Modal
        </button>
      </dialog>,
    );

    fireEvent.keyDown(screen.getByTestId("modal-btn"), {
      key: "z",
      metaKey: true,
    });
    expect(result.current.document.canvas_width).toBe(200);

    // Also blocks ⌘Z when focus is on document.body while aria-modal dialog is open
    render(
      <dialog open aria-modal="true">
        <span>Modal</span>
      </dialog>,
    );
    fireEvent.keyDown(document.body, {
      key: "z",
      metaKey: true,
    });
    expect(result.current.document.canvas_width).toBe(200);
  });
});
