import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { ShortcutCheatsheetModal } from "../ShortcutCheatsheetModal";
import { formatShortcutKeycap } from "../shortcutCatalog";

describe("ShortcutCheatsheetModal", () => {
  afterEach(() => {
    cleanup();
    vi.restoreAllMocks();
  });

  it("renders accessible dialog with all 5 shortcut categories", () => {
    render(<ShortcutCheatsheetModal isOpen onClose={vi.fn()} />);

    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(screen.getByText(i18n.t("shortcutsModal.title"))).toBeTruthy();
    expect(screen.getByText(i18n.t("shortcutsModal.groups.tools"))).toBeTruthy();
    expect(screen.getByText(i18n.t("shortcutsModal.groups.viewport"))).toBeTruthy();
    expect(screen.getByText(i18n.t("shortcutsModal.groups.canvas"))).toBeTruthy();
    expect(screen.getByText(i18n.t("shortcutsModal.groups.history"))).toBeTruthy();
    expect(screen.getByText(i18n.t("shortcutsModal.groups.ai"))).toBeTruthy();
  });

  it("formats platform-aware shortcut keycaps for macOS and Windows/Linux", () => {
    expect(formatShortcutKeycap("⌘K", true)).toBe("⌘K");
    expect(formatShortcutKeycap("⌘K", false)).toBe("Ctrl+K");
    expect(formatShortcutKeycap("⌘+", true)).toBe("⌘+");
    expect(formatShortcutKeycap("⌘+", false)).toBe("Ctrl +");
    expect(formatShortcutKeycap("⇧⌘Z", false)).toBe("Ctrl+Shift+Z");
    expect(formatShortcutKeycap("⌥", true)).toBe("⌥");
    expect(formatShortcutKeycap("⌥", false)).toBe("Alt");
    expect(formatShortcutKeycap("⌫", true)).toBe("⌫");
    expect(formatShortcutKeycap("⌫", false)).toBe("Del");
  });

  it("dismisses on Escape and ? and restores focus to previously focused element", () => {
    const rafSpy = vi.spyOn(window, "requestAnimationFrame").mockImplementation((cb) => {
      cb(0);
      return 1;
    });
    const onClose = vi.fn();

    const trigger = document.createElement("button");
    trigger.textContent = "Trigger";
    document.body.appendChild(trigger);
    trigger.focus();

    const { rerender } = render(<ShortcutCheatsheetModal isOpen onClose={onClose} />);
    expect(document.activeElement).toBe(
      screen.getByRole("button", { name: i18n.t("shortcutsModal.close") }),
    );

    fireEvent.keyDown(window, { key: "Escape" });
    expect(onClose).toHaveBeenCalledTimes(1);
    expect(document.activeElement).toBe(trigger);

    rerender(<ShortcutCheatsheetModal isOpen={false} onClose={onClose} />);
    trigger.focus();
    rerender(<ShortcutCheatsheetModal isOpen onClose={onClose} />);
    fireEvent.keyDown(window, { key: "?" });
    expect(onClose).toHaveBeenCalledTimes(2);
    expect(document.activeElement).toBe(trigger);

    trigger.remove();
    rafSpy.mockRestore();
  });

  it("switches cleanly to Command Palette on ⌘K without stacking", () => {
    const onClose = vi.fn();
    const onOpenCommandPalette = vi.fn();

    render(
      <ShortcutCheatsheetModal
        isOpen
        onClose={onClose}
        onOpenCommandPalette={onOpenCommandPalette}
      />,
    );

    fireEvent.keyDown(window, { key: "k", metaKey: true, repeat: true });
    expect(onOpenCommandPalette).not.toHaveBeenCalled();

    fireEvent.keyDown(window, { key: "k", metaKey: true });
    expect(onOpenCommandPalette).toHaveBeenCalledTimes(1);
    expect(onClose).not.toHaveBeenCalled();
  });
});
