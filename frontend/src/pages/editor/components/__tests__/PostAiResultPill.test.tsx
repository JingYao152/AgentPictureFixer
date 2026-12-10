import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../../i18n";
import { PostAiResultPill } from "../PostAiResultPill";

describe("PostAiResultPill", () => {
  afterEach(() => {
    cleanup();
  });

  it("prefetches baseline revision and triggers hold-compare, split, revert, and dismiss", () => {
    const onHoldCompareStart = vi.fn();
    const onHoldCompareEnd = vi.fn();
    const onPrefetchRevision = vi.fn();
    const onSplitCompare = vi.fn();
    const onRevert = vi.fn();
    const onDismiss = vi.fn();

    render(
      <PostAiResultPill
        beforeRevisionId="rev-3"
        isComparingPreview={false}
        isSplitView={false}
        isRevertDisabled={false}
        onHoldCompareStart={onHoldCompareStart}
        onHoldCompareEnd={onHoldCompareEnd}
        onPrefetchRevision={onPrefetchRevision}
        onSplitCompare={onSplitCompare}
        onRevert={onRevert}
        onDismiss={onDismiss}
      />,
    );

    expect(screen.getByTestId("post-ai-result-pill")).toBeTruthy();
    expect(onPrefetchRevision).toHaveBeenCalledWith("rev-3");

    const holdBtn = screen.getByRole("button", {
      name: i18n.t("agentBar.turnActions.holdCompare"),
    });
    fireEvent.pointerDown(holdBtn);
    expect(onHoldCompareStart).toHaveBeenCalledWith("rev-3");
    fireEvent.pointerUp(holdBtn);
    expect(onHoldCompareEnd).toHaveBeenCalledTimes(1);

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("agentBar.turnActions.splitCompare") }),
    );
    expect(onSplitCompare).toHaveBeenCalledWith("rev-3");

    fireEvent.click(
      screen.getByRole("button", { name: i18n.t("agentBar.turnActions.revertBeforeTurn") }),
    );
    expect(onRevert).toHaveBeenCalledWith("rev-3");

    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.postAiPill.dismiss") }));
    expect(onDismiss).toHaveBeenCalledTimes(1);
  });

  it("disables Hold to Compare in split view and disables Revert when guarded", () => {
    render(
      <PostAiResultPill
        beforeRevisionId="rev-3"
        isComparingPreview={false}
        isSplitView
        isRevertDisabled
        onHoldCompareStart={vi.fn()}
        onHoldCompareEnd={vi.fn()}
        onSplitCompare={vi.fn()}
        onRevert={vi.fn()}
        onDismiss={vi.fn()}
      />,
    );

    const holdBtn = screen.getByRole("button", {
      name: i18n.t("agentBar.turnActions.holdCompare"),
    }) as HTMLButtonElement;
    const revertBtn = screen.getByRole("button", {
      name: i18n.t("agentBar.turnActions.revertBeforeTurn"),
    }) as HTMLButtonElement;

    expect(holdBtn.disabled).toBe(true);
    expect(revertBtn.disabled).toBe(true);
  });

  it("ignores secondary pointer buttons and repeated keydown and ends compare on blur", () => {
    const onHoldCompareStart = vi.fn();
    const onHoldCompareEnd = vi.fn();

    render(
      <PostAiResultPill
        beforeRevisionId="rev-3"
        isComparingPreview={false}
        isSplitView={false}
        isRevertDisabled={false}
        onHoldCompareStart={onHoldCompareStart}
        onHoldCompareEnd={onHoldCompareEnd}
        onSplitCompare={vi.fn()}
        onRevert={vi.fn()}
        onDismiss={vi.fn()}
      />,
    );

    const holdBtn = screen.getByRole("button", {
      name: i18n.t("agentBar.turnActions.holdCompare"),
    });
    fireEvent.pointerDown(holdBtn, { button: 2 });
    expect(onHoldCompareStart).not.toHaveBeenCalled();

    fireEvent.keyDown(holdBtn, { key: " ", repeat: true });
    expect(onHoldCompareStart).not.toHaveBeenCalled();

    fireEvent.keyDown(holdBtn, { key: " ", repeat: false });
    expect(onHoldCompareStart).toHaveBeenCalledTimes(1);

    fireEvent.blur(holdBtn);
    expect(onHoldCompareEnd).toHaveBeenCalledTimes(1);
  });
});
