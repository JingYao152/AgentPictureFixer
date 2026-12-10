import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { AgentMessageResponse, PlanResponse } from "../../../api/generated/types.gen";
import i18n from "../../../i18n";
import { AgentBar } from "../AgentBar";

function makePlan(overrides: Partial<PlanResponse> = {}): PlanResponse {
  return {
    id: "plan-1",
    session_id: "session-1",
    base_revision_id: null,
    user_prompt: "brighten and flip",
    status: "pending_confirm",
    dag_steps: [
      {
        step_id: "step_0",
        tool_name: "adjust_color",
        status: "waiting",
        description: "Increase exposure",
      },
      {
        step_id: "step_1",
        tool_name: "flip_horizontal",
        status: "waiting",
      },
    ],
    created_at: "2026-01-01T00:00:00Z",
    error_message: null,
    ...overrides,
  };
}

function makeMessages(): AgentMessageResponse[] {
  return [
    {
      id: "msg-1",
      session_id: "session-1",
      role: "user",
      content: "Make it brighter",
      created_at: "2026-01-01T00:00:00Z",
    },
    {
      id: "msg-2",
      session_id: "session-1",
      role: "assistant",
      content: "Prepared a 2-step edit plan for confirmation.",
      plan_id: "plan-1",
      plan: makePlan(),
      meta: {
        mode: "plan",
        suggestions: ["Warm up the tones", "Undo last edit"],
      },
      created_at: "2026-01-01T00:00:01Z",
    },
  ];
}

describe("AgentBar", () => {
  afterEach(() => {
    cleanup();
  });

  it("lists canvas layers for @ mentions and inserts the chosen layer", () => {
    const onSubmit = vi.fn();
    render(
      <AgentBar
        onSubmit={onSubmit}
        layers={[
          { id: "layer-1", name: "ProductBag" },
          { id: "layer-2", name: "Backdrop" },
        ]}
      />,
    );

    const input = screen.getByRole("textbox") as HTMLInputElement;
    fireEvent.change(input, { target: { value: "put @" } });

    expect(screen.getByRole("list", { name: i18n.t("agentBar.mentionLayers") })).toBeTruthy();
    fireEvent.mouseDown(screen.getByRole("button", { name: "@ProductBag" }));

    expect(input.value).toBe("put @ProductBag ");
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));

    expect(onSubmit).toHaveBeenCalledWith("put @ProductBag", false);
  });

  it("preserves collapsed idle capsule layout bounds", () => {
    const { container } = render(<AgentBar onGenerate={() => {}} />);
    const island = container.querySelector(".studio-prompt");
    expect(island).toBeTruthy();
    expect(island?.className).toContain("bottom-14");
    expect(island?.className).toContain("min-w-[480px]");
    expect(island?.className).toContain("max-w-[600px]");

    const input = screen.getByRole("textbox");
    expect(input.className).toContain("text-sm");
    expect(screen.getByRole("button", { name: i18n.t("agentBar.generate") })).toBeTruthy();
  });

  it("expands drawer on toggle and renders messages and inline PlanReviewCard without raw tool_name", () => {
    const onConfirmPlan = vi.fn();
    const onSubmit = vi.fn();
    const messages = makeMessages();
    const livePlan = makePlan({
      status: "running",
      dag_steps: [
        {
          step_id: "step_0",
          tool_name: "adjust_color",
          status: "running",
          description: "Increase exposure",
        },
        {
          step_id: "step_1",
          tool_name: "flip_horizontal",
          status: "waiting",
        },
      ],
    });

    render(
      <AgentBar
        messages={messages}
        activePlan={livePlan}
        onSubmit={onSubmit}
        onConfirmPlan={onConfirmPlan}
      />,
    );

    expect(screen.queryByText("Make it brighter")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.expandDrawer") }));

    expect(screen.getByText("Make it brighter")).toBeTruthy();
    expect(screen.getByText(i18n.t("agentBar.planSummary.running"))).toBeTruthy();
    expect(screen.queryByText("Prepared a 2-step edit plan for confirmation.")).toBeNull();
    expect(screen.getByText(i18n.t("planReview.toolTitles.adjust_color"))).toBeTruthy();
    expect(screen.getByText(i18n.t("planReview.toolTitles.flip_horizontal"))).toBeTruthy();
    expect(screen.getByText(i18n.t("planReview.stepStatus.running"))).toBeTruthy();

    // Internal tool identifiers and mode tags must stay out of the default view
    expect(screen.queryByText(/adjust_color/)).toBeNull();
    expect(screen.queryByText(/flip_horizontal/)).toBeNull();

    // Suggestion chips submit directly
    fireEvent.click(screen.getByRole("button", { name: "Warm up the tones" }));
    expect(onSubmit).toHaveBeenCalledWith("Warm up the tones", false);
  });

  it("toggles the selection context badge and passes includeSelection on submit", () => {
    const onSubmit = vi.fn();
    render(<AgentBar hasSelection onSubmit={onSubmit} />);

    const badge = screen.getByRole("button", { name: i18n.t("agentBar.selectionBadge") });
    expect(badge.getAttribute("aria-pressed")).toBe("true");

    const input = screen.getByRole("textbox");
    fireEvent.change(input, { target: { value: "remove object" } });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));
    expect(onSubmit).toHaveBeenLastCalledWith("remove object", true);

    fireEvent.click(badge);
    expect(badge.getAttribute("aria-pressed")).toBe("false");

    fireEvent.change(input, { target: { value: "brighten whole photo" } });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));
    expect(onSubmit).toHaveBeenLastCalledWith("brighten whole photo", false);
  });

  it("renders localized planSummary by plan status while preserving reply, unsupported, and verify content", () => {
    const statuses: Array<{
      status: PlanResponse["status"];
      expected: string;
    }> = [
      { status: "pending_confirm", expected: i18n.t("agentBar.planSummary.pendingConfirm") },
      { status: "queued", expected: i18n.t("agentBar.planSummary.running") },
      { status: "running", expected: i18n.t("agentBar.planSummary.running") },
      { status: "completed", expected: i18n.t("agentBar.planSummary.completed") },
      { status: "failed", expected: i18n.t("agentBar.planSummary.failed") },
      { status: "cancelled", expected: i18n.t("agentBar.planSummary.cancelled") },
    ];

    for (const { status, expected } of statuses) {
      const messages: AgentMessageResponse[] = [
        {
          id: `plan-msg-${status}`,
          session_id: "session-1",
          role: "assistant",
          content: "Raw English backend summary",
          plan_id: `plan-${status}`,
          plan: makePlan({ id: `plan-${status}`, status }),
          meta: { mode: "plan" },
          created_at: "2026-01-01T00:00:00Z",
        },
        {
          id: `reply-msg-${status}`,
          session_id: "session-1",
          role: "assistant",
          content: "Try raising shadows slightly.",
          meta: { mode: "reply" },
          created_at: "2026-01-01T00:00:01Z",
        },
        {
          id: `unsupported-msg-${status}`,
          session_id: "session-1",
          role: "assistant",
          content: "I can only help with photo editing.",
          meta: { mode: "unsupported" },
          created_at: "2026-01-01T00:00:02Z",
        },
        {
          id: `verify-msg-${status}`,
          session_id: "session-1",
          role: "verify",
          content: "Exposure looks balanced.",
          created_at: "2026-01-01T00:00:03Z",
        },
      ];

      render(<AgentBar messages={messages} isExpanded />);

      expect(screen.getByText(expected)).toBeTruthy();
      expect(screen.queryByText("Raw English backend summary")).toBeNull();
      expect(screen.getByText("Try raising shadows slightly.")).toBeTruthy();
      expect(screen.getByText("I can only help with photo editing.")).toBeTruthy();
      expect(screen.getByText("Exposure looks balanced.")).toBeTruthy();
      cleanup();
    }
  });

  it("expands uncontrolled AgentBar on first turn and hides toggle when empty", async () => {
    const onSubmit = vi.fn();
    const { rerender } = render(<AgentBar onSubmit={onSubmit} />);

    expect(screen.queryByRole("button", { name: i18n.t("agentBar.expandDrawer") })).toBeNull();
    expect(screen.queryByRole("button", { name: i18n.t("agentBar.collapseDrawer") })).toBeNull();

    fireEvent.change(screen.getByRole("textbox"), { target: { value: "Brighten photo" } });
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.generate") }));
    expect(onSubmit).toHaveBeenCalledWith("Brighten photo", false);

    rerender(<AgentBar onSubmit={onSubmit} isSubmitting />);
    expect(screen.getByText(i18n.t("agentBar.thinking"))).toBeTruthy();

    // Failed first turn returns to empty messages and leaves no dangling collapse chevron
    rerender(<AgentBar onSubmit={onSubmit} isSubmitting={false} messages={[]} />);
    expect(screen.queryByRole("button", { name: i18n.t("agentBar.collapseDrawer") })).toBeNull();
    expect(screen.queryByRole("button", { name: i18n.t("agentBar.expandDrawer") })).toBeNull();
    await waitFor(() => expect(screen.queryByText(i18n.t("agentBar.thinking"))).toBeNull());

    // Controlled expanded with empty items also hides toggle
    rerender(<AgentBar onSubmit={onSubmit} isExpanded messages={[]} />);
    expect(screen.queryByRole("button", { name: i18n.t("agentBar.collapseDrawer") })).toBeNull();
  });

  it("keeps the composer and its draft while a task runs", () => {
    const activeTask = {
      event_type: "run_queued" as const,
      session_id: "session-1",
      tool_run_id: "run-1",
      tool_name: "remove_background",
      progress: 0,
      status: "queued" as const,
    };
    const { rerender } = render(<AgentBar onGenerate={() => {}} />);

    fireEvent.change(screen.getByRole("textbox"), {
      target: { value: "keep this draft" },
    });

    rerender(<AgentBar onGenerate={() => {}} activeTask={activeTask} />);

    expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("keep this draft");
    expect(screen.getByText(i18n.t("agentBar.task.removeBackground"))).toBeTruthy();
    expect(screen.getByText("0%")).toBeTruthy();

    rerender(<AgentBar onGenerate={() => {}} activeTask={null} />);

    expect((screen.getByRole("textbox") as HTMLInputElement).value).toBe("keep this draft");
  });

  it("renders drawer toggle in running header when itemCount > 0", async () => {
    const activeTask = {
      event_type: "progress" as const,
      session_id: "session-1",
      tool_run_id: "run-1",
      tool_name: "remove_background",
      progress: 40,
      status: "running" as const,
    };

    const { rerender } = render(
      <AgentBar messages={[]} activeTask={activeTask} onCancelTask={vi.fn()} />,
    );
    expect(screen.queryByRole("button", { name: i18n.t("agentBar.expandDrawer") })).toBeNull();
    expect(screen.queryByRole("button", { name: i18n.t("agentBar.collapseDrawer") })).toBeNull();

    rerender(<AgentBar messages={makeMessages()} activeTask={activeTask} onCancelTask={vi.fn()} />);
    expect(screen.queryByText("Make it brighter")).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.expandDrawer") }));
    expect(screen.getByText("Make it brighter")).toBeTruthy();

    const collapseButtons = screen.getAllByRole("button", {
      name: i18n.t("agentBar.collapseDrawer"),
    });
    expect(collapseButtons).toHaveLength(1);

    fireEvent.click(collapseButtons[0]);
    await waitFor(() => expect(screen.queryByText("Make it brighter")).toBeNull());
  });

  it("renders verify status badges, caps suggestion chips at 3, avoids duplicate PlanReviewCard, and submits clicked chip", () => {
    const statusCases: Array<{
      verifyStatus: "passed" | "refined" | "needs_user_action";
      expectedBadge: string;
    }> = [
      { verifyStatus: "passed", expectedBadge: i18n.t("agentBar.verifyStatus.passed") },
      { verifyStatus: "refined", expectedBadge: i18n.t("agentBar.verifyStatus.refined") },
      {
        verifyStatus: "needs_user_action",
        expectedBadge: i18n.t("agentBar.verifyStatus.needsUserAction"),
      },
    ];

    for (const { verifyStatus, expectedBadge } of statusCases) {
      const onSubmit = vi.fn();
      const completedPlan = makePlan({ id: "plan-verify", status: "completed" });
      const messages: AgentMessageResponse[] = [
        {
          id: `verify-${verifyStatus}`,
          session_id: "session-1",
          role: "verify",
          content: "Checked text legibility and exposure.",
          plan_id: "plan-verify",
          plan: completedPlan,
          meta: {
            verify_status: verifyStatus,
            issues: ["adjust_color internal issue should stay hidden"],
            suggestions: [
              "Increase text contrast",
              "Warm up highlights",
              "Crop tighter",
              "Fourth suggestion should be capped",
            ],
          },
          created_at: "2026-01-01T00:00:05Z",
        },
      ];

      render(
        <AgentBar messages={messages} activePlan={completedPlan} isExpanded onSubmit={onSubmit} />,
      );

      expect(screen.getByText(i18n.t("agentBar.verifyLabel"))).toBeTruthy();
      expect(screen.getByText(expectedBadge)).toBeTruthy();
      expect(screen.getByText("Checked text legibility and exposure.")).toBeTruthy();

      // Verify bubbles must not render a duplicate inline PlanReviewCard
      expect(screen.queryByText(i18n.t("planReview.title"))).toBeNull();
      expect(screen.queryByText("Increase exposure")).toBeNull();

      // Internal tool names / raw issues must stay out of the default view
      expect(screen.queryByText(/adjust_color/)).toBeNull();

      // Suggestion chips are capped at 3
      expect(screen.getByRole("button", { name: "Increase text contrast" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Warm up highlights" })).toBeTruthy();
      expect(screen.getByRole("button", { name: "Crop tighter" })).toBeTruthy();
      expect(
        screen.queryByRole("button", { name: "Fourth suggestion should be capped" }),
      ).toBeNull();

      fireEvent.click(screen.getByRole("button", { name: "Increase text contrast" }));
      expect(onSubmit).toHaveBeenCalledWith("Increase text contrast", false);

      cleanup();
    }
  });

  it("renders three-option mode selector defaulting to auto and disables while running or submitting", () => {
    const onModeChange = vi.fn();
    const { rerender } = render(<AgentBar onModeChange={onModeChange} />);

    const autoBtn = screen.getByRole("button", { name: i18n.t("agentBar.modeSelector.auto") });
    const reactBtn = screen.getByRole("button", { name: i18n.t("agentBar.modeSelector.react") });
    const planBtn = screen.getByRole("button", { name: i18n.t("agentBar.modeSelector.plan") });

    expect(autoBtn.getAttribute("aria-pressed")).toBe("true");
    expect(reactBtn.getAttribute("aria-pressed")).toBe("false");
    expect(planBtn.getAttribute("aria-pressed")).toBe("false");
    expect((autoBtn as HTMLButtonElement).disabled).toBe(false);

    fireEvent.click(reactBtn);
    expect(onModeChange).toHaveBeenCalledWith("react");
    expect(reactBtn.getAttribute("aria-pressed")).toBe("true");

    rerender(<AgentBar mode="react" isSubmitting onModeChange={onModeChange} />);
    expect((autoBtn as HTMLButtonElement).disabled).toBe(true);
    expect((reactBtn as HTMLButtonElement).disabled).toBe(true);
    expect((planBtn as HTMLButtonElement).disabled).toBe(true);

    rerender(
      <AgentBar
        mode="plan"
        activeTask={{
          event_type: "progress",
          session_id: "session-1",
          tool_run_id: "run-1",
          tool_name: "remove_background",
          progress: 50,
          status: "running",
        }}
        onModeChange={onModeChange}
      />,
    );
    expect((autoBtn as HTMLButtonElement).disabled).toBe(true);
    expect((reactBtn as HTMLButtonElement).disabled).toBe(true);
    expect((planBtn as HTMLButtonElement).disabled).toBe(true);
  });

  it("renders ReactTraceList without PlanReviewCard for ReAct turns and PlanReviewCard without ReactTraceList for plan turns", () => {
    const reactMessages: AgentMessageResponse[] = [
      {
        id: "u-react",
        session_id: "session-1",
        role: "user",
        content: "先提亮一点看看效果",
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: "a-react",
        session_id: "session-1",
        role: "assistant",
        content: "已提亮曝光至 +0.25。",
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
              observation: "adjust_color: rev #1; exposure=+0.25",
            },
          ],
        },
        created_at: "2026-01-01T00:00:01Z",
      },
    ];

    render(<AgentBar messages={reactMessages} isExpanded />);
    expect(screen.getByTestId("react-trace-list")).toBeTruthy();
    expect(screen.getByText(i18n.t("planReview.toolTitles.adjust_color"))).toBeTruthy();
    expect(screen.queryByText("adjust_color")).toBeNull();
    expect(screen.getByText("adjust_color: rev #1; exposure=+0.25")).toBeTruthy();
    expect(screen.getByTestId("resolved-mode-badge").textContent).toBe(
      i18n.t("agentBar.resolvedMode.react"),
    );
    expect(screen.queryByText(i18n.t("planReview.title"))).toBeNull();

    cleanup();

    const planMessages: AgentMessageResponse[] = [
      {
        id: "a-plan",
        session_id: "session-1",
        role: "assistant",
        content: "Prepared edit plan.",
        plan_id: "plan-1",
        plan: makePlan(),
        meta: {
          mode: "plan",
          resolved_mode: "plan",
          stop_reason: "pending_confirm",
        },
        created_at: "2026-01-01T00:00:02Z",
      },
    ];

    render(<AgentBar messages={planMessages} isExpanded />);
    expect(screen.getByText(i18n.t("planReview.title"))).toBeTruthy();
    expect(screen.queryByTestId("react-trace-list")).toBeNull();
    expect(screen.getByTestId("resolved-mode-badge").textContent).toBe(
      i18n.t("agentBar.resolvedMode.plan"),
    );
  });

  it("docks expanded conversation drawer without shifting composer and collapses on Escape while preserving draft", async () => {
    const onExpandedChange = vi.fn();
    const { container } = render(
      <AgentBar messages={makeMessages()} isExpanded onExpandedChange={onExpandedChange} />,
    );

    const drawer = screen.getByTestId("agent-conversation-drawer");
    expect(drawer.className).toContain("is-expanded");
    expect(drawer.className).toContain("min-[900px]:left-[76px]");
    expect(drawer.className).toContain("min-[900px]:max-w-[380px]");

    const composer = container.querySelector(".studio-prompt");
    expect(composer?.className).toContain("min-w-[480px]");
    expect(composer?.className).not.toContain("left-[76px]");

    const input = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: "keep draft on escape" } });
    fireEvent.keyDown(window, { key: "Escape" });

    expect(onExpandedChange).toHaveBeenCalledWith(false);
    expect(input.value).toBe("keep draft on escape");
  });

  it("shows localized quick prompt chips for populated vs blank canvases", () => {
    const onSubmit = vi.fn();
    const { rerender } = render(<AgentBar messages={[]} onSubmit={onSubmit} />);

    expect(screen.getByTestId("agent-quick-prompts")).toBeTruthy();
    const warmChip = screen.getByRole("button", { name: i18n.t("agentBar.quickPrompts.warmFilm") });
    fireEvent.click(warmChip);
    expect(onSubmit).toHaveBeenCalledWith(i18n.t("agentBar.quickPrompts.warmFilm"), false);

    rerender(<AgentBar messages={[]} layers={[]} onSubmit={onSubmit} />);
    expect(
      screen.getByRole("button", { name: i18n.t("agentBar.blankQuickPrompts.sunsetPortrait") }),
    ).toBeTruthy();
    expect(
      screen.queryByRole("button", { name: i18n.t("agentBar.quickPrompts.removeBg") }),
    ).toBeNull();

    rerender(<AgentBar messages={makeMessages()} layers={[]} onSubmit={onSubmit} />);
    expect(screen.queryByTestId("agent-quick-prompts")).toBeNull();
  });

  it("supports multi-line Shift+Enter, IME-safe Enter submit, ArrowUp recall, draft retention, and turn stop", async () => {
    const onSubmit = vi.fn().mockResolvedValueOnce(false);
    const onCancelTurn = vi.fn();
    const { rerender } = render(
      <AgentBar messages={makeMessages()} onSubmit={onSubmit} onCancelTurn={onCancelTurn} />,
    );

    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;

    // ArrowUp when empty populates the latest user message
    fireEvent.keyDown(textarea, { key: "ArrowUp" });
    expect(textarea.value).toBe("Make it brighter");

    // Shift+Enter does not submit
    fireEvent.keyDown(textarea, { key: "Enter", shiftKey: true });
    expect(onSubmit).not.toHaveBeenCalled();

    // IME composing Enter does not submit
    fireEvent.keyDown(textarea, {
      key: "Enter",
      isComposing: true,
    });
    expect(onSubmit).not.toHaveBeenCalled();

    // Plain Enter submits and retains draft when onSubmit returns false
    fireEvent.keyDown(textarea, { key: "Enter" });
    await waitFor(() => expect(onSubmit).toHaveBeenCalledWith("Make it brighter", false));
    expect(textarea.value).toBe("Make it brighter");

    // Stop button appears while submitting and invokes onCancelTurn
    rerender(
      <AgentBar
        messages={makeMessages()}
        isSubmitting
        onSubmit={onSubmit}
        onCancelTurn={onCancelTurn}
      />,
    );
    const stopBtn = screen.getByRole("button", { name: i18n.t("agentBar.stopTurn") });
    fireEvent.click(stopBtn);
    expect(onCancelTurn).toHaveBeenCalledTimes(1);
  });

  it("matches @layer mentions containing spaces, opens via @ trigger button, and renders removable chips up to 4", () => {
    const onSubmit = vi.fn();
    render(
      <AgentBar
        onSubmit={onSubmit}
        layers={[
          { id: "l1", name: "Base Image" },
          { id: "l2", name: "Subject Layer" },
          { id: "l3", name: "Sky" },
          { id: "l4", name: "Logo" },
          { id: "l5", name: "Watermark" },
        ]}
      />,
    );

    const textarea = screen.getByRole("textbox") as HTMLTextAreaElement;
    fireEvent.change(textarea, { target: { value: "edit @Base " } });

    expect(screen.getByRole("list", { name: i18n.t("agentBar.mentionLayers") })).toBeTruthy();
    fireEvent.mouseDown(screen.getByRole("button", { name: "@Base Image" }));
    expect(textarea.value).toBe("edit @Base Image ");

    // Clicking @ trigger button adds another layer and renders removable reference chips
    fireEvent.click(screen.getByRole("button", { name: i18n.t("agentBar.mentionLayers") }));
    fireEvent.mouseDown(screen.getByRole("button", { name: "@Subject Layer" }));

    const chipsContainer = screen.getByTestId("agent-reference-chips");
    expect(chipsContainer.textContent).toContain("@Base Image");
    expect(chipsContainer.textContent).toContain("@Subject Layer");

    fireEvent.click(
      screen.getByRole("button", {
        name: i18n.t("agentBar.removeReference", { name: "Base Image" }),
      }),
    );
    expect(textarea.value).not.toContain("@Base Image");
    expect(textarea.value).toContain("@Subject Layer");
  });

  it("renders retried_passed and skipped QA verify status badges with role=status", () => {
    const cases: Array<{
      status: "retried_passed" | "skipped";
      labelKey: "agentBar.verifyStatus.retriedPassed" | "agentBar.verifyStatus.skipped";
    }> = [
      { status: "retried_passed", labelKey: "agentBar.verifyStatus.retriedPassed" },
      { status: "skipped", labelKey: "agentBar.verifyStatus.skipped" },
    ];

    for (const { status, labelKey } of cases) {
      render(
        <AgentBar
          isExpanded
          messages={[
            {
              id: `verify-${status}`,
              session_id: "session-1",
              role: "verify",
              content: "QA verification finished.",
              meta: { verify_status: status },
              created_at: "2026-01-01T00:00:02Z",
            },
          ]}
        />,
      );

      const statusBadge = screen.getByRole("status");
      expect(statusBadge.textContent).toContain(i18n.t(labelKey));
      cleanup();
    }
  });

  it("renders per-turn Hold to Compare, Split Compare, and Revert actions and disables Revert while running", () => {
    const onHoldCompareStart = vi.fn();
    const onHoldCompareEnd = vi.fn();
    const onCompareRevision = vi.fn();
    const onRevertRevision = vi.fn();
    const revisions = [
      {
        id: "rev-3",
        revision_number: 3,
        parent_revision_id: "rev-2",
        created_at: "2026-01-01T00:00:00Z",
      },
      {
        id: "rev-4",
        revision_number: 4,
        parent_revision_id: "rev-3",
        created_at: "2026-01-01T00:01:00Z",
      },
      {
        id: "rev-5",
        revision_number: 5,
        parent_revision_id: "rev-4",
        created_at: "2026-01-01T00:02:00Z",
      },
    ];
    const messages: AgentMessageResponse[] = [
      {
        id: "msg-react-1",
        session_id: "session-1",
        role: "assistant",
        content: "Applied warm color grading.",
        meta: {
          resolved_mode: "react",
          stop_reason: "completed",
          react_trace: [
            { iteration: 1, tool: "adjust_color", status: "succeeded", revision_id: "rev-4" },
            { iteration: 2, tool: "rotate_layer", status: "succeeded", revision_id: "rev-5" },
          ],
        },
        created_at: "2026-01-01T00:02:00Z",
      },
    ];

    const { rerender } = render(
      <AgentBar
        isExpanded
        messages={messages}
        revisions={revisions}
        currentRevisionId="rev-5"
        onHoldCompareStart={onHoldCompareStart}
        onHoldCompareEnd={onHoldCompareEnd}
        onCompareRevision={onCompareRevision}
        onRevertRevision={onRevertRevision}
      />,
    );

    expect(screen.getByTestId("turn-result-actions")).toBeTruthy();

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
    expect(onCompareRevision).toHaveBeenCalledWith("rev-3");

    const revertBtn = screen.getByRole("button", {
      name: i18n.t("agentBar.turnActions.revertBeforeTurn"),
    }) as HTMLButtonElement;
    expect(revertBtn.disabled).toBe(false);
    fireEvent.click(revertBtn);
    expect(onRevertRevision).toHaveBeenCalledWith("rev-3");

    rerender(
      <AgentBar
        isExpanded
        messages={messages}
        revisions={revisions}
        currentRevisionId="rev-5"
        activeTask={{
          event_type: "progress",
          session_id: "session-1",
          tool_run_id: "run-1",
          tool_name: "remove_background",
          progress: 50,
          status: "running",
        }}
        onHoldCompareStart={onHoldCompareStart}
        onHoldCompareEnd={onHoldCompareEnd}
        onCompareRevision={onCompareRevision}
        onRevertRevision={onRevertRevision}
      />,
    );

    const disabledRevertBtn = screen.getByRole("button", {
      name: i18n.t("agentBar.turnActions.revertBeforeTurn"),
    }) as HTMLButtonElement;
    expect(disabledRevertBtn.disabled).toBe(true);
  });
});
