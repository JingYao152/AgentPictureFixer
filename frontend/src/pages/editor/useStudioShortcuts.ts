import { useEffect, useRef } from "react";
import type { LayerNode, Transform2D } from "../../api/generated/types.gen";
import type { CanvasTool } from "../../stores/useViewportStore";

export interface UseStudioShortcutsOptions {
  disabled?: boolean;
  commandPaletteDisabled?: boolean;
  shortcutsModalDisabled?: boolean;
  activeTool: CanvasTool;
  activeLayer: LayerNode | null;
  brushSize: number;
  setActiveTool: (tool: CanvasTool) => void;
  setBrushSize: (size: number) => void;
  setIsComparing: (comparing: boolean) => void;
  zoomIn: () => void;
  zoomOut: () => void;
  zoomTo: (zoom: number) => void;
  onZoomToFit: () => void;
  onDeleteLayer: (layerId: string) => void;
  onUpdateLayerTransform: (layerId: string, transform: Transform2D) => void;
  onToggleCommandPalette?: () => void;
  onToggleShortcutsModal?: () => void;
}

const TOOL_SHORTCUTS: Record<string, CanvasTool> = {
  v: "select",
  h: "hand",
  c: "crop",
  t: "text",
  i: "eyedropper",
  b: "brush",
};

const NON_TEXT_INPUT_TYPES = new Set([
  "range",
  "checkbox",
  "radio",
  "button",
  "submit",
  "reset",
  "color",
  "file",
]);

const OPEN_MODAL_SELECTOR =
  'dialog[open]:not([data-exiting="true"]), [role="dialog"]:not([data-exiting="true"])';
const OPEN_ARIA_MODAL_SELECTOR =
  '[aria-modal="true"]:not([data-exiting="true"]):not([data-allow-command-palette="true"])';

function hasOpenModalDialog(): boolean {
  return Boolean(document.querySelector(OPEN_MODAL_SELECTOR));
}

function hasOpenAriaModalDialog(): boolean {
  return Boolean(document.querySelector(OPEN_ARIA_MODAL_SELECTOR));
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement
  ) {
    return true;
  }
  if (target.isContentEditable) return true;
  return Boolean(target.closest('[contenteditable="true"], [role="dialog"], dialog'));
}

/** Allow ⌘K / Ctrl+K from non-text inputs (e.g. color/range sliders) and Inspector drawer while blocking text inputs and blocking modals. */
function isTextInputOrDialogTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target instanceof HTMLInputElement) {
    return !NON_TEXT_INPUT_TYPES.has((target.type || "text").toLowerCase());
  }
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) {
    return true;
  }
  if (target instanceof HTMLElement && target.isContentEditable) return true;
  if (target.closest('[contenteditable="true"]')) return true;
  const dialog = target.closest('[role="dialog"], dialog');
  if (!dialog) return false;
  return dialog.getAttribute("data-allow-command-palette") !== "true";
}

/** Bind guarded studio canvas keyboard shortcuts outside text inputs and modals. */
export function useStudioShortcuts(options: UseStudioShortcutsOptions) {
  const optionsRef = useRef(options);
  optionsRef.current = options;
  // Dedicated ⌘K / Ctrl+K listener kept independent from canvas `disabled` (e.g. Split Compare).
  useEffect(() => {
    const handleCommandPaletteKeyDown = (event: KeyboardEvent) => {
      const { commandPaletteDisabled = false, onToggleCommandPalette } = optionsRef.current;
      if (commandPaletteDisabled || !onToggleCommandPalette) return;
      if (event.defaultPrevented || event.repeat || event.isComposing || event.keyCode === 229) {
        return;
      }
      if (isTextInputOrDialogTarget(event.target)) return;
      if (hasOpenAriaModalDialog()) return;

      const hasMod = event.metaKey || event.ctrlKey;
      if (hasMod && !event.altKey && !event.shiftKey && event.key.toLowerCase() === "k") {
        event.preventDefault();
        onToggleCommandPalette();
      }
    };

    window.addEventListener("keydown", handleCommandPaletteKeyDown);
    return () => window.removeEventListener("keydown", handleCommandPaletteKeyDown);
  }, []);

  // Dedicated `?` listener for the Keyboard Shortcuts Cheatsheet (also available in Split Compare).
  useEffect(() => {
    const handleShortcutsModalKeyDown = (event: KeyboardEvent) => {
      const { shortcutsModalDisabled = false, onToggleShortcutsModal } = optionsRef.current;
      if (shortcutsModalDisabled || !onToggleShortcutsModal) return;
      if (event.defaultPrevented || event.repeat || event.isComposing || event.keyCode === 229) {
        return;
      }
      if (isEditableTarget(event.target)) return;
      if (hasOpenModalDialog()) return;

      if (event.key === "?" && !event.metaKey && !event.ctrlKey && !event.altKey) {
        event.preventDefault();
        onToggleShortcutsModal();
      }
    };

    window.addEventListener("keydown", handleShortcutsModalKeyDown);
    return () => window.removeEventListener("keydown", handleShortcutsModalKeyDown);
  }, []);

  useEffect(() => {
    const handleKeyDown = (event: KeyboardEvent) => {
      const {
        disabled = false,
        activeTool,
        activeLayer,
        brushSize,
        setActiveTool,
        setBrushSize,
        setIsComparing,
        zoomIn,
        zoomOut,
        zoomTo,
        onZoomToFit,
        onDeleteLayer,
        onUpdateLayerTransform,
      } = optionsRef.current;

      if (disabled) return;
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      if (isEditableTarget(event.target)) return;
      if (hasOpenModalDialog()) return;

      const hasMod = event.metaKey || event.ctrlKey;
      const key = event.key;
      const lower = key.toLowerCase();

      if (hasMod && !event.altKey) {
        if (key === "0") {
          event.preventDefault();
          onZoomToFit();
          return;
        }
        if (key === "1") {
          event.preventDefault();
          zoomTo(1);
          return;
        }
        if (key === "=" || key === "+") {
          event.preventDefault();
          zoomIn();
          return;
        }
        if (key === "-") {
          event.preventDefault();
          zoomOut();
          return;
        }
        return;
      }

      if (event.altKey) return;

      if (key === "\\") {
        event.preventDefault();
        if (!event.repeat) {
          setIsComparing(true);
        }
        return;
      }

      if (!event.shiftKey && lower in TOOL_SHORTCUTS) {
        event.preventDefault();
        setActiveTool(TOOL_SHORTCUTS[lower]);
        return;
      }

      if (activeTool === "brush" && (key === "[" || key === "]")) {
        event.preventDefault();
        setBrushSize(brushSize + (key === "]" ? 4 : -4));
        return;
      }

      if (activeTool === "select" && activeLayer?.id && !activeLayer.locked) {
        if (key === "Delete" || key === "Backspace") {
          event.preventDefault();
          onDeleteLayer(activeLayer.id);
          return;
        }

        if (
          key === "ArrowLeft" ||
          key === "ArrowRight" ||
          key === "ArrowUp" ||
          key === "ArrowDown"
        ) {
          event.preventDefault();
          const step = event.shiftKey ? 10 : 1;
          const dx = key === "ArrowLeft" ? -step : key === "ArrowRight" ? step : 0;
          const dy = key === "ArrowUp" ? -step : key === "ArrowDown" ? step : 0;
          const currentTransform = activeLayer.transform ?? {};
          onUpdateLayerTransform(activeLayer.id, {
            ...currentTransform,
            x: (currentTransform.x ?? 0) + dx,
            y: (currentTransform.y ?? 0) + dy,
          });
        }
      }
    };

    const handleKeyUp = (event: KeyboardEvent) => {
      if (event.key === "\\") {
        optionsRef.current.setIsComparing(false);
      }
    };

    const handleBlur = () => {
      optionsRef.current.setIsComparing(false);
    };

    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("keyup", handleKeyUp);
    window.addEventListener("blur", handleBlur);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("keyup", handleKeyUp);
      window.removeEventListener("blur", handleBlur);
    };
  }, []);
}
