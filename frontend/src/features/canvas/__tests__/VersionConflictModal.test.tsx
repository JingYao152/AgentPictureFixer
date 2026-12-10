import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { VersionConflictModal } from "../VersionConflictModal";

describe("VersionConflictModal", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  afterEach(() => {
    cleanup();
  });

  it("renders nothing when closed", () => {
    const { container } = render(
      <VersionConflictModal isOpen={false} onKeepChanges={vi.fn()} onLoadLatest={vi.fn()} />,
    );

    expect(container.firstChild).toBeNull();
  });

  it("uses semantic theme tokens and invokes conflict resolution callbacks", () => {
    const onKeepChanges = vi.fn();
    const onLoadLatest = vi.fn();

    const { container } = render(
      <VersionConflictModal isOpen onKeepChanges={onKeepChanges} onLoadLatest={onLoadLatest} />,
    );

    const backdrop = container.firstChild as HTMLElement;
    expect(backdrop.className).toContain("bg-[var(--color-backdrop)]");
    expect(backdrop.className).not.toContain("bg-black/50");

    const dialog = screen.getByRole("dialog");
    expect(dialog.getAttribute("aria-modal")).toBe("true");
    expect(dialog.className).toContain("bg-[var(--color-glass-popover)]");
    expect(dialog.className).toContain("border-[var(--color-border)]");
    expect(dialog.className).not.toContain("bg-zinc-900/95");
    expect(dialog.className).not.toContain("border-white/10");

    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.keepMyChanges") }));
    expect(onKeepChanges).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.loadLatestVersion") }));
    expect(onLoadLatest).toHaveBeenCalledTimes(1);
  });
});
