import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { SplitCompareOverlay } from "../SplitCompareOverlay";

describe("SplitCompareOverlay", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  afterEach(() => {
    cleanup();
  });

  it("renders nothing when split view is inactive and not loading", () => {
    const { container } = render(
      <SplitCompareOverlay
        showsSplit={false}
        isLoading={false}
        splitOptions={[]}
        splitRatio={0.5}
        onSelectRevision={vi.fn()}
        onDividerPointerDown={vi.fn()}
        onDividerPointerMove={vi.fn()}
        onDividerPointerUp={vi.fn()}
        onDividerKeyDown={vi.fn()}
      />,
    );

    expect(container.firstChild).toBeNull();
  });

  it("renders loading pill when comparison revision is loading", () => {
    render(
      <SplitCompareOverlay
        showsSplit={false}
        isLoading
        splitOptions={[]}
        splitRatio={0.5}
        onSelectRevision={vi.fn()}
        onDividerPointerDown={vi.fn()}
        onDividerPointerMove={vi.fn()}
        onDividerPointerUp={vi.fn()}
        onDividerKeyDown={vi.fn()}
      />,
    );

    expect(screen.getByText(i18n.t("editor.compareLoading"))).toBeTruthy();
  });

  it("renders focus-visible divider with ARIA attributes and triggers keyboard and revision callbacks", () => {
    const onSelectRevision = vi.fn();
    const onDividerKeyDown = vi.fn();
    const onDividerPointerDown = vi.fn();

    render(
      <SplitCompareOverlay
        showsSplit
        isLoading={false}
        parentRevisionNumber={2}
        currentRevisionNumber={4}
        originalRevisionId="rev-1"
        currentRevisionId="rev-4"
        activeSplitLeftRevisionId="rev-2"
        splitOptions={[
          { value: "rev-1", label: "#1 Original" },
          { value: "rev-2", label: "#2 Color" },
        ]}
        splitRatio={0.42}
        onSelectRevision={onSelectRevision}
        onDividerPointerDown={onDividerPointerDown}
        onDividerPointerMove={vi.fn()}
        onDividerPointerUp={vi.fn()}
        onDividerKeyDown={onDividerKeyDown}
      />,
    );

    const divider = screen.getByRole("separator", { name: i18n.t("editor.compareDivider") });
    expect(divider.getAttribute("tabindex")).toBe("0");
    expect(divider.getAttribute("aria-valuenow")).toBe("42");
    expect(divider.className).toContain("focus-visible:ring-2");
    expect(divider.className).toContain("focus-visible:ring-[var(--color-accent-blue)]");

    fireEvent.keyDown(divider, { key: "ArrowLeft" });
    expect(onDividerKeyDown).toHaveBeenCalledTimes(1);

    fireEvent.pointerDown(divider.parentElement as HTMLElement);
    expect(onDividerPointerDown).toHaveBeenCalledTimes(1);

    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.compareOriginalPreset") }));
    expect(onSelectRevision).toHaveBeenCalledWith("rev-1");
  });
});
