import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { RevisionTreeResponse, SessionDetailResponse } from "../../../api/generated/types.gen";
import i18n from "../../../i18n";
import { VersionTreePanel } from "../VersionTreePanel";

const sdk = vi.hoisted(() => ({
  getTree: vi.fn(),
  checkout: vi.fn(),
  forkBranch: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  getSessionRevisionTreeApiSessionsSessionIdRevisionsTreeGet: sdk.getTree,
  checkoutSessionRevisionApiSessionsSessionIdRevisionsRevisionIdCheckoutPost: sdk.checkout,
  forkSessionRevisionBranchApiSessionsSessionIdRevisionsRevisionIdBranchPost: sdk.forkBranch,
}));

const sampleTree: RevisionTreeResponse = {
  active_revision_id: "rev-2",
  active_branch: "main",
  branches: [
    {
      name: "main",
      head_revision_id: "rev-2",
      head_revision_number: 2,
      root_revision_id: "rev-0",
      revision_count: 2,
      is_active: true,
    },
    {
      name: "warm-tone",
      head_revision_id: "rev-3",
      head_revision_number: 3,
      root_revision_id: "rev-3",
      revision_count: 1,
      is_active: false,
    },
  ],
  nodes: [
    {
      id: "rev-0",
      revision_number: 0,
      parent_revision_id: null,
      branch_name: "main",
      is_branch_root: false,
      action_summary: "Canvas initialized",
      created_at: "2026-11-30T10:00:00Z",
      children_ids: ["rev-2", "rev-3"],
    },
    {
      id: "rev-2",
      revision_number: 2,
      parent_revision_id: "rev-0",
      branch_name: "main",
      is_branch_root: false,
      action_summary: "Brighten exposure",
      created_at: "2026-11-30T10:02:00Z",
      children_ids: [],
    },
    {
      id: "rev-3",
      revision_number: 3,
      parent_revision_id: "rev-0",
      branch_name: "warm-tone",
      is_branch_root: true,
      action_summary: "Branched warm-tone",
      created_at: "2026-11-30T10:03:00Z",
      children_ids: [],
    },
  ],
};

function renderPanel(onSessionSwitched = vi.fn()) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <VersionTreePanel
        sessionId="session-1"
        currentRevisionId="rev-2"
        onSessionSwitched={onSessionSwitched}
      />
    </QueryClientProvider>,
  );
  return { onSessionSwitched };
}

describe("VersionTreePanel", () => {
  beforeEach(() => {
    sdk.getTree.mockReset();
    sdk.checkout.mockReset();
    sdk.forkBranch.mockReset();
    sdk.getTree.mockResolvedValue({ data: sampleTree });
  });

  afterEach(() => {
    cleanup();
  });

  it("renders branches and marks the active revision with aria-current='true'", async () => {
    renderPanel();

    expect(await screen.findByTestId("version-tree-panel")).toBeTruthy();
    const activeBtn = screen.getByRole("button", { name: /^#2/i });
    expect(activeBtn.getAttribute("aria-current")).toBe("true");

    const inactiveBtn = screen.getByRole("button", { name: /^#3/i });
    expect(inactiveBtn.getAttribute("aria-current")).toBeNull();
  });

  it("supports keyboard navigation and Enter to checkout another revision", async () => {
    const switchedSession = {
      id: "session-1",
      current_revision_id: "rev-3",
      document: { canvas_width: 1080, canvas_height: 1080, layers: [] },
    } as unknown as SessionDetailResponse;
    sdk.checkout.mockResolvedValue({ data: switchedSession });
    const { onSessionSwitched } = renderPanel();

    await screen.findByTestId("version-tree-panel");
    const node3Btn = screen.getByRole("button", { name: /^#3/i });
    const node2Btn = screen.getByRole("button", { name: /^#2/i });

    node3Btn.focus();
    fireEvent.keyDown(node3Btn, { key: "ArrowDown" });
    expect(document.activeElement).toBe(node2Btn);

    fireEvent.keyDown(node2Btn, { key: "ArrowUp" });
    expect(document.activeElement).toBe(node3Btn);

    fireEvent.keyDown(node3Btn, { key: "Enter" });
    await waitFor(() => {
      expect(sdk.checkout).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { session_id: "session-1", revision_id: "rev-3" },
        }),
      );
      expect(onSessionSwitched).toHaveBeenCalledWith(switchedSession);
    });
  });

  it("forks a new named branch from a revision node", async () => {
    const forkedSession = {
      id: "session-1",
      current_revision_id: "rev-4",
      document: { canvas_width: 1080, canvas_height: 1080, layers: [] },
    } as unknown as SessionDetailResponse;
    sdk.forkBranch.mockResolvedValue({ data: forkedSession });
    const { onSessionSwitched } = renderPanel();

    await screen.findByTestId("version-tree-panel");
    const forkTrigger = screen.getByRole("button", {
      name: `${i18n.t("versionTree.forkBranch")} #0`,
    });
    fireEvent.click(forkTrigger);

    const input = screen.getByPlaceholderText(i18n.t("versionTree.branchNamePlaceholder"));
    fireEvent.change(input, { target: { value: "cool-look" } });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("versionTree.confirmFork") }));

    await waitFor(() => {
      expect(sdk.forkBranch).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { session_id: "session-1", revision_id: "rev-0" },
          body: { branch_name: "cool-look" },
        }),
      );
      expect(onSessionSwitched).toHaveBeenCalledWith(forkedSession);
    });
  });

  it("uses valid color-mix styles and py-0.5 spacing without invalid hex suffixes", async () => {
    renderPanel();
    const panel = await screen.findByTestId("version-tree-panel");
    expect(panel.innerHTML).not.toContain("py-0.2");
    expect(panel.innerHTML).not.toContain(")22");
    expect(panel.innerHTML).toContain("color-mix(in srgb,");
  });

  it("sends post-flush expectedRevisionId and prevents concurrent clicks while flushing", async () => {
    const switchedSession = {
      id: "session-1",
      current_revision_id: "rev-3",
      document: { canvas_width: 1080, canvas_height: 1080, layers: [] },
    } as unknown as SessionDetailResponse;
    sdk.checkout.mockResolvedValue({ data: switchedSession });

    let resolveGuard!: (res: { proceed: boolean; expectedRevisionId?: string | null }) => void;
    const onBeforeBranchSwitch = vi.fn(
      () =>
        new Promise<{ proceed: boolean; expectedRevisionId?: string | null }>((resolve) => {
          resolveGuard = resolve;
        }),
    );

    const client = new QueryClient({ defaultOptions: { queries: { retry: false } } });
    render(
      <QueryClientProvider client={client}>
        <VersionTreePanel
          sessionId="session-1"
          currentRevisionId="rev-2"
          onBeforeBranchSwitch={onBeforeBranchSwitch}
        />
      </QueryClientProvider>,
    );

    await screen.findByTestId("version-tree-panel");
    const node3Btn = screen.getByRole("button", { name: /^#3/i });

    // Rapid double-click while flush guard is pending should only invoke guard once
    fireEvent.click(node3Btn);
    fireEvent.click(node3Btn);
    expect(onBeforeBranchSwitch).toHaveBeenCalledTimes(1);

    resolveGuard({ proceed: true, expectedRevisionId: "rev-2-flushed" });
    await waitFor(() => {
      expect(sdk.checkout).toHaveBeenCalledTimes(1);
      expect(sdk.checkout).toHaveBeenCalledWith(
        expect.objectContaining({
          path: { session_id: "session-1", revision_id: "rev-3" },
          body: { expected_revision_id: "rev-2-flushed" },
        }),
      );
    });
  });
});
