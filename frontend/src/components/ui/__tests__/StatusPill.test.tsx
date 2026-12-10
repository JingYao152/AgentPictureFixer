import { cleanup, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it } from "vitest";
import { StatusPill, type StatusPillTone } from "../StatusPill";

describe("StatusPill", () => {
  afterEach(() => {
    cleanup();
  });

  const toneExpectations: readonly [StatusPillTone, string, string][] = [
    ["neutral", "bg-[var(--color-surface-muted)]", "text-[var(--color-text-secondary)]"],
    ["info", "bg-[var(--color-accent-blue)]/15", "text-[var(--color-accent-blue)]"],
    ["success", "bg-[var(--color-success-surface)]", "text-[var(--color-success-text)]"],
    ["warning", "bg-[var(--color-warning-surface)]", "text-[var(--color-warning-text)]"],
    ["danger", "bg-[var(--color-danger-surface)]", "text-[var(--color-danger-text)]"],
  ];

  it.each(toneExpectations)(
    "renders %s tone with semantic CSS token classes",
    (tone, expectedBg, expectedText) => {
      render(
        <StatusPill tone={tone} data-testid={`pill-${tone}`}>
          Status {tone}
        </StatusPill>,
      );

      const pill = screen.getByTestId(`pill-${tone}`);
      expect(pill.textContent).toBe(`Status ${tone}`);
      expect(pill.className).toContain(expectedBg);
      expect(pill.className).toContain(expectedText);
    },
  );

  it("defaults to neutral tone when tone prop is omitted", () => {
    render(<StatusPill data-testid="pill-default">Pending</StatusPill>);
    const pill = screen.getByTestId("pill-default");
    expect(pill.textContent).toBe("Pending");
    expect(pill.className).toContain("bg-[var(--color-surface-muted)]");
    expect(pill.className).toContain("text-[var(--color-text-secondary)]");
  });

  it("renders optional icon alongside label and merges custom className", () => {
    render(
      <StatusPill
        tone="info"
        icon={<svg data-testid="pill-icon" aria-hidden="true" />}
        className="text-[11px]"
        data-testid="pill-with-icon"
      >
        Running
      </StatusPill>,
    );

    const pill = screen.getByTestId("pill-with-icon");
    expect(screen.getByTestId("pill-icon")).toBeTruthy();
    expect(pill.textContent).toContain("Running");
    expect(pill.className).toContain("text-[11px]");
  });
});
