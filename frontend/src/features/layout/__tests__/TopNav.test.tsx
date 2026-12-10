import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { RevisionSummary } from "../../../api/generated/types.gen";
import i18n from "../../../i18n";
import { TopNav } from "../TopNav";

const REVISIONS: RevisionSummary[] = [
  {
    id: "rev-0",
    revision_number: 0,
    parent_revision_id: null,
    action_summary: "Canvas initialized",
    created_at: "2026-01-01T00:00:00Z",
  },
  {
    id: "rev-1",
    revision_number: 1,
    parent_revision_id: "rev-0",
    action_summary: "Brighten exposure",
    created_at: "2026-01-01T00:01:00Z",
  },
];

describe("TopNav connection status", () => {
  afterEach(() => {
    cleanup();
  });

  it("shows no status copy while connected", () => {
    render(<TopNav isConnected />);

    expect(screen.queryByRole("status")).toBeNull();
  });

  it("surfaces a disconnected status pill with visible text", () => {
    render(<TopNav isConnected={false} />);

    const status = screen.getByRole("status", { name: i18n.t("layout.topNav.disconnected") });
    expect(status).toBeTruthy();
    expect(status.textContent).toContain(i18n.t("layout.topNav.disconnected"));
  });

  it("renders a manual retry button when connectionState is degraded", () => {
    const onRetryConnection = vi.fn();
    render(
      <TopNav
        isConnected={false}
        connectionState="degraded"
        onRetryConnection={onRetryConnection}
      />,
    );

    const retryButton = screen.getByRole("button", {
      name: i18n.t("layout.topNav.connectionDegraded"),
    });
    fireEvent.click(retryButton);
    expect(onRetryConnection).toHaveBeenCalledTimes(1);
  });

  it("supports inline session title rename on Enter and blur and cancels on Escape", () => {
    const onRenameTitle = vi.fn();
    render(<TopNav isConnected title="Original Title" onRenameTitle={onRenameTitle} />);

    fireEvent.click(screen.getByRole("button", { name: "Original Title" }));
    const input = screen.getByRole("textbox", {
      name: i18n.t("layout.topNav.sessionTitleInput"),
    }) as HTMLInputElement;
    expect(input.value).toBe("Original Title");

    fireEvent.change(input, { target: { value: "  Updated Title  " } });
    fireEvent.keyDown(input, { key: "Enter" });
    expect(onRenameTitle).toHaveBeenCalledWith("Updated Title");

    fireEvent.click(screen.getByRole("button", { name: "Original Title" }));
    const secondInput = screen.getByRole("textbox", {
      name: i18n.t("layout.topNav.sessionTitleInput"),
    });
    fireEvent.change(secondInput, { target: { value: "Cancelled Title" } });
    fireEvent.keyDown(secondInput, { key: "Escape" });
    fireEvent.blur(secondInput);
    expect(onRenameTitle).toHaveBeenCalledTimes(1);
  });

  it("triggers onCompareRevision from the history popover", () => {
    const onCompareRevision = vi.fn();
    render(
      <TopNav
        isConnected
        revisions={REVISIONS}
        currentRevisionId="rev-1"
        onCompareRevision={onCompareRevision}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: i18n.t("layout.topNav.history") }));
    fireEvent.click(
      screen.getByRole("button", { name: `${i18n.t("layout.topNav.compareRevision")} #0` }),
    );
    expect(onCompareRevision).toHaveBeenCalledWith("rev-0");
  });

  it("opens the revision history popover and triggers onRevertRevision", async () => {
    const onOpenHistory = vi.fn();
    const onRevertRevision = vi.fn();

    render(
      <TopNav
        isConnected
        revisions={REVISIONS}
        currentRevisionId="rev-1"
        onOpenHistory={onOpenHistory}
        onRevertRevision={onRevertRevision}
      />,
    );

    const historyButton = screen.getByRole("button", { name: i18n.t("layout.topNav.history") });
    fireEvent.click(historyButton);
    expect(onOpenHistory).toHaveBeenCalledTimes(1);
    expect(historyButton.getAttribute("aria-expanded")).toBe("true");

    const region = screen.getByRole("region", { name: i18n.t("layout.topNav.historyTitle") });
    expect(region).toBeTruthy();
    expect(screen.getByText("#1")).toBeTruthy();
    expect(screen.getByText("Brighten exposure")).toBeTruthy();
    expect(screen.getByText(i18n.t("layout.topNav.currentRevision"))).toBeTruthy();
    expect(screen.getByText("#0")).toBeTruthy();
    expect(screen.getByText("Canvas initialized")).toBeTruthy();

    const rev0Button = screen.getByText("Canvas initialized").closest("button");
    expect(rev0Button).toBeTruthy();
    if (rev0Button) {
      fireEvent.click(rev0Button);
    }

    expect(onRevertRevision).toHaveBeenCalledWith("rev-0");
    expect(historyButton.getAttribute("aria-expanded")).toBe("false");
    await waitFor(() =>
      expect(
        screen.queryByRole("region", { name: i18n.t("layout.topNav.historyTitle") }),
      ).toBeNull(),
    );
  });

  it("renders saving, saved, and failed save states and retries a failure", () => {
    const onRetrySave = vi.fn();
    const { rerender } = render(<TopNav isConnected saveStatus="saving" />);

    expect(screen.getByRole("status", { name: i18n.t("layout.topNav.saveSaving") })).toBeTruthy();

    rerender(<TopNav isConnected saveStatus="saved" />);
    expect(screen.getByRole("status", { name: i18n.t("layout.topNav.saveSaved") })).toBeTruthy();

    rerender(<TopNav isConnected saveStatus="failed" onRetrySave={onRetrySave} />);
    expect(screen.getByRole("status", { name: i18n.t("layout.topNav.saveFailed") })).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: i18n.t("layout.topNav.saveRetry") }));
    expect(onRetrySave).toHaveBeenCalledTimes(1);
  });

  it("shows historyError when isRevisionsError is true and not loading", () => {
    render(<TopNav isConnected isRevisionsError onOpenHistory={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: i18n.t("layout.topNav.history") }));

    const alert = screen.getByRole("alert");
    expect(alert.textContent).toBe(i18n.t("layout.topNav.historyError"));
    expect(screen.queryByText(i18n.t("layout.topNav.historyEmpty"))).toBeNull();
  });

  it("shows loading indicator instead of historyError while revisions are loading", () => {
    render(<TopNav isConnected isRevisionsLoading isRevisionsError onOpenHistory={vi.fn()} />);

    fireEvent.click(screen.getByRole("button", { name: i18n.t("layout.topNav.history") }));

    expect(screen.getByText(i18n.t("layout.topNav.historyLoading"))).toBeTruthy();
    expect(screen.queryByText(i18n.t("layout.topNav.historyError"))).toBeNull();
  });
});
