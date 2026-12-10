import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import "../../../i18n";
import { StudioCommandPalette } from "../StudioCommandPalette";
import {
  type StudioCommandItem,
  filterCommands,
  formatShortcut,
  hasNonDefaultAdjustments,
} from "../commandTypes";

function makeCommands(
  overrides?: Partial<Record<string, Partial<StudioCommandItem>>>,
): StudioCommandItem[] {
  const base: StudioCommandItem[] = [
    {
      id: "tool-brush",
      group: "tools",
      groupLabel: "Tools",
      label: "Brush Selection Tool",
      keywords: ["brush", "mask", "画笔", "选区"],
      shortcut: "B",
      onSelect: vi.fn(),
    },
    {
      id: "edit-undo",
      group: "edit",
      groupLabel: "Edit & Panels",
      label: "Undo",
      keywords: ["undo", "撤销"],
      shortcut: "⌘Z",
      disabled: true,
      onSelect: vi.fn(),
    },
    {
      id: "edit-export",
      group: "edit",
      groupLabel: "Edit & Panels",
      label: "Export Image…",
      keywords: ["export", "download", "导出", "下载"],
      onSelect: vi.fn(),
    },
    {
      id: "view-fit",
      group: "view",
      groupLabel: "View & Compare",
      label: "Zoom to Fit Canvas",
      keywords: ["zoom", "fit", "适应", "缩放"],
      shortcut: "⌘0",
      onSelect: vi.fn(),
    },
  ];

  return base.map((item) => ({
    ...item,
    ...(overrides?.[item.id] ?? {}),
  }));
}

describe("commandTypes helpers", () => {
  it("filters commands with bilingual multi-token matching", () => {
    const commands = makeCommands();
    expect(filterCommands(commands, "导出").map((c) => c.id)).toEqual(["edit-export"]);
    expect(filterCommands(commands, "zoom fit").map((c) => c.id)).toEqual(["view-fit"]);
    expect(filterCommands(commands, "画笔").map((c) => c.id)).toEqual(["tool-brush"]);
    expect(filterCommands(commands, "nonexistent-xyz")).toEqual([]);
  });

  it("formats shortcuts for macOS vs non-macOS platforms", () => {
    expect(formatShortcut("⇧⌘Z", true)).toBe("⇧⌘Z");
    expect(formatShortcut("⇧⌘Z", false)).toBe("Shift+Ctrl+Z");
    expect(formatShortcut("⌘K", false)).toBe("Ctrl+K");
  });

  it("detects non-default color adjustments accurately", () => {
    expect(hasNonDefaultAdjustments(undefined)).toBe(false);
    expect(hasNonDefaultAdjustments({ exposure: 0, contrast: 0 })).toBe(false);
    expect(hasNonDefaultAdjustments({ exposure: Number.NaN, contrast: 0 })).toBe(false);
    expect(hasNonDefaultAdjustments({ exposure: 0.25, contrast: 0 })).toBe(true);
  });
});

describe("StudioCommandPalette", () => {
  afterEach(() => {
    cleanup();
  });

  it("filters across languages and executes highlighted command on Enter", () => {
    const commands = makeCommands();
    const onClose = vi.fn();

    render(<StudioCommandPalette isOpen commands={commands} onClose={onClose} />);

    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "导出" } });

    const option = screen.getByRole("option", { name: /Export Image/i });
    expect(option.getAttribute("aria-selected")).toBe("true");

    fireEvent.keyDown(input, { key: "Enter" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(commands[2].onSelect).toHaveBeenCalledTimes(1);
  });

  it("skips disabled items during ArrowDown/ArrowUp/Home/End navigation and blocks click", () => {
    const commands = makeCommands();
    const onClose = vi.fn();

    render(<StudioCommandPalette isOpen commands={commands} onClose={onClose} />);

    const undoOption = screen.getByRole("option", { name: /Undo/i });
    expect(undoOption.getAttribute("aria-disabled")).toBe("true");
    fireEvent.click(undoOption);
    expect(commands[1].onSelect).not.toHaveBeenCalled();

    const input = screen.getByRole("combobox");
    // Order: tool-brush (0), view-fit (1), edit-undo (2, disabled), edit-export (3)
    fireEvent.keyDown(input, { key: "End" });
    expect(
      screen.getByRole("option", { name: /Export Image/i }).getAttribute("aria-selected"),
    ).toBe("true");

    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(
      screen.getByRole("option", { name: /Brush Selection Tool/i }).getAttribute("aria-selected"),
    ).toBe("true");

    fireEvent.keyDown(input, { key: "Home" });
    expect(
      screen.getByRole("option", { name: /Brush Selection Tool/i }).getAttribute("aria-selected"),
    ).toBe("true");
  });

  it("toggles closed on ⌘K / Ctrl+K and restores focus on cancel-close", async () => {
    const trigger = document.createElement("button");
    trigger.textContent = "Trigger";
    document.body.appendChild(trigger);
    trigger.focus();

    const commands = makeCommands();
    const onClose = vi.fn();
    const windowKeySpy = vi.fn();
    window.addEventListener("keydown", windowKeySpy);

    const { rerender } = render(
      <StudioCommandPalette isOpen commands={commands} onClose={onClose} />,
    );

    const input = screen.getByRole("combobox");
    fireEvent.keyDown(input, { key: "k", metaKey: true });

    expect(onClose).toHaveBeenCalledTimes(1);
    // stopPropagation prevents window listener from seeing the toggle-close keydown
    expect(windowKeySpy).not.toHaveBeenCalled();

    rerender(<StudioCommandPalette isOpen={false} commands={commands} onClose={onClose} />);
    await waitFor(() => {
      expect(document.activeElement).toBe(trigger);
    });

    window.removeEventListener("keydown", windowKeySpy);
    trigger.remove();
  });

  it("ignores Enter, Escape, and ⌘K during IME composition", () => {
    const commands = makeCommands();
    const onClose = vi.fn();

    render(<StudioCommandPalette isOpen commands={commands} onClose={onClose} />);
    const input = screen.getByRole("combobox");

    fireEvent.keyDown(input, { key: "Enter", isComposing: true });
    fireEvent.keyDown(input, { key: "Escape", isComposing: true });
    fireEvent.keyDown(input, { key: "k", metaKey: true, isComposing: true });

    expect(onClose).not.toHaveBeenCalled();
    expect(commands[0].onSelect).not.toHaveBeenCalled();
  });

  it("clears aria-activedescendant when search yields no matches", () => {
    const commands = makeCommands();
    render(<StudioCommandPalette isOpen commands={commands} onClose={vi.fn()} />);

    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "zzzz-no-match" } });

    expect(input.getAttribute("aria-activedescendant")).toBeNull();
    expect(screen.queryAllByRole("option")).toHaveLength(0);
  });

  it("keeps visual highlight and Enter execution aligned for interleaved cross-group search matches", () => {
    const onAiTools = vi.fn();
    const onAgentFocus = vi.fn();
    const onBrush = vi.fn();
    const onAgentAuto = vi.fn();
    const onClose = vi.fn();

    const commands: StudioCommandItem[] = [
      {
        id: "panel-ai-tools",
        group: "edit",
        groupLabel: "Edit & Panels",
        label: "AI Tools Panel",
        keywords: ["ai"],
        onSelect: onAiTools,
      },
      {
        id: "agent-focus",
        group: "agent",
        groupLabel: "AI Assistant",
        label: "AI Assistant Focus",
        keywords: ["ai"],
        onSelect: onAgentFocus,
      },
      {
        id: "tool-brush",
        group: "tools",
        groupLabel: "Tools",
        label: "AI Brush Mask",
        keywords: ["ai"],
        onSelect: onBrush,
      },
      {
        id: "agent-mode-auto",
        group: "agent",
        groupLabel: "AI Assistant",
        label: "Mode: Auto",
        keywords: ["ai", "auto"],
        onSelect: onAgentAuto,
      },
    ];

    render(<StudioCommandPalette isOpen commands={commands} onClose={onClose} />);
    const input = screen.getByRole("combobox");
    fireEvent.change(input, { target: { value: "ai" } });

    // Rendered order groups agent-mode-auto right after agent-focus:
    // [0: panel-ai-tools, 1: agent-focus, 2: agent-mode-auto, 3: tool-brush]
    fireEvent.keyDown(input, { key: "ArrowDown" });
    fireEvent.keyDown(input, { key: "ArrowDown" });

    const autoOption = screen.getByRole("option", { name: /Mode: Auto/i });
    expect(autoOption.getAttribute("aria-selected")).toBe("true");
    expect(input.getAttribute("aria-activedescendant")).toBe(autoOption.id);

    fireEvent.keyDown(input, { key: "Enter" });
    expect(onAgentAuto).toHaveBeenCalledTimes(1);
    expect(onBrush).not.toHaveBeenCalled();
    expect(onClose).toHaveBeenCalledTimes(1);
  });

  it("preserves highlighted item across background commands array re-renders", () => {
    const onClose = vi.fn();
    const { rerender } = render(
      <StudioCommandPalette isOpen commands={makeCommands()} onClose={onClose} />,
    );

    const input = screen.getByRole("combobox");
    fireEvent.keyDown(input, { key: "ArrowDown" });
    expect(
      screen.getByRole("option", { name: /Zoom to Fit Canvas/i }).getAttribute("aria-selected"),
    ).toBe("true");

    // Re-render with a fresh commands array (simulating SSE/autosave re-render)
    rerender(<StudioCommandPalette isOpen commands={makeCommands()} onClose={onClose} />);
    expect(
      screen.getByRole("option", { name: /Zoom to Fit Canvas/i }).getAttribute("aria-selected"),
    ).toBe("true");
  });

  it("handles Tab focus trap, window Escape fallback, and skips focus restoration on execute or parent auto-close", async () => {
    const trigger = document.createElement("button");
    trigger.textContent = "Trigger";
    document.body.appendChild(trigger);
    trigger.focus();

    const commands = makeCommands();
    const onClose = vi.fn();
    const { rerender } = render(
      <StudioCommandPalette isOpen commands={commands} onClose={onClose} />,
    );

    const input = screen.getByRole("combobox");
    input.focus();
    fireEvent.keyDown(input, { key: "Tab" });
    expect(document.activeElement).toBe(input);

    // Even if focus moves to document.body, window-level Escape still closes and restores focus
    input.blur();
    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    rerender(<StudioCommandPalette isOpen={false} commands={commands} onClose={onClose} />);
    await waitFor(() => {
      expect(document.activeElement).toBe(trigger);
    });

    // Re-open and simulate parent auto-close without cancel action -> must not restore focus
    rerender(<StudioCommandPalette isOpen commands={commands} onClose={onClose} />);
    const nextInput = screen.getByRole("combobox");
    nextInput.focus();
    rerender(<StudioCommandPalette isOpen={false} commands={commands} onClose={onClose} />);
    await new Promise((resolve) => setTimeout(resolve, 25));
    expect(document.activeElement).not.toBe(trigger);

    trigger.remove();
  });
});
