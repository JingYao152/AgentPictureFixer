import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor, within } from "@testing-library/react";
import type { ReactNode } from "react";
import { MemoryRouter, Route, Routes } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { useViewportStore } from "../../../stores/useViewportStore";
import { StudioEditorPage } from "../StudioEditorPage";

const sdk = vi.hoisted(() => ({
  getSession: vi.fn(),
  createPlan: vi.fn(),
  confirmPlan: vi.fn(),
  cancelPlan: vi.fn(),
  retryPlan: vi.fn(),
  listPlans: vi.fn(),
  listAgentMessages: vi.fn(),
  createAgentTurn: vi.fn(),
  listRevisions: vi.fn(),
  getRevision: vi.fn(),
  revertRevision: vi.fn(),
  selectCandidate: vi.fn(),
  updateSession: vi.fn(),
  readSelection: vi.fn(),
  commitSelection: vi.fn(),
  undoSelection: vi.fn(),
  redoSelection: vi.fn(),
  clearSelection: vi.fn(),
  segmentPoint: vi.fn(),
  uploadAsset: vi.fn(),
  getProviderCapabilities: vi.fn(),
  executeTool: vi.fn(),
  cancelToolRun: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  getSessionApiSessionsSessionIdGet: sdk.getSession,
  createPlanApiSessionsSessionIdPlansPost: sdk.createPlan,
  confirmPlanApiSessionsSessionIdPlansPlanIdConfirmPost: sdk.confirmPlan,
  cancelPlanApiSessionsSessionIdPlansPlanIdCancelPost: sdk.cancelPlan,
  retryPlanApiSessionsSessionIdPlansPlanIdRetryPost: sdk.retryPlan,
  listPlansApiSessionsSessionIdPlansGet: sdk.listPlans,
  listAgentMessagesApiSessionsSessionIdAgentMessagesGet: sdk.listAgentMessages,
  createAgentTurnApiSessionsSessionIdAgentTurnsPost: sdk.createAgentTurn,
  listSessionRevisionsApiSessionsSessionIdRevisionsGet: sdk.listRevisions,
  getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet: sdk.getRevision,
  revertSessionRevisionApiSessionsSessionIdRevisionsRevisionIdRevertPost: sdk.revertRevision,
  selectCandidateApiSessionsSessionIdSelectCandidatePost: sdk.selectCandidate,
  updateSessionApiSessionsSessionIdPatch: sdk.updateSession,
  readSelectionApiSessionsSessionIdSelectionGet: sdk.readSelection,
  commitSelectionApiSessionsSessionIdSelectionPost: sdk.commitSelection,
  undoSelectionApiSessionsSessionIdSelectionUndoPost: sdk.undoSelection,
  redoSelectionApiSessionsSessionIdSelectionRedoPost: sdk.redoSelection,
  clearSelectionApiSessionsSessionIdSelectionDelete: sdk.clearSelection,
  segmentPointApiSessionsSessionIdSegmentPointPost: sdk.segmentPoint,
  uploadAssetApiAssetsUploadPost: sdk.uploadAsset,
  getProviderCapabilitiesApiProvidersCapabilitiesGet: sdk.getProviderCapabilities,
  executeToolApiSessionsSessionIdExecuteToolPost: sdk.executeTool,
  cancelToolRunApiToolRunsRunIdCancelPost: sdk.cancelToolRun,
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

const SESSION_ID = "11111111-1111-1111-1111-111111111111";

const baseDocument = {
  schema_version: "1.0",
  canvas_width: 1024,
  canvas_height: 1024,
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

function makeSession(candidateIds: string[] = []) {
  return {
    id: SESSION_ID,
    user_id: "user-1",
    title: "Test Session",
    source_asset_id: "asset-base",
    current_revision_id: "rev-0",
    candidate_asset_ids: candidateIds,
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

function makeSplitSession() {
  return {
    ...makeSession(),
    current_revision_id: "rev-1",
    current_revision: {
      id: "rev-1",
      revision_number: 1,
      parent_revision_id: "rev-0",
      action_summary: "Brighten exposure",
      created_at: "2026-01-01T00:01:00Z",
    },
  };
}

function makeParentRevisionDetail() {
  return {
    revision: {
      id: "rev-0",
      revision_number: 0,
      parent_revision_id: null,
      action_summary: "Canvas initialized",
      created_at: "2026-01-01T00:00:00Z",
    },
    document: {
      ...baseDocument,
      canvas_width: 800,
      canvas_height: 600,
    },
    asset_metadata: [],
  };
}

let lastEventSource: MockEventSource | null = null;

class MockEventSource {
  onopen: (() => void) | null = null;
  private listeners = new Map<string, Array<(evt: Event) => void>>();

  constructor() {
    lastEventSource = this;
    queueMicrotask(() => this.onopen?.());
  }

  addEventListener(type: string, listener: (evt: Event) => void) {
    const existing = this.listeners.get(type) ?? [];
    this.listeners.set(type, [...existing, listener]);
  }

  removeEventListener() {}

  close() {}

  emit(type: string, payload: unknown) {
    const event = new MessageEvent(type, { data: JSON.stringify(payload) });
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }

  disconnect() {
    const event = new Event("error");
    for (const listener of this.listeners.get("error") ?? []) {
      listener(event);
    }
  }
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

async function waitForReady() {
  await screen.findByTestId("canvas");
  // Let the mocked EventSource and the plans query settle.
  await act(async () => {
    await new Promise((resolve) => setTimeout(resolve, 50));
  });
}

describe("StudioEditorPage generation flow", () => {
  beforeEach(() => {
    vi.stubGlobal("EventSource", MockEventSource);
    sdk.getSession.mockResolvedValue({ data: makeSession() });
    sdk.getProviderCapabilities.mockResolvedValue({
      data: { mode: "hybrid", tasks: [] },
    });
    sdk.createPlan.mockResolvedValue({
      data: { id: "plan-1", status: "running", steps: [] },
    });
    sdk.listPlans.mockResolvedValue({ data: [] });
    sdk.listAgentMessages.mockResolvedValue({ data: [] });
    sdk.createAgentTurn.mockResolvedValue({
      data: {
        user_message: {
          id: "msg-u1",
          session_id: SESSION_ID,
          role: "user",
          content: "cinematic sunset portrait",
          created_at: "2026-01-01T00:00:00Z",
        },
        assistant_message: {
          id: "msg-a1",
          session_id: SESSION_ID,
          role: "assistant",
          content: "Prepared your edit.",
          created_at: "2026-01-01T00:00:01Z",
        },
        plan: null,
      },
    });
    sdk.listRevisions.mockResolvedValue({ data: [] });
    sdk.getRevision.mockResolvedValue({ data: makeParentRevisionDetail() });
    sdk.revertRevision.mockResolvedValue({ data: makeSession() });
    sdk.confirmPlan.mockResolvedValue({
      data: { id: "plan-1", status: "running", dag_steps: [] },
    });
    sdk.cancelPlan.mockResolvedValue({
      data: { id: "plan-1", status: "cancelled", dag_steps: [] },
    });
    sdk.retryPlan.mockResolvedValue({
      data: { id: "plan-1", status: "running", dag_steps: [] },
    });
    sdk.selectCandidate.mockResolvedValue({ data: makeSession(["cand-1"]) });
    sdk.updateSession.mockResolvedValue({ data: makeSession() });
    sdk.readSelection.mockResolvedValue({
      data: {
        mask_asset_id: null,
        history: [],
        index: -1,
        can_undo: false,
        can_redo: false,
      },
    });
    sdk.clearSelection.mockResolvedValue({
      data: {
        mask_asset_id: null,
        history: [],
        index: -1,
        can_undo: false,
        can_redo: false,
      },
    });
    sdk.uploadAsset.mockResolvedValue({
      data: {
        id: "asset-uploaded",
        width: 400,
        height: 300,
      },
    });
    sdk.cancelToolRun.mockResolvedValue({
      data: { id: "run-1", status: "cancelled" },
    });
  });

  afterEach(() => {
    cleanup();
    vi.clearAllMocks();
    vi.unstubAllGlobals();
    useViewportStore.setState({
      activeTool: "select",
      selectedLayerId: null,
      isComparing: false,
      isSplitView: false,
      splitRatio: 0.5,
    });
  });

  it("submits the typed prompt to the active session", async () => {
    renderEditor();
    await waitForReady();

    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "cinematic sunset portrait" },
    });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    await waitFor(() => expect(sdk.createAgentTurn).toHaveBeenCalledTimes(1));
    expect(sdk.createAgentTurn.mock.calls[0][0].body).toEqual({
      prompt: "cinematic sunset portrait",
      include_selection: false,
      mode: "auto",
    });
    expect(sdk.createAgentTurn.mock.calls[0][0].path.session_id).toBe(SESSION_ID);
  });

  it("surfaces an actionable error and fabricates no candidates on failure", async () => {
    sdk.createAgentTurn.mockRejectedValue(new Error("planner offline"));

    renderEditor();
    await waitForReady();

    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "a failing prompt" },
    });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    expect(await screen.findByText(i18n.t("editor.planCreateFailed"))).toBeTruthy();
    expect(screen.queryByText(i18n.t("candidateDrawer.title"))).toBeNull();
  });

  it("mounts a produced asset from a revision conflict on the current base", async () => {
    renderEditor();
    await waitForReady();

    act(() => {
      lastEventSource?.emit("error", {
        event_type: "error",
        session_id: SESSION_ID,
        tool_run_id: "run-conflict",
        tool_name: "remove_background",
        progress: 60,
        status: "failed",
        error: "Session changed",
        error_code: "job.revision_conflict",
        params: {
          expected_revision_id: "rev-0",
          current_revision_id: "rev-1",
          produced_asset_ids: ["asset-produced"],
        },
      });
    });

    fireEvent.click(
      await screen.findByRole("button", {
        name: i18n.t("editor.applyRecoveredResult"),
      }),
    );

    await waitFor(() => expect(sdk.updateSession).toHaveBeenCalled(), {
      timeout: 3000,
    });
    const body = sdk.updateSession.mock.calls.at(-1)?.[0].body;
    expect(body.base_revision_id).toBe("rev-0");
    expect(
      body.document.layers.some(
        (layer: { asset_id?: string }) => layer.asset_id === "asset-produced",
      ),
    ).toBe(true);
  });

  it("refetches the session when another client announces a revision", async () => {
    renderEditor();
    await waitForReady();
    const callsBefore = sdk.getSession.mock.calls.length;

    act(() => {
      lastEventSource?.emit("revision_updated", {
        event_type: "revision_updated",
        session_id: SESSION_ID,
        revision_id: "rev-9",
        revision_number: 9,
      });
    });

    await waitFor(() => expect(sdk.getSession.mock.calls.length).toBeGreaterThan(callsBefore));
    expect(screen.queryByText(i18n.t("editor.revisionConflictTitle"))).toBeNull();
  });

  it("identifies cloud-generated results", async () => {
    renderEditor();
    await waitForReady();

    await act(async () => {
      lastEventSource?.emit("step_completed", {
        event_type: "step_completed",
        session_id: SESSION_ID,
        tool_run_id: "run-1",
        tool_name: "generate_image",
        progress: 100,
        status: "succeeded",
        data: { source: "cloud", fallback_reason: null },
      });
    });

    expect(await screen.findByText(i18n.t("editor.cloudImageComplete"))).toBeTruthy();
  });

  it("stops showing progress when a run is cancelled", async () => {
    renderEditor();
    await waitForReady();

    await act(async () => {
      lastEventSource?.emit("progress", {
        event_type: "progress",
        session_id: SESSION_ID,
        tool_run_id: "run-1",
        tool_name: "remove_background",
        progress: 45,
        status: "running",
      });
    });
    expect(await screen.findByText("45%")).toBeTruthy();

    await act(async () => {
      lastEventSource?.emit("cancelled", {
        event_type: "cancelled",
        session_id: SESSION_ID,
        tool_run_id: "run-1",
        tool_name: "remove_background",
        progress: 45,
        status: "cancelled",
        error_code: "job.cancelled",
      });
    });

    await waitFor(() => expect(screen.queryByText("45%")).toBeNull());
  });

  it("cancels the active standalone run through the API", async () => {
    renderEditor();
    await waitForReady();

    await act(async () => {
      lastEventSource?.emit("progress", {
        event_type: "progress",
        session_id: SESSION_ID,
        tool_run_id: "run-1",
        tool_name: "remove_background",
        progress: 45,
        status: "running",
      });
    });

    fireEvent.click(await screen.findByTitle(i18n.t("agentBar.cancelTask")));

    await waitFor(() =>
      expect(sdk.cancelToolRun).toHaveBeenCalledWith(
        expect.objectContaining({ path: { run_id: "run-1" } }),
      ),
    );
    await waitFor(() => expect(screen.queryByText("45%")).toBeNull());
  });

  it("shows the upstream provider and model for cloud results", async () => {
    renderEditor();
    await waitForReady();

    await act(async () => {
      lastEventSource?.emit("step_completed", {
        event_type: "step_completed",
        session_id: SESSION_ID,
        tool_run_id: "run-3",
        tool_name: "generate_image",
        progress: 100,
        status: "succeeded",
        data: { source: "cloud:siliconflow/flux1-dev", fallback_reason: null },
      });
    });

    expect(
      await screen.findByText(
        i18n.t("editor.cloudImageCompleteProvider", { provider: "siliconflow/flux1-dev" }),
      ),
    ).toBeTruthy();
  });

  it("discloses mock fallback results with a safe reason", async () => {
    renderEditor();
    await waitForReady();

    await act(async () => {
      lastEventSource?.emit("step_completed", {
        event_type: "step_completed",
        session_id: SESSION_ID,
        tool_run_id: "run-2",
        tool_name: "generate_image",
        progress: 100,
        status: "succeeded",
        data: {
          source: "mock",
          fallback_reason: "Cloud service returned an error or no images",
        },
      });
    });

    expect(
      await screen.findByText(
        i18n.t("editor.mockResult", {
          reason: "Cloud service returned an error or no images",
        }),
      ),
    ).toBeTruthy();
  });

  it("persists the selection of a generated candidate", async () => {
    sdk.getSession.mockResolvedValue({ data: makeSession(["cand-1"]) });

    renderEditor();
    await waitForReady();

    fireEvent.click(
      await screen.findByAltText(i18n.t("candidateDrawer.candidateAlt", { index: 1 })),
    );

    await waitFor(() => expect(sdk.selectCandidate).toHaveBeenCalledTimes(1));
    expect(sdk.selectCandidate.mock.calls[0][0].body.asset_id).toBe("cand-1");
    expect(sdk.selectCandidate.mock.calls[0][0].path.session_id).toBe(SESSION_ID);
  });

  it("restores the newest open plan on mount after a refresh", async () => {
    sdk.listPlans.mockResolvedValue({
      data: [
        {
          id: "plan-old",
          status: "completed",
          dag_steps: [],
          user_prompt: "done",
        },
        {
          id: "plan-open",
          status: "running",
          user_prompt: "flip and brighten",
          dag_steps: [{ step_id: "step_0", tool_name: "flip_horizontal", status: "running" }],
        },
      ],
    });

    renderEditor();
    await waitForReady();

    expect(
      await screen.findByText(
        (content, el) => el?.tagName === "DIV" && content.includes("flip and brighten"),
      ),
    ).toBeTruthy();
    expect(sdk.listPlans).toHaveBeenCalledTimes(1);
    expect(sdk.listPlans.mock.calls[0][0].path.session_id).toBe(SESSION_ID);
  });

  it("updates the restored plan in place on plan_updated SSE events", async () => {
    sdk.listPlans.mockResolvedValue({
      data: [
        {
          id: "plan-open",
          status: "running",
          user_prompt: "flip and brighten",
          dag_steps: [{ step_id: "step_0", tool_name: "flip_horizontal", status: "running" }],
        },
      ],
    });

    renderEditor();
    await waitForReady();
    await screen.findByText(
      (content, el) => el?.tagName === "DIV" && content.includes("flip and brighten"),
    );

    await act(async () => {
      lastEventSource?.emit("plan_updated", {
        event_type: "plan_updated",
        session_id: SESSION_ID,
        plan_id: "plan-open",
        status: "completed",
        steps: [{ step_id: "step_0", tool_name: "flip_horizontal", status: "succeeded" }],
      });
    });

    expect(await screen.findByText(i18n.t("planReview.stepStatus.succeeded"))).toBeTruthy();
  });

  it("cancels the active plan through the cancel API", async () => {
    sdk.listPlans.mockResolvedValue({
      data: [
        {
          id: "plan-open",
          status: "pending_confirm",
          user_prompt: "flip and brighten",
          dag_steps: [{ step_id: "step_0", tool_name: "flip_horizontal", status: "waiting" }],
        },
      ],
    });

    renderEditor();
    await waitForReady();
    await screen.findByText(
      (content, el) => el?.tagName === "DIV" && content.includes("flip and brighten"),
    );

    fireEvent.click(screen.getByRole("button", { name: i18n.t("planReview.cancel") }));

    await waitFor(() => expect(sdk.cancelPlan).toHaveBeenCalledTimes(1));
    expect(sdk.cancelPlan.mock.calls[0][0].path).toEqual({
      session_id: SESSION_ID,
      plan_id: "plan-open",
    });
  });

  it("retries a failed plan through the retry API", async () => {
    sdk.listPlans.mockResolvedValue({
      data: [
        {
          id: "plan-failed",
          status: "failed",
          user_prompt: "brighten",
          dag_steps: [{ step_id: "step_0", tool_name: "adjust_color", status: "failed" }],
          error_message: "Task execution failed; please retry",
        },
      ],
    });

    renderEditor();
    await waitForReady();
    await screen.findByText((content, el) => el?.tagName === "DIV" && content.includes("brighten"));

    fireEvent.click(screen.getByRole("button", { name: i18n.t("planReview.retry") }));

    await waitFor(() => expect(sdk.retryPlan).toHaveBeenCalledTimes(1));
    expect(sdk.retryPlan.mock.calls[0][0].path).toEqual({
      session_id: SESSION_ID,
      plan_id: "plan-failed",
    });
  });

  it("opens the AI tools tab from the inspector", async () => {
    renderEditor();
    await waitForReady();

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.aiTab") }));

    expect(await screen.findByText(i18n.t("aiTools.tools.removeBackground.name"))).toBeTruthy();
  });

  it("submits conversational and plan turns with selection context and avoids duplicate PlanReviewCard", async () => {
    sdk.readSelection.mockResolvedValue({
      data: {
        mask_asset_id: "mask-1",
        history: ["mask-1"],
        index: 0,
        can_undo: false,
        can_redo: false,
      },
    });

    const planPayload = {
      id: "plan-turn-1",
      session_id: SESSION_ID,
      user_prompt: "remove the object",
      status: "pending_confirm",
      dag_steps: [
        {
          step_id: "step_0",
          tool_name: "inpaint",
          status: "waiting",
          description: "Erase selected object",
        },
      ],
      created_at: "2026-01-01T00:00:00Z",
    };

    sdk.createAgentTurn
      .mockResolvedValueOnce({
        data: {
          user_message: {
            id: "u-1",
            session_id: SESSION_ID,
            role: "user",
            content: "What can I improve?",
            created_at: "2026-01-01T00:00:00Z",
          },
          assistant_message: {
            id: "a-1",
            session_id: SESSION_ID,
            role: "assistant",
            content: "Try brightening the shadows slightly.",
            created_at: "2026-01-01T00:00:01Z",
          },
          plan: null,
        },
      })
      .mockResolvedValueOnce({
        data: {
          user_message: {
            id: "u-2",
            session_id: SESSION_ID,
            role: "user",
            content: "remove the object",
            created_at: "2026-01-01T00:00:02Z",
          },
          assistant_message: {
            id: "a-2",
            session_id: SESSION_ID,
            role: "assistant",
            content: "Prepared a 1-step edit plan for confirmation.",
            plan_id: "plan-turn-1",
            plan: planPayload,
            created_at: "2026-01-01T00:00:03Z",
          },
          plan: planPayload,
        },
      });

    renderEditor();
    await waitForReady();

    const selectionBadge = await screen.findByRole("button", {
      name: i18n.t("agentBar.selectionBadge"),
    });
    expect(selectionBadge.getAttribute("aria-pressed")).toBe("true");

    // Turn 1: conversational reply with selection attached
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "What can I improve?" },
    });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    await waitFor(() => expect(sdk.createAgentTurn).toHaveBeenCalledTimes(1));
    expect(sdk.createAgentTurn.mock.calls[0][0].body).toEqual({
      prompt: "What can I improve?",
      include_selection: true,
      mode: "auto",
    });
    expect(await screen.findByText("Try brightening the shadows slightly.")).toBeTruthy();

    // Toggle selection badge off for global edit
    fireEvent.click(selectionBadge);
    expect(selectionBadge.getAttribute("aria-pressed")).toBe("false");

    // Turn 2: plan turn renders inline PlanReviewCard without duplicate floating card
    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "remove the object" },
    });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    await waitFor(() => expect(sdk.createAgentTurn).toHaveBeenCalledTimes(2));
    expect(sdk.createAgentTurn.mock.calls[1][0].body).toEqual({
      prompt: "remove the object",
      include_selection: false,
      mode: "auto",
    });

    expect(await screen.findByText("Erase selected object")).toBeTruthy();
    expect(screen.getAllByRole("button", { name: i18n.t("planReview.confirm") })).toHaveLength(1);
  });

  it("keeps expanded conversation drawer mutually exclusive with CandidateDrawer and SelectionToolbar", async () => {
    sdk.getSession.mockResolvedValue({ data: makeSession(["cand-1"]) });
    sdk.listAgentMessages.mockResolvedValue({
      data: [
        {
          id: "u-1",
          session_id: SESSION_ID,
          role: "user",
          content: "Hello",
          created_at: "2026-01-01T00:00:00Z",
        },
        {
          id: "a-1",
          session_id: SESSION_ID,
          role: "assistant",
          content: "Hi there",
          created_at: "2026-01-01T00:00:01Z",
        },
      ],
    });

    renderEditor();
    await waitForReady();

    // CandidateDrawer is visible initially
    expect(
      await screen.findByAltText(i18n.t("candidateDrawer.candidateAlt", { index: 1 })),
    ).toBeTruthy();

    // Expanding conversation drawer keeps CandidateDrawer visible in the bottom dock
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.expandDrawer") }));
    expect(await screen.findByText("Hi there")).toBeTruthy();
    expect(screen.getByAltText(i18n.t("candidateDrawer.candidateAlt", { index: 1 }))).toBeTruthy();

    // Switching to brush tool collapses drawer and shows SelectionToolbar
    fireEvent.click(screen.getByTitle(i18n.t("toolbox.brush")));
    expect(await screen.findByRole("button", { name: i18n.t("selection.paint") })).toBeTruthy();
    await waitFor(() => expect(screen.queryByText("Hi there")).toBeNull());

    // Opening drawer while in brush mode switches activeTool back to select
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.expandDrawer") }));
    expect(await screen.findByText("Hi there")).toBeTruthy();
    expect(useViewportStore.getState().activeTool).toBe("select");
    expect(screen.queryByRole("button", { name: i18n.t("selection.paint") })).toBeNull();
  });

  it("reverts to an earlier revision from the TopNav history popover", async () => {
    sdk.listRevisions.mockResolvedValue({
      data: [
        {
          id: "rev-1",
          revision_number: 1,
          parent_revision_id: "rev-0",
          action_summary: "Brighten exposure",
          created_at: "2026-01-01T00:01:00Z",
        },
        {
          id: "rev-0",
          revision_number: 0,
          parent_revision_id: null,
          action_summary: "Canvas initialized",
          created_at: "2026-01-01T00:00:00Z",
        },
      ],
    });
    sdk.getSession.mockResolvedValue({
      data: {
        ...makeSession(),
        current_revision_id: "rev-1",
      },
    });
    sdk.revertRevision.mockResolvedValue({
      data: {
        ...makeSession(),
        current_revision_id: "rev-2",
      },
    });

    renderEditor();
    await waitForReady();

    const historyTrigger = document.querySelector<HTMLButtonElement>(
      '[data-history-trigger="true"]',
    );
    expect(historyTrigger).not.toBeNull();
    fireEvent.click(historyTrigger as HTMLButtonElement);
    const rev0Item = await screen.findByText("Canvas initialized");
    const rev0Button = rev0Item.closest("button");
    expect(rev0Button).toBeTruthy();
    if (rev0Button) {
      fireEvent.click(rev0Button);
    }

    await waitFor(() => expect(sdk.revertRevision).toHaveBeenCalledTimes(1));
    expect(sdk.revertRevision.mock.calls[0][0].path).toEqual({
      session_id: SESSION_ID,
      revision_id: "rev-0",
    });
  });

  it("collapses drawer and keeps CandidateDrawer visible when the first turn fails", async () => {
    sdk.getSession.mockResolvedValue({ data: makeSession(["cand-1"]) });
    sdk.listAgentMessages.mockResolvedValue({ data: [] });
    sdk.createAgentTurn.mockRejectedValue(new Error("planner offline"));

    renderEditor();
    await waitForReady();

    expect(
      await screen.findByAltText(i18n.t("candidateDrawer.candidateAlt", { index: 1 })),
    ).toBeTruthy();

    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "a failing prompt" },
    });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    expect(await screen.findByText(i18n.t("editor.planCreateFailed"))).toBeTruthy();
    expect(screen.getByAltText(i18n.t("candidateDrawer.candidateAlt", { index: 1 }))).toBeTruthy();
    expect(screen.queryByRole("button", { name: i18n.t("agentBar.collapseDrawer") })).toBeNull();
  });

  it("hides floating PlanReviewCard while brush tool is active so SelectionToolbar is unobstructed", async () => {
    sdk.listPlans.mockResolvedValue({
      data: [
        {
          id: "plan-open",
          status: "pending_confirm",
          user_prompt: "flip and brighten",
          dag_steps: [{ step_id: "step_0", tool_name: "flip_horizontal", status: "waiting" }],
        },
      ],
    });

    renderEditor();
    await waitForReady();

    expect(await screen.findByRole("button", { name: i18n.t("planReview.confirm") })).toBeTruthy();

    fireEvent.click(screen.getByTitle(i18n.t("toolbox.brush")));
    expect(await screen.findByRole("button", { name: i18n.t("selection.paint") })).toBeTruthy();
    expect(screen.queryByRole("button", { name: i18n.t("planReview.confirm") })).toBeNull();

    fireEvent.click(screen.getByTitle(i18n.t("toolbox.select")));
    expect(await screen.findByRole("button", { name: i18n.t("planReview.confirm") })).toBeTruthy();
  });

  it("surfaces TopNav historyError when revisions query fails", async () => {
    sdk.listRevisions.mockRejectedValue(new Error("network error"));

    renderEditor();
    await waitForReady();

    const historyTrigger = document.querySelector<HTMLButtonElement>(
      '[data-history-trigger="true"]',
    );
    expect(historyTrigger).not.toBeNull();
    fireEvent.click(historyTrigger as HTMLButtonElement);
    expect(await screen.findByText(i18n.t("layout.topNav.historyError"))).toBeTruthy();
  });

  it("refreshes session, revisions, plans, and messages on agent_message SSE with revision_updated=true and submits verify suggestion chip", async () => {
    renderEditor();
    await waitForReady();

    const sessionCallsBefore = sdk.getSession.mock.calls.length;
    const revisionCallsBefore = sdk.listRevisions.mock.calls.length;
    const planCallsBefore = sdk.listPlans.mock.calls.length;
    const messageCallsBefore = sdk.listAgentMessages.mock.calls.length;

    const verifyMessage = {
      id: "msg-verify-1",
      session_id: SESSION_ID,
      role: "verify",
      content: "Detected low contrast and auto-refined exposure.",
      plan_id: "plan-1",
      revision_id: "rev-2",
      meta: {
        verify_status: "refined",
        suggestions: ["Brighten shadows slightly", "Undo last edit"],
      },
      created_at: "2026-01-01T00:00:05Z",
    };

    sdk.listAgentMessages.mockResolvedValue({ data: [verifyMessage] });

    await act(async () => {
      lastEventSource?.emit("agent_message", {
        event_type: "agent_message",
        session_id: SESSION_ID,
        revision_updated: true,
        message: verifyMessage,
      });
    });

    await waitFor(() => {
      expect(sdk.getSession.mock.calls.length).toBeGreaterThan(sessionCallsBefore);
      expect(sdk.listRevisions.mock.calls.length).toBeGreaterThan(revisionCallsBefore);
      expect(sdk.listPlans.mock.calls.length).toBeGreaterThan(planCallsBefore);
    });
    // agent_message updates cache via setQueryData without redundant listAgentMessages refetch
    expect(sdk.listAgentMessages.mock.calls.length).toBe(messageCallsBefore);

    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.expandDrawer") }));
    expect(
      await screen.findByText("Detected low contrast and auto-refined exposure."),
    ).toBeTruthy();
    expect(screen.getByText(i18n.t("agentBar.verifyStatus.refined"))).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "Brighten shadows slightly" }));
    await waitFor(() => expect(sdk.createAgentTurn).toHaveBeenCalledTimes(1));
    expect(sdk.createAgentTurn.mock.calls[0][0].body).toEqual({
      prompt: "Brighten shadows slightly",
      include_selection: false,
      mode: "auto",
    });
  });

  it("refreshes listAgentMessages, plans, revisions, and session when SSE reconnects via onopen", async () => {
    renderEditor();
    await waitForReady();

    const messageCallsBefore = sdk.listAgentMessages.mock.calls.length;
    const sessionCallsBefore = sdk.getSession.mock.calls.length;
    const planCallsBefore = sdk.listPlans.mock.calls.length;
    const revisionCallsBefore = sdk.listRevisions.mock.calls.length;

    // Simulate transport drop + immediate jittered reconnect without lastEventId
    const randomSpy = vi.spyOn(Math, "random").mockReturnValue(0);
    await act(async () => {
      lastEventSource?.disconnect();
      await new Promise((resolve) => setTimeout(resolve, 20));
    });
    randomSpy.mockRestore();

    await waitFor(() => {
      expect(sdk.listAgentMessages.mock.calls.length).toBeGreaterThan(messageCallsBefore);
      expect(sdk.getSession.mock.calls.length).toBeGreaterThan(sessionCallsBefore);
      expect(sdk.listPlans.mock.calls.length).toBeGreaterThan(planCallsBefore);
      expect(sdk.listRevisions.mock.calls.length).toBeGreaterThan(revisionCallsBefore);
    });
  });

  it("sends selected react mode, renders resolved mode badge and trace, and handles agent_step SSE", async () => {
    sdk.createAgentTurn.mockResolvedValueOnce({
      data: {
        user_message: {
          id: "u-react-1",
          session_id: SESSION_ID,
          role: "user",
          content: "提亮一点",
          meta: { agent_mode_requested: "react" },
          created_at: "2026-01-01T00:00:00Z",
        },
        assistant_message: {
          id: "a-react-1",
          session_id: SESSION_ID,
          role: "assistant",
          content: "已提亮曝光至 +0.25。",
          revision_id: "rev-1",
          meta: {
            mode: "react",
            agent_mode: "react",
            resolved_mode: "react",
            iterations: 1,
            stop_reason: "completed",
            react_trace: [
              {
                iteration: 1,
                tool: "adjust_color",
                status: "succeeded",
                revision_id: "rev-1",
                revision_number: 1,
                observation: "adjust_color: rev #1; exposure=+0.25",
              },
            ],
          },
          created_at: "2026-01-01T00:00:01Z",
        },
        plan: null,
        resolved_mode: "react",
        iterations: 1,
        stop_reason: "completed",
      },
    });

    renderEditor();
    await waitForReady();

    const sessionCallsBefore = sdk.getSession.mock.calls.length;
    await act(async () => {
      lastEventSource?.emit("agent_step", {
        event_type: "agent_step",
        session_id: SESSION_ID,
        turn_id: "a-react-1",
        message_id: "a-react-1",
        iteration: 1,
        tool: "adjust_color",
        status: "succeeded",
        revision_id: "rev-1",
        revision_number: 1,
        observation: "adjust_color: rev #1; exposure=+0.25",
      });
    });
    await waitFor(() => {
      expect(sdk.getSession.mock.calls.length).toBeGreaterThan(sessionCallsBefore);
    });

    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.modeSelector.react") }));
    fireEvent.change(screen.getByRole("textbox"), { target: { value: "提亮一点" } });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    await waitFor(() => expect(sdk.createAgentTurn).toHaveBeenCalledTimes(1));
    expect(sdk.createAgentTurn.mock.calls[0][0].body).toEqual({
      prompt: "提亮一点",
      include_selection: false,
      mode: "react",
    });

    expect(await screen.findByTestId("react-trace-list")).toBeTruthy();
    expect(screen.getByTestId("resolved-mode-badge").textContent).toBe(
      i18n.t("agentBar.resolvedMode.react"),
    );
    expect(screen.getByText("adjust_color: rev #1; exposure=+0.25")).toBeTruthy();
  });

  it("reconstructs persisted mode, trace, and plan status on remount without SSE replay", async () => {
    const persistedPlan = {
      id: "plan-persisted",
      session_id: SESSION_ID,
      user_prompt: "去背景",
      status: "pending_confirm",
      dag_steps: [
        {
          step_id: "step_1",
          tool_name: "remove_background",
          status: "waiting",
          description: "Remove background",
        },
      ],
      created_at: "2026-01-01T00:00:02Z",
    };
    sdk.listPlans.mockResolvedValue({ data: [persistedPlan] });
    sdk.listAgentMessages.mockResolvedValue({
      data: [
        {
          id: "u-1",
          session_id: SESSION_ID,
          role: "user",
          content: "先提亮看看",
          meta: { agent_mode_requested: "auto" },
          created_at: "2026-01-01T00:00:00Z",
        },
        {
          id: "a-1",
          session_id: SESSION_ID,
          role: "assistant",
          content: "已提亮曝光。",
          meta: {
            mode: "react",
            resolved_mode: "react",
            stop_reason: "completed",
            react_trace: [
              {
                iteration: 1,
                tool: "adjust_color",
                status: "succeeded",
                revision_number: 1,
                observation: "adjust_color: rev #1; exposure=+0.20",
              },
            ],
          },
          created_at: "2026-01-01T00:00:01Z",
        },
        {
          id: "a-2",
          session_id: SESSION_ID,
          role: "assistant",
          content: "Prepared plan.",
          plan_id: "plan-persisted",
          plan: persistedPlan,
          meta: {
            mode: "plan",
            resolved_mode: "plan",
            stop_reason: "pending_confirm",
          },
          created_at: "2026-01-01T00:00:02Z",
        },
      ],
    });

    renderEditor();
    await waitForReady();

    // Plan card is restored immediately from persisted plans
    expect(await screen.findByText("Remove background")).toBeTruthy();

    // Expanding drawer restores persisted ReAct trace and resolved mode badges without SSE
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.expandDrawer") }));
    expect(await screen.findByTestId("react-trace-list")).toBeTruthy();
    expect(screen.getByText("adjust_color: rev #1; exposure=+0.20")).toBeTruthy();
    expect(screen.getAllByTestId("resolved-mode-badge")).toHaveLength(2);
  });

  it("opens a before and after split with the parent revision and pauses editing", async () => {
    sdk.getSession.mockResolvedValue({ data: makeSplitSession() });

    renderEditor();
    await waitForReady();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.compareSplit") }));

    await waitFor(() => expect(sdk.getRevision).toHaveBeenCalledTimes(1));
    expect(sdk.getRevision.mock.calls[0][0].path).toEqual({
      session_id: SESSION_ID,
      revision_id: "rev-0",
    });

    expect(await screen.findByText(i18n.t("editor.compareBefore", { number: 0 }))).toBeTruthy();
    expect(screen.getByText(i18n.t("editor.compareAfter", { number: 1 }))).toBeTruthy();
    expect(screen.getByRole("separator", { name: i18n.t("editor.compareDivider") })).toBeTruthy();
    expect(
      screen
        .getByRole("button", { name: i18n.t("editor.compareSplit") })
        .getAttribute("aria-pressed"),
    ).toBe("true");
    // Editing inputs pause while the comparison is open.
    expect(screen.queryByRole("textbox")).toBeNull();
    expect(sdk.updateSession).not.toHaveBeenCalled();
  });

  it("marks the split control unavailable for the first revision", async () => {
    renderEditor();
    await waitForReady();

    const splitButton = screen.getByRole("button", { name: i18n.t("editor.compareSplit") });

    expect((splitButton as HTMLButtonElement).disabled).toBe(true);
    expect(splitButton.getAttribute("title")).toBe(i18n.t("editor.compareNoParent"));
    fireEvent.click(splitButton);
    expect(sdk.getRevision).not.toHaveBeenCalled();
  });

  it("adjusts the divider by keyboard and pointer without writing revisions", async () => {
    sdk.getSession.mockResolvedValue({ data: makeSplitSession() });

    renderEditor();
    await waitForReady();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.compareSplit") }));
    const divider = await screen.findByRole("separator", {
      name: i18n.t("editor.compareDivider"),
    });
    expect(divider.getAttribute("aria-valuenow")).toBe("50");

    fireEvent.keyDown(divider, { key: "ArrowRight" });
    expect(divider.getAttribute("aria-valuenow")).toBe("52");
    fireEvent.keyDown(divider, { key: "ArrowLeft", shiftKey: true });
    expect(divider.getAttribute("aria-valuenow")).toBe("42");

    fireEvent.pointerDown(divider, { pointerId: 1, clientX: 300 });
    fireEvent.pointerMove(divider, { pointerId: 1, clientX: 700 });
    fireEvent.pointerUp(divider, { pointerId: 1, clientX: 700 });
    expect(divider.getAttribute("aria-valuenow")).toBe(
      String(Math.round((700 / window.innerWidth) * 100)),
    );
    expect(sdk.updateSession).not.toHaveBeenCalled();
  });

  it("returns to the current canvas when the parent revision cannot be loaded", async () => {
    sdk.getSession.mockResolvedValue({ data: makeSplitSession() });
    sdk.getRevision.mockRejectedValue(new Error("parent unavailable"));

    renderEditor();
    await waitForReady();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.compareSplit") }));

    expect(await screen.findByText(i18n.t("editor.compareLoadFailed"))).toBeTruthy();
    await waitFor(() =>
      expect(screen.queryByRole("separator", { name: i18n.t("editor.compareDivider") })).toBeNull(),
    );
    expect(screen.getByRole("textbox")).toBeTruthy();
    expect(sdk.updateSession).not.toHaveBeenCalled();
  });

  it("leaves the split when a newer revision is committed", async () => {
    const updatedSession = {
      ...makeSession(),
      current_revision_id: "rev-2",
      current_revision: {
        id: "rev-2",
        revision_number: 2,
        parent_revision_id: "rev-1",
        action_summary: "Cropped canvas",
        created_at: "2026-01-01T00:02:00Z",
      },
    };
    sdk.getSession.mockResolvedValue({ data: makeSplitSession() });

    renderEditor();
    await waitForReady();
    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.compareSplit") }));
    await screen.findByText(i18n.t("editor.compareBefore", { number: 0 }));

    sdk.getSession.mockResolvedValue({ data: updatedSession });

    await act(async () => {
      lastEventSource?.emit("agent_message", {
        event_type: "agent_message",
        session_id: SESSION_ID,
        revision_updated: true,
        message: {
          id: "msg-new-revision",
          session_id: SESSION_ID,
          role: "assistant",
          content: "Saved a newer revision.",
          created_at: "2026-01-01T00:02:00Z",
        },
      });
    });

    expect(await screen.findByText(i18n.t("editor.compareRevisionAdvanced"))).toBeTruthy();
    await waitFor(() =>
      expect(screen.queryByRole("separator", { name: i18n.t("editor.compareDivider") })).toBeNull(),
    );
    expect(screen.queryByText(i18n.t("editor.compareBefore", { number: 0 }))).toBeNull();
  });

  it("supports manual and timed toast dismissal and inline TopNav session rename", async () => {
    renderEditor();
    await waitForReady();

    await act(async () => {
      lastEventSource?.emit("step_completed", {
        event_type: "step_completed",
        session_id: SESSION_ID,
        tool_run_id: "run-toast",
        tool_name: "generate_image",
        progress: 100,
        status: "succeeded",
        data: { source: "cloud", fallback_reason: null },
      });
    });

    expect(await screen.findByText(i18n.t("editor.cloudImageComplete"))).toBeTruthy();
    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.dismissNotice") }));
    expect(screen.queryByText(i18n.t("editor.cloudImageComplete"))).toBeNull();

    // Inline session rename updates title without document payload
    fireEvent.click(screen.getByRole("button", { name: "Test Session" }));
    const titleInput = screen.getByRole("textbox", {
      name: i18n.t("layout.topNav.sessionTitleInput"),
    });
    fireEvent.change(titleInput, { target: { value: "Portrait V2" } });
    fireEvent.keyDown(titleInput, { key: "Enter" });

    await waitFor(() => expect(sdk.updateSession).toHaveBeenCalledTimes(1));
    expect(sdk.updateSession.mock.calls[0][0].body).toEqual({ title: "Portrait V2" });
  });

  it("aborts an in-flight turn via Stop and keeps the composer draft editable", async () => {
    sdk.createAgentTurn.mockImplementation(
      ({ signal }: { signal?: AbortSignal }) =>
        new Promise((_, reject) => {
          signal?.addEventListener("abort", () => {
            reject(new DOMException("Aborted", "AbortError"));
          });
        }),
    );

    renderEditor();
    await waitForReady();

    const composer = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(composer, { target: { value: "adjust contrast slowly" } });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    const stopBtn = await screen.findByRole("button", { name: i18n.t("agentBar.stopTurn") });
    fireEvent.click(stopBtn);

    expect(await screen.findByText(i18n.t("agentBar.turnCancelled"))).toBeTruthy();
    expect(composer.value).toBe("adjust contrast slowly");
  });

  it("binds guarded studio shortcuts for tools, brush size, zoom, hold compare, nudge, and delete", async () => {
    renderEditor();
    await waitForReady();

    expect(screen.getByTitle(i18n.t("toolbox.brush")).getAttribute("title")).toContain("(B)");

    // Switch to brush and adjust size
    fireEvent.keyDown(window, { key: "b" });
    expect(useViewportStore.getState().activeTool).toBe("brush");
    const initialBrush = useViewportStore.getState().brushSize;
    fireEvent.keyDown(window, { key: "]" });
    expect(useViewportStore.getState().brushSize).toBe(initialBrush + 4);

    // Zoom shortcut
    fireEvent.keyDown(window, { key: "1", ctrlKey: true });
    expect(useViewportStore.getState().zoom).toBe(1);

    // Hold backslash compare
    fireEvent.keyDown(window, { key: "\\" });
    expect(useViewportStore.getState().isComparing).toBe(true);
    fireEvent.keyUp(window, { key: "\\" });
    expect(useViewportStore.getState().isComparing).toBe(false);

    // Select mode nudge by 10px with Shift+ArrowRight
    fireEvent.keyDown(window, { key: "v" });
    expect(useViewportStore.getState().activeTool).toBe("select");
    fireEvent.keyDown(window, { key: "ArrowRight", shiftKey: true });

    await waitFor(() => expect(sdk.updateSession).toHaveBeenCalled(), { timeout: 2000 });
    const nudgedDoc = sdk.updateSession.mock.calls.at(-1)?.[0].body.document;
    expect(nudgedDoc.layers[0].transform.x).toBe(10);

    // Ignored when typing inside composer textarea
    const composer = screen.getByRole("textbox");
    fireEvent.keyDown(composer, { key: "h" });
    expect(useViewportStore.getState().activeTool).toBe("select");

    // Delete removes unlocked active layer
    fireEvent.keyDown(window, { key: "Delete" });
    await waitFor(() => expect(sdk.updateSession.mock.calls.length).toBeGreaterThanOrEqual(2), {
      timeout: 2000,
    });
    const afterDeleteDoc = sdk.updateSession.mock.calls.at(-1)?.[0].body.document;
    expect(afterDeleteDoc.layers).toHaveLength(0);
  });

  it("protects locked layers from Delete and keeps draft when SSE is disconnected", async () => {
    const lockedSession = {
      ...makeSession(),
      document: {
        ...baseDocument,
        layers: [{ ...baseDocument.layers[0], locked: true }],
      },
    };
    sdk.getSession.mockResolvedValue({ data: lockedSession });

    renderEditor();
    await waitForReady();

    fireEvent.keyDown(window, { key: "v" });
    fireEvent.keyDown(window, { key: "Delete" });
    await act(async () => {
      await new Promise((resolve) => setTimeout(resolve, 600));
    });
    expect(sdk.updateSession).not.toHaveBeenCalled();

    // Disconnecting SSE shows status pill and preserves composer draft on submit
    await act(async () => {
      lastEventSource?.disconnect();
    });
    const disconnectedPill = await screen.findByRole("status", {
      name: i18n.t("layout.topNav.disconnected"),
    });
    expect(disconnectedPill.textContent).toContain(i18n.t("layout.topNav.disconnected"));

    const composer = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(composer, { target: { value: "keep me when offline" } });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    expect(await screen.findByText(i18n.t("editor.sessionNotConnected"))).toBeTruthy();
    expect(composer.value).toBe("keep me when offline");
  });

  it("exposes post-selection bar actions to hand off Replace Selection and clear via DELETE /selection", async () => {
    sdk.readSelection.mockResolvedValue({
      data: {
        mask_asset_id: "mask-1",
        history: ["mask-1"],
        index: 0,
        can_undo: false,
        can_redo: false,
      },
    });

    renderEditor();
    await waitForReady();

    const postBar = await screen.findByTestId("post-selection-bar");
    expect(postBar).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("selection.replaceSelection") }));
    const replaceInput = await screen.findByLabelText(
      i18n.t("aiTools.fields.promptFor", {
        tool: i18n.t("aiTools.tools.replaceSelection.name"),
      }),
    );
    expect(replaceInput).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("selection.clearSelection") }));
    await waitFor(() => expect(sdk.clearSelection).toHaveBeenCalledTimes(1));
    expect(sdk.clearSelection.mock.calls[0][0].path.session_id).toBe(SESSION_ID);
    await waitFor(() => expect(screen.queryByTestId("post-selection-bar")).toBeNull());
  });

  it("imports pasted clipboard images outside inputs as a new raster layer", async () => {
    renderEditor();
    await waitForReady();

    const file = new File(["png"], "pasted.png", { type: "image/png" });
    const pasteEvent = new Event("paste", { bubbles: true, cancelable: true }) as ClipboardEvent;
    Object.defineProperty(pasteEvent, "clipboardData", {
      value: {
        items: [{ kind: "file", type: "image/png", getAsFile: () => file }],
        files: [file],
      },
    });

    await act(async () => {
      window.dispatchEvent(pasteEvent);
    });

    await waitFor(() => expect(sdk.uploadAsset).toHaveBeenCalledTimes(1));
    expect(await screen.findByText(i18n.t("editor.pasteImportSuccess"))).toBeTruthy();
  });

  it("supports comparing against Revision 0 preset and jumping to Split View from ReAct trace", async () => {
    const rev0Detail = makeParentRevisionDetail();
    const rev1Detail = {
      ...rev0Detail,
      revision: {
        id: "rev-1",
        revision_number: 1,
        parent_revision_id: "rev-0",
        action_summary: "Step 1",
        created_at: "2026-01-01T00:01:00Z",
      },
    };
    sdk.listRevisions.mockResolvedValue({
      data: [
        {
          id: "rev-2",
          revision_number: 2,
          parent_revision_id: "rev-1",
          action_summary: "Step 2",
          created_at: "2026-01-01T00:02:00Z",
        },
        rev1Detail.revision,
        rev0Detail.revision,
      ],
    });
    sdk.getSession.mockResolvedValue({
      data: {
        ...makeSplitSession(),
        current_revision_id: "rev-2",
        current_revision: {
          id: "rev-2",
          revision_number: 2,
          parent_revision_id: "rev-1",
          action_summary: "Step 2",
          created_at: "2026-01-01T00:02:00Z",
        },
      },
    });
    sdk.getRevision.mockImplementation(({ path }: { path: { revision_id: string } }) =>
      Promise.resolve({ data: path.revision_id === "rev-0" ? rev0Detail : rev1Detail }),
    );
    sdk.listAgentMessages.mockResolvedValue({
      data: [
        {
          id: "a-react-compare",
          session_id: SESSION_ID,
          role: "assistant",
          content: "Applied two edits.",
          meta: {
            mode: "react",
            resolved_mode: "react",
            stop_reason: "completed",
            react_trace: [
              {
                iteration: 1,
                tool: "adjust_color",
                status: "succeeded",
                revision_id: "rev-1",
                revision_number: 1,
                observation: "Brightened image",
              },
            ],
          },
          created_at: "2026-01-01T00:01:00Z",
        },
      ],
    });

    renderEditor();
    await waitForReady();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.expandDrawer") }));
    fireEvent.click(
      await screen.findByRole("button", {
        name: i18n.t("agentBar.reactTrace.revision", { number: 1 }),
      }),
    );
    fireEvent.click(
      within(screen.getByTestId("react-trace-list")).getByRole("button", {
        name: i18n.t("agentBar.reactTrace.compareRevision"),
      }),
    );

    expect(await screen.findByText(i18n.t("editor.compareBefore", { number: 1 }))).toBeTruthy();
    expect(screen.getByText(i18n.t("editor.compareAfter", { number: 2 }))).toBeTruthy();

    // Switch left side to #0 Original preset
    fireEvent.click(screen.getByRole("button", { name: i18n.t("editor.compareOriginalPreset") }));
    expect(await screen.findByText(i18n.t("editor.compareBefore", { number: 0 }))).toBeTruthy();
  });
});
