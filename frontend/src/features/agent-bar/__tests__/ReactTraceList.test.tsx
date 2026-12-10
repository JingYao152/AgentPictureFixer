import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { ReactTraceList } from "../ReactTraceList";

describe("ReactTraceList", () => {
  afterEach(() => {
    cleanup();
  });

  it("renders nothing when steps are empty", () => {
    const { container } = render(<ReactTraceList steps={[]} />);
    expect(container.firstChild).toBeNull();
  });

  it("renders localized step titles, param summaries, status, revision, observation, and stop reason", () => {
    render(
      <ReactTraceList
        stopReason="async_handoff"
        steps={[
          {
            iteration: 1,
            tool: "adjust_color",
            params_summary: { exposure: 0.2 },
            status: "succeeded",
            revision_id: "rev-1",
            revision_number: 1,
            observation: "Exposure brightened by +0.20",
          },
          {
            iteration: 2,
            tool: "remove_background",
            status: "handoff",
            observation: "Handed off to execution plan",
          },
        ]}
      />,
    );

    expect(screen.getByText(i18n.t("agentBar.reactTrace.title"))).toBeTruthy();
    expect(screen.getByText(i18n.t("agentBar.stopReason.async_handoff"))).toBeTruthy();
    expect(screen.getByText(i18n.t("planReview.toolTitles.adjust_color"))).toBeTruthy();
    expect(screen.getByText(i18n.t("planReview.toolTitles.remove_background"))).toBeTruthy();
    expect(screen.queryByText("adjust_color")).toBeNull();
    expect(screen.queryByText("remove_background")).toBeNull();
    expect(screen.getByText(`${i18n.t("inspector.exposure")} +0.2`)).toBeTruthy();
    expect(screen.getByText(i18n.t("agentBar.reactTrace.status.succeeded"))).toBeTruthy();
    expect(screen.getByText(i18n.t("agentBar.reactTrace.status.handoff"))).toBeTruthy();
    expect(screen.getByText(i18n.t("agentBar.reactTrace.revision", { number: 1 }))).toBeTruthy();
    expect(screen.getByText("Exposure brightened by +0.20")).toBeTruthy();
  });

  it("expands truncated long observations and triggers revision compare/revert actions", () => {
    const onCompareRevision = vi.fn();
    const onRevertRevision = vi.fn();
    const longObservation = "A".repeat(120);

    render(
      <ReactTraceList
        onCompareRevision={onCompareRevision}
        onRevertRevision={onRevertRevision}
        steps={[
          {
            iteration: 1,
            tool: "adjust_color",
            status: "succeeded",
            revision_id: "rev-1",
            revision_number: 1,
            observation: longObservation,
          },
        ]}
      />,
    );

    const toggle = screen.getByRole("button", { name: i18n.t("agentBar.reactTrace.showMore") });
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    fireEvent.click(toggle);
    expect(
      screen.getByRole("button", { name: i18n.t("agentBar.reactTrace.showLess") }),
    ).toBeTruthy();

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("agentBar.reactTrace.revision", { number: 1 }) }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("agentBar.reactTrace.compareRevision") }),
    );
    expect(onCompareRevision).toHaveBeenCalledWith("rev-1");

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("agentBar.reactTrace.revision", { number: 1 }) }),
    );
    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("agentBar.reactTrace.revertRevision") }),
    );
    expect(onRevertRevision).toHaveBeenCalledWith("rev-1");
  });
});
