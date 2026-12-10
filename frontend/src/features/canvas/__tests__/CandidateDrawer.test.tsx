import { cleanup, fireEvent, render, screen, within } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { CandidateDrawer } from "../CandidateDrawer";

describe("CandidateDrawer", () => {
  afterEach(() => {
    cleanup();
  });

  it("previews an unobstructed candidate without mutating and commits only on explicit action", () => {
    const onSelectCandidate = vi.fn();
    const onInsertCandidate = vi.fn();
    const candidates = [{ id: "cand-1", url: "/api/assets/cand-1" }];

    render(
      <CandidateDrawer
        docked
        candidates={candidates}
        onSelectCandidate={onSelectCandidate}
        onInsertCandidate={onInsertCandidate}
        onClose={() => {}}
      />,
    );

    expect(screen.getByTestId("candidate-drawer").className).toContain("pointer-events-auto");

    // Thumbnail button contains only the image, without overlapping action labels.
    const thumbButton = screen
      .getByAltText(i18n.t("candidateDrawer.candidateAlt", { index: 1 }))
      .closest("button");
    expect(thumbButton?.textContent?.trim()).toBe("");

    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("candidateDrawer.previewCandidate", { index: 1 }),
      }),
    );

    const dialog = screen.getByRole("dialog", { name: i18n.t("candidateDrawer.previewTitle") });
    expect(dialog).toBeTruthy();
    expect(onSelectCandidate).not.toHaveBeenCalled();
    expect(onInsertCandidate).not.toHaveBeenCalled();

    fireEvent.click(
      within(dialog).getByRole("button", { name: i18n.t("candidateDrawer.insertAsLayer") }),
    );
    expect(onInsertCandidate).toHaveBeenCalledWith(candidates[0]);
    expect(screen.queryByRole("dialog")).toBeNull();
  });
});
