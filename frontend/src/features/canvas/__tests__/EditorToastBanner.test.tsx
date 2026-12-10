import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { EditorToastBanner } from "../EditorToastBanner";

describe("EditorToastBanner", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  afterEach(() => {
    cleanup();
  });

  it("renders role=alert with danger semantic tokens when tone is error", () => {
    const onDismiss = vi.fn();
    render(<EditorToastBanner text="Upload failed" tone="error" onDismiss={onDismiss} />);

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toContain("Upload failed");
    expect(alert.className).toContain("bg-[var(--color-danger-surface)]");
    expect(alert.className).toContain("text-[var(--color-danger-text)]");

    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.dismissNotice") }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("renders an output status region and visually distinguishes status vs info tones", () => {
    const { rerender } = render(
      <EditorToastBanner text="Saved revision" tone="status" onDismiss={vi.fn()} />,
    );

    const statusEl = screen.getByRole("status");
    expect(statusEl.tagName).toBe("OUTPUT");
    expect(statusEl.className).toContain("border-[var(--color-border)]");
    expect(statusEl.className).toContain("text-[var(--color-text-primary)]");

    rerender(<EditorToastBanner text="Tip: hold Shift" tone="info" onDismiss={vi.fn()} />);

    const infoEl = screen.getByRole("status");
    expect(infoEl.tagName).toBe("OUTPUT");
    expect(infoEl.className).toContain("border-[var(--color-accent-blue)]/40");
    expect(infoEl.className).toContain("text-[var(--color-accent-blue)]");
  });
});
