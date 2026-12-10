import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { useViewportStore } from "../../../stores/useViewportStore";
import { setViewportWidth } from "../../../test/matchMedia";
import { StudioEditorPage } from "../StudioEditorPage";

const sdk = vi.hoisted(() => ({
  getSession: vi.fn(),
  listPlans: vi.fn(),
  listAgentMessages: vi.fn(),
  listRevisions: vi.fn(),
  readSelection: vi.fn(),
  getProviderCapabilities: vi.fn(),
  listStylePresets: vi.fn(),
  getRevisionTree: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  getSessionApiSessionsSessionIdGet: sdk.getSession,
  listPlansApiSessionsSessionIdPlansGet: sdk.listPlans,
  listAgentMessagesApiSessionsSessionIdAgentMessagesGet: sdk.listAgentMessages,
  listSessionRevisionsApiSessionsSessionIdRevisionsGet: sdk.listRevisions,
  readSelectionApiSessionsSessionIdSelectionGet: sdk.readSelection,
  getProviderCapabilitiesApiProvidersCapabilitiesGet: sdk.getProviderCapabilities,
  listStylePresetsApiStylePresetsGet: sdk.listStylePresets,
  getSessionRevisionTreeApiSessionsSessionIdRevisionsTreeGet: sdk.getRevisionTree,
}));

vi.mock("../../../features/canvas/CanvasStage", () => ({
  CanvasStage: ({ children }: { children?: ReactNode }) => (
    <div data-testid="canvas">{children}</div>
  ),
}));

vi.mock("../../../features/canvas/LayerRenderer", () => ({
  LayerRenderer: () => null,
}));

vi.mock("../../../features/canvas/BrushMaskLayer", () => ({
  BrushMaskLayer: () => null,
}));

vi.mock("../../../features/canvas/CommittedSelectionOverlay", () => ({
  CommittedSelectionOverlay: () => null,
}));

const SESSION_ID = "22222222-2222-2222-2222-222222222222";

const baseDocument = {
  schema_version: "1.0",
  canvas_width: 1200,
  canvas_height: 800,
  active_layer_id: "base",
  layers: [
    {
      id: "base",
      name: "Base Image",
      kind: "raster",
      role: "base",
      asset_id: "asset-base",
      z_index: 0,
    },
  ],
};

function makeSession() {
  return {
    id: SESSION_ID,
    user_id: "user-1",
    title: "Responsive Studio Test",
    source_asset_id: "asset-base",
    current_revision_id: "rev-0",
    candidate_asset_ids: [],
    created_at: "2026-01-01T00:00:00Z",
    updated_at: "2026-01-01T00:00:00Z",
    current_revision: {
      id: "rev-0",
      revision_number: 0,
      parent_revision_id: null,
      action_summary: "Canvas initialized",
      created_at: "2026-01-01T00:00:00Z",
    },
    document: baseDocument,
    original_document: baseDocument,
    asset_metadata: [],
  };
}

class MockEventSource {
  onopen: (() => void) | null = null;
  constructor() {
    queueMicrotask(() => this.onopen?.());
  }
  addEventListener() {}
  removeEventListener() {}
  close() {}
}

function renderEditor() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });

  return render(
    <QueryClientProvider client={queryClient}>
      <MemoryRouter initialEntries={[`/editor/${SESSION_ID}`]}>
        <Routes>
          <Route path="/editor/:sessionId" element={<StudioEditorPage />} />
        </Routes>
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("Studio responsive layout", () => {
  beforeEach(() => {
    vi.stubGlobal("EventSource", MockEventSource);
    useViewportStore.setState({
      zoom: 1,
      pan: { x: 0, y: 0 },
      selectedLayerId: "base",
      activeTool: "select",
      isComparing: false,
      isSplitView: false,
    });
    sdk.getSession.mockResolvedValue({ data: makeSession() });
    sdk.listPlans.mockResolvedValue({ data: [] });
    sdk.listAgentMessages.mockResolvedValue({ data: [] });
    sdk.listRevisions.mockResolvedValue({ data: [] });
    sdk.readSelection.mockResolvedValue({ data: null });
    sdk.getProviderCapabilities.mockResolvedValue({ data: { profile: "budget", tasks: [] } });
    sdk.listStylePresets.mockResolvedValue({ data: { presets: [] } });
    sdk.getRevisionTree.mockResolvedValue({ data: { nodes: [] } });
  });

  afterEach(() => {
    cleanup();
    vi.unstubAllGlobals();
    vi.clearAllMocks();
    setViewportWidth(1280);
  });

  it("preserves fixed 288px Inspector without toggle button on wide desktop viewports (>= 900px)", async () => {
    setViewportWidth(1440);
    const { container } = renderEditor();

    await waitFor(() => expect(screen.getByRole("tablist")).toBeTruthy());

    expect(screen.queryByTestId("topnav-inspector-toggle")).toBeNull();
    expect(screen.queryByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeNull();

    const inspector = container.querySelector(".studio-inspector");
    expect(inspector).toBeTruthy();
    expect(inspector?.className).toContain("w-[288px]");
  });

  it("collapses Inspector into a modal overlay drawer on narrow viewports (< 900px) with Escape, backdrop close, and CommandPalette mutual exclusion", async () => {
    setViewportWidth(768);
    renderEditor();

    const toggleButton = await screen.findByTestId("topnav-inspector-toggle");
    expect(toggleButton.getAttribute("aria-expanded")).toBe("false");
    expect(screen.queryByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeNull();

    // Open Inspector drawer
    fireEvent.click(toggleButton);
    expect(toggleButton.getAttribute("aria-expanded")).toBe("true");
    const drawer = screen.getByRole("dialog", { name: i18n.t("inspector.drawerLabel") });
    expect(drawer.getAttribute("aria-modal")).toBe("true");
    expect(drawer.className).toContain("z-50");

    // IME / defaultPrevented Escape does not dismiss drawer
    fireEvent.keyDown(window, { key: "Escape", isComposing: true });
    expect(screen.getByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeTruthy();

    // ⌘K from inside Inspector drawer switches to CommandPalette
    const closeBtn = screen.getByRole("button", { name: i18n.t("inspector.closeDrawer") });
    closeBtn.focus();
    fireEvent.keyDown(closeBtn, { key: "k", metaKey: true });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeNull(),
    );
    expect(screen.getByRole("dialog", { name: i18n.t("commandPalette.dialogLabel") })).toBeTruthy();

    // Close CommandPalette and re-open Inspector drawer
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: i18n.t("commandPalette.dialogLabel") }),
      ).toBeNull(),
    );
    fireEvent.click(toggleButton);
    expect(screen.getByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeTruthy();

    // Close via Escape
    fireEvent.keyDown(window, { key: "Escape" });
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeNull(),
    );
    expect(toggleButton.getAttribute("aria-expanded")).toBe("false");

    // Re-open and close via backdrop click
    fireEvent.click(toggleButton);
    const backdrop = screen.getByTestId("inspector-drawer-backdrop");
    fireEvent.click(backdrop);
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeNull(),
    );

    // Mutual exclusion with StudioCommandPalette
    fireEvent.click(toggleButton);
    expect(screen.getByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeTruthy();

    const paletteBtn = screen.getByRole("button", { name: i18n.t("layout.topNav.commandPalette") });
    fireEvent.click(paletteBtn);
    await waitFor(() =>
      expect(screen.queryByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeNull(),
    );
    expect(screen.getByRole("dialog", { name: i18n.t("commandPalette.dialogLabel") })).toBeTruthy();

    // Opening Inspector drawer closes CommandPalette
    fireEvent.click(toggleButton);
    await waitFor(() =>
      expect(
        screen.queryByRole("dialog", { name: i18n.t("commandPalette.dialogLabel") }),
      ).toBeNull(),
    );
    expect(screen.getByRole("dialog", { name: i18n.t("inspector.drawerLabel") })).toBeTruthy();
  });

  it("renders fluid AgentBar, compact Toolbox, icon-only Compare, and right-anchored BottomBar for mobile (< 600px)", async () => {
    setViewportWidth(390);
    const { container } = renderEditor();

    await screen.findByTestId("topnav-inspector-toggle");

    const bottomDock = screen.getByTestId("studio-bottom-dock");
    expect(bottomDock.className).toContain("bottom-14");

    const promptIsland = container.querySelector(".studio-prompt");
    expect(promptIsland?.className).toContain("w-[calc(100vw-24px)]");
    expect(promptIsland?.className).toContain("min-[600px]:min-w-[480px]");
    expect(promptIsland?.className).toContain("max-w-[600px]");

    const promptInput = screen.getByPlaceholderText(i18n.t("agentBar.placeholder"));
    expect(promptInput.className).toContain("text-sm");

    const compareIsland = container.querySelector(".studio-compare-btn");
    expect(compareIsland?.className).toContain("left-3");
    const compareBtn = screen.getByRole("button", { name: i18n.t("editor.compare") });
    expect(compareBtn.querySelector("span")?.className).toContain("hidden md:inline");

    const bottomBar = container.querySelector(".studio-bottom");
    expect(bottomBar?.className).toContain("right-3");
    expect(bottomBar?.className).toContain("sm:left-1/2");

    const toolbox = container.querySelector(".studio-tools");
    expect(toolbox?.className).toContain("left-3");
    expect(toolbox?.className).toContain("p-1");
    expect(toolbox?.className).toContain("gap-1");
  });
});
