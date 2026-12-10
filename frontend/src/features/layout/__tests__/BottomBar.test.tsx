import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { useViewportStore } from "../../../stores/useViewportStore";
import { BottomBar } from "../BottomBar";

describe("BottomBar", () => {
  beforeEach(() => {
    useViewportStore.setState({ zoom: 0.73 });
  });

  afterEach(() => {
    cleanup();
    useViewportStore.setState({ zoom: 1 });
  });

  it("displays non-preset zoom once inside the custom glass combobox without a native select", () => {
    const { container } = render(<BottomBar />);

    expect(container.querySelector("select")).toBeNull();
    expect(screen.getAllByText("73%")).toHaveLength(1);
    const trigger = screen.getByRole("combobox", { name: i18n.t("bottomBar.zoomPreset") });
    expect(trigger.textContent).toContain("73%");
  });

  it("updates zoom when picking a preset or fit", () => {
    const onZoomToFit = vi.fn();
    render(<BottomBar onZoomToFit={onZoomToFit} />);

    const trigger = screen.getByRole("combobox", { name: i18n.t("bottomBar.zoomPreset") });
    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("option", { name: "100%" }));
    expect(useViewportStore.getState().zoom).toBe(1);

    fireEvent.click(trigger);
    fireEvent.click(screen.getByRole("option", { name: i18n.t("bottomBar.fit") }));
    expect(onZoomToFit).toHaveBeenCalledTimes(1);
  });

  it("renders responsive shortcuts trigger button when onOpenShortcuts is provided", () => {
    const onOpenShortcuts = vi.fn();
    render(<BottomBar onOpenShortcuts={onOpenShortcuts} />);

    const btn = screen.getByRole("button", { name: i18n.t("bottomBar.shortcuts") });
    expect(btn.className).toContain("hidden");
    expect(btn.className).toContain("sm:inline-flex");
    fireEvent.click(btn);
    expect(onOpenShortcuts).toHaveBeenCalledTimes(1);
  });
});
