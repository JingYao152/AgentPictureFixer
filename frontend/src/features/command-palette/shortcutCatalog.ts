import type { ParseKeys } from "i18next";
import { formatShortcut, isMacPlatform } from "./commandTypes";

export type ShortcutCategoryId = "tools" | "viewport" | "canvas" | "history" | "ai";

export interface ShortcutEntry {
  id: string;
  labelKey: ParseKeys;
  /** Canonical macOS-style shortcut key tokens (e.g. ["⌘K"], ["[", "]"], ["⌥"]). */
  keys: readonly string[];
  /** Optional visual separator rendered between alternative keys (e.g. "/" for `[ / ]`). */
  separator?: "/";
}

export interface ShortcutGroup {
  id: ShortcutCategoryId;
  titleKey: ParseKeys;
  items: readonly ShortcutEntry[];
}

/** Balanced 2-column distribution (10 items left, 10 items right). */
export const SHORTCUT_LEFT_COLUMN_GROUPS: readonly ShortcutCategoryId[] = ["tools", "history"];
export const SHORTCUT_RIGHT_COLUMN_GROUPS: readonly ShortcutCategoryId[] = [
  "viewport",
  "canvas",
  "ai",
];

export const STUDIO_SHORTCUT_GROUPS: readonly ShortcutGroup[] = [
  {
    id: "tools",
    titleKey: "shortcutsModal.groups.tools",
    items: [
      { id: "tool-select", labelKey: "shortcutsModal.items.toolSelect", keys: ["V"] },
      { id: "tool-hand", labelKey: "shortcutsModal.items.toolHand", keys: ["H"] },
      { id: "tool-crop", labelKey: "shortcutsModal.items.toolCrop", keys: ["C"] },
      { id: "tool-text", labelKey: "shortcutsModal.items.toolText", keys: ["T"] },
      { id: "tool-eyedropper", labelKey: "shortcutsModal.items.toolEyedropper", keys: ["I"] },
      { id: "tool-brush", labelKey: "shortcutsModal.items.toolBrush", keys: ["B"] },
      {
        id: "brush-size",
        labelKey: "shortcutsModal.items.brushSize",
        keys: ["[", "]"],
        separator: "/",
      },
    ],
  },
  {
    id: "viewport",
    titleKey: "shortcutsModal.groups.viewport",
    items: [
      { id: "space-pan", labelKey: "shortcutsModal.items.spacePan", keys: ["Space"] },
      { id: "zoom-fit", labelKey: "shortcutsModal.items.zoomFit", keys: ["⌘0"] },
      { id: "zoom-100", labelKey: "shortcutsModal.items.zoom100", keys: ["⌘1"] },
      {
        id: "zoom-step",
        labelKey: "shortcutsModal.items.zoomStep",
        keys: ["⌘+", "⌘-"],
        separator: "/",
      },
    ],
  },
  {
    id: "canvas",
    titleKey: "shortcutsModal.groups.canvas",
    items: [
      { id: "nudge-1px", labelKey: "shortcutsModal.items.nudge1px", keys: ["↑↓←→"] },
      { id: "nudge-10px", labelKey: "shortcutsModal.items.nudge10px", keys: ["⇧↑↓←→"] },
      { id: "bypass-guides", labelKey: "shortcutsModal.items.bypassGuides", keys: ["⌥"] },
      { id: "delete-layer", labelKey: "shortcutsModal.items.deleteLayer", keys: ["⌫"] },
    ],
  },
  {
    id: "history",
    titleKey: "shortcutsModal.groups.history",
    items: [
      { id: "undo", labelKey: "shortcutsModal.items.undo", keys: ["⌘Z"] },
      { id: "redo", labelKey: "shortcutsModal.items.redo", keys: ["⇧⌘Z"] },
      { id: "compare-hold", labelKey: "shortcutsModal.items.compareHold", keys: ["\\"] },
    ],
  },
  {
    id: "ai",
    titleKey: "shortcutsModal.groups.ai",
    items: [
      { id: "command-palette", labelKey: "shortcutsModal.items.commandPalette", keys: ["⌘K"] },
      { id: "shortcuts-modal", labelKey: "shortcutsModal.items.shortcutsModal", keys: ["?"] },
    ],
  },
];

/** Format a shortcut keycap token for the active OS platform (macOS vs Windows/Linux). */
export function formatShortcutKeycap(token: string, isMac: boolean = isMacPlatform()): string {
  if (token === "⌥") {
    return isMac ? "⌥" : "Alt";
  }
  if (token === "⌫") {
    return isMac ? "⌫" : "Del";
  }
  if (token === "⇧") {
    return isMac ? "⇧" : "Shift";
  }
  if (token === "⌘+") {
    return isMac ? "⌘+" : "Ctrl +";
  }
  if (token === "⇧⌘Z") {
    return isMac ? "⇧⌘Z" : "Ctrl+Shift+Z";
  }
  return formatShortcut(token, isMac);
}
