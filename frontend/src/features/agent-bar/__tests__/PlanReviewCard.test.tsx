import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { ExecutionTraceResponse, PlanResponse } from "../../../api/generated/types.gen";
import i18n from "../../../i18n";
import { PlanReviewCard } from "../PlanReviewCard";

vi.mock("../../../api/generated/sdk.gen", async (importOriginal) => {
  const actual = await importOriginal<typeof import("../../../api/generated/sdk.gen")>();
  return {
    ...actual,
    readPlanTraceApiSessionsSessionIdPlansPlanIdTraceGet: vi.fn(),
  };
});

import { readPlanTraceApiSessionsSessionIdPlansPlanIdTraceGet } from "../../../api/generated/sdk.gen";

function renderWithQuery(ui: ReactNode) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(<QueryClientProvider client={client}>{ui}</QueryClientProvider>);
}

function makeTrace(recorded: boolean): ExecutionTraceResponse {
  return {
    recorded,
    session_id: "11111111-1111-1111-1111-111111111111",
    plan_id: "plan-1",
    status: "failed",
    duration_ms: 2100,
    total_cost: 0.08,
    steps: recorded
      ? [
          {
            step_id: "step_0",
            tool_name: "remove_background",
            tool_run_id: "run-1",
            status: "failed",
            duration_ms: 2000,
            cost: 0.08,
            source: "cloud:fal/birefnet",
            sources: ["cloud:fal/birefnet"],
            fallback_reason: null,
            attempts: [
              {
                task: "remove_background",
                provider: "fal",
                model: "birefnet",
                ordinal: 1,
                outcome: "timeout",
                duration_ms: 2000,
                used: false,
              },
            ],
            attempts_truncated: false,
            error_message: "upstream rejected",
          },
        ]
      : [],
  };
}

function makePlan(status: PlanResponse["status"]): PlanResponse {
  return {
    id: "plan-1",
    session_id: "11111111-1111-1111-1111-111111111111",
    base_revision_id: null,
    user_prompt: "flip and brighten",
    status,
    dag_steps: [
      {
        step_id: "step_0",
        tool_name: "flip_horizontal",
        status: "succeeded",
        description: "Flip horizontally",
      },
      {
        step_id: "step_1",
        tool_name: "adjust_color",
        status: "running",
        description: "Brighten",
      },
    ],
    created_at: "2026-01-01T00:00:00Z",
    error_message: null,
  };
}

describe("PlanReviewCard status-aware actions", () => {
  afterEach(() => cleanup());

  it("shows confirm and cancel for pending_confirm", () => {
    render(
      <PlanReviewCard
        plan={makePlan("pending_confirm")}
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
        onRetry={() => {}}
      />,
    );
    expect(screen.getByRole("button", { name: i18n.t("planReview.confirm") })).toBeTruthy();
    expect(screen.getByRole("button", { name: i18n.t("planReview.cancel") })).toBeTruthy();
    expect(screen.queryByRole("button", { name: i18n.t("planReview.retry") })).toBeNull();
  });

  it("shows only cancel while running", () => {
    render(
      <PlanReviewCard
        plan={makePlan("running")}
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
        onRetry={() => {}}
      />,
    );
    expect(screen.queryByRole("button", { name: i18n.t("planReview.confirm") })).toBeNull();
    expect(screen.getByRole("button", { name: i18n.t("planReview.cancel") })).toBeTruthy();
    expect(screen.queryByRole("button", { name: i18n.t("planReview.retry") })).toBeNull();
  });

  it("shows only retry when failed and invokes callbacks", () => {
    const onRetry = vi.fn();
    const onCancel = vi.fn();
    const onDismiss = vi.fn();
    render(
      <PlanReviewCard
        plan={makePlan("failed")}
        onConfirm={() => {}}
        onCancel={onCancel}
        onDismiss={onDismiss}
        onRetry={onRetry}
      />,
    );
    expect(screen.getByRole("button", { name: i18n.t("planReview.retry") })).toBeTruthy();
    expect(screen.queryByRole("button", { name: i18n.t("planReview.confirm") })).toBeNull();
    expect(screen.queryByRole("button", { name: i18n.t("planReview.cancel") })).toBeNull();

    fireEvent.click(screen.getByRole("button", { name: i18n.t("planReview.retry") }));
    expect(onRetry).toHaveBeenCalledTimes(1);
    expect(onCancel).not.toHaveBeenCalled();
    expect(onDismiss).not.toHaveBeenCalled();
  });

  it("dismisses a terminal plan without cancelling it", () => {
    const onCancel = vi.fn();
    const onDismiss = vi.fn();
    render(
      <PlanReviewCard
        plan={makePlan("completed")}
        onConfirm={() => {}}
        onCancel={onCancel}
        onDismiss={onDismiss}
        onRetry={() => {}}
      />,
    );

    fireEvent.click(screen.getByTitle(i18n.t("planReview.dismiss")));
    expect(onDismiss).toHaveBeenCalledTimes(1);
    expect(onCancel).not.toHaveBeenCalled();
  });

  it("shows the persisted failure reason", () => {
    const plan = makePlan("failed");
    plan.error_message = "generate_image: upstream rejected";
    render(
      <PlanReviewCard
        plan={plan}
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
        onRetry={() => {}}
      />,
    );
    expect(screen.getByRole("alert").textContent).toContain("generate_image: upstream rejected");
  });

  it("localizes a failed step from its error code", () => {
    const plan = makePlan("failed");
    plan.dag_steps = [
      {
        step_id: "step_0",
        tool_name: "erase_selection",
        status: "failed",
        description: "Erase the dog",
        error_message: "Selection contains no selected pixel",
        error_code: "selection.empty",
        error_params: { task: "erase_selection", prompt: "the dog" },
      },
    ];
    render(
      <PlanReviewCard
        plan={plan}
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
        onRetry={() => {}}
      />,
    );

    expect(screen.getByRole("alert").textContent).toBe(i18n.t("errors.selection.empty"));
  });

  it("renders a status badge for every step", () => {
    render(
      <PlanReviewCard
        plan={makePlan("running")}
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
        onRetry={() => {}}
      />,
    );
    expect(screen.getByText(i18n.t("planReview.stepStatus.succeeded"))).toBeTruthy();
    expect(screen.getByText(i18n.t("planReview.stepStatus.running"))).toBeTruthy();
  });

  it("loads and shows the execution trace after expanding", async () => {
    vi.mocked(readPlanTraceApiSessionsSessionIdPlansPlanIdTraceGet).mockResolvedValue({
      data: makeTrace(true),
    } as never);

    renderWithQuery(
      <PlanReviewCard
        plan={makePlan("failed")}
        sessionId="11111111-1111-1111-1111-111111111111"
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
        onRetry={() => {}}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: i18n.t("planReview.traceToggle") }));

    expect(
      await screen.findAllByText((content) => content.includes("fal/birefnet")),
    ).not.toHaveLength(0);
    expect(screen.getByText("upstream rejected")).toBeTruthy();
  });

  it("shows the empty trace message when nothing was recorded", async () => {
    vi.mocked(readPlanTraceApiSessionsSessionIdPlansPlanIdTraceGet).mockResolvedValue({
      data: makeTrace(false),
    } as never);

    renderWithQuery(
      <PlanReviewCard
        plan={makePlan("completed")}
        sessionId="11111111-1111-1111-1111-111111111111"
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
        onRetry={() => {}}
      />,
    );

    fireEvent.click(screen.getByRole("button", { name: i18n.t("planReview.traceToggle") }));

    expect(await screen.findByText(i18n.t("planReview.traceEmpty"))).toBeTruthy();
  });

  it("renders inline with localized step titles and parameter summaries instead of raw tool names", async () => {
    await i18n.changeLanguage("zh-CN");
    const plan = makePlan("pending_confirm");
    plan.dag_steps = [
      {
        step_id: "step_0",
        tool_name: "flip_horizontal",
        status: "waiting",
        description: "Flip layer or canvas horizontally",
      },
      {
        step_id: "step_1",
        tool_name: "adjust_color",
        status: "waiting",
        description: "Adjust 11 color parameters",
        input_params: { exposure: 0.35, temperature: 0.2 },
      },
      {
        step_id: "step_2",
        tool_name: "unknown_custom_tool",
        status: "waiting",
      },
    ];

    const { container } = render(
      <PlanReviewCard
        inline
        plan={plan}
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
      />,
    );

    const card = container.firstElementChild;
    expect(card?.className).toContain("w-full");
    expect(card?.className).not.toContain("fixed");
    expect(screen.queryByTitle(i18n.t("planReview.dismiss"))).toBeNull();
    expect(screen.getByText("水平翻转图层")).toBeTruthy();
    expect(screen.getByText("调整画面色彩")).toBeTruthy();
    expect(screen.getByText("曝光 +0.35 · 色温 +0.2")).toBeTruthy();
    expect(screen.getByText(i18n.t("planReview.stepFallback"))).toBeTruthy();
    expect(screen.queryByText("Flip layer or canvas horizontally")).toBeNull();
    expect(screen.queryByText("flip_horizontal")).toBeNull();
  });

  it("collapses inline completed and cancelled plans into an expandable summary row", () => {
    for (const status of ["completed", "cancelled"] as const) {
      render(
        <PlanReviewCard inline plan={makePlan(status)} onConfirm={() => {}} onCancel={() => {}} />,
      );

      const summary = screen.getByTestId("collapsed-plan-summary");
      expect(summary.getAttribute("aria-expanded")).toBe("false");
      expect(screen.queryByText("“flip and brighten”")).toBeNull();

      fireEvent.click(summary);
      expect(screen.getByText(i18n.t("planReview.title"))).toBeTruthy();
      expect(screen.getByRole("button", { name: i18n.t("planReview.collapse") })).toBeTruthy();

      fireEvent.click(screen.getByRole("button", { name: i18n.t("planReview.collapse") }));
      expect(screen.getByTestId("collapsed-plan-summary")).toBeTruthy();
      cleanup();
    }
  });

  it("keeps pointer events enabled when docked inside bottom dock", () => {
    const { container } = render(
      <PlanReviewCard
        docked
        plan={makePlan("pending_confirm")}
        onConfirm={() => {}}
        onCancel={() => {}}
        onDismiss={() => {}}
      />,
    );

    expect(container.firstElementChild?.className).toContain("pointer-events-auto");
  });

  it("renders localized QA status badges with role=status across all QA outcomes", () => {
    const statuses = ["passed", "retried_passed", "needs_user_action", "skipped"] as const;
    for (const verifyStatus of statuses) {
      render(
        <PlanReviewCard
          plan={{
            ...makePlan("completed"),
            verify_status: verifyStatus,
          }}
          onConfirm={() => {}}
          onCancel={() => {}}
        />,
      );

      const badge = screen.getByRole("status");
      expect(badge.getAttribute("data-testid")).toBe("plan-qa-badge");
      expect(badge.textContent).toContain(i18n.t(`planReview.qa.status.${verifyStatus}`));
      cleanup();
    }
  });

  it("toggles accessible QA provenance drawer showing defects, retry count, params, and revision link", () => {
    const onSelectRevision = vi.fn();
    const retriedRevId = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
    const plan: PlanResponse = {
      ...makePlan("completed"),
      verify_status: "retried_passed",
      qa_enabled: true,
      qa_retry_count: 1,
      qa_report: {
        verdict: "pass",
        defects: [],
        retry_count: 1,
        max_retries: 1,
        mode: "mock",
        provenance: [
          {
            attempt: 1,
            source_revision_id: "11111111-2222-3333-4444-555555555555",
            retried_revision_id: retriedRevId,
            tool_run_id: "99999999-8888-7777-6666-555555555555",
            trigger_defects: ["cutout_halo"],
            adjusted_params: { feather_px: 1, edge_decontaminate: true },
            outcome: "retried_passed",
          },
        ],
      },
    };

    render(
      <PlanReviewCard
        plan={plan}
        onConfirm={() => {}}
        onCancel={() => {}}
        onSelectRevision={onSelectRevision}
      />,
    );

    const badge = screen.getByRole("status");
    expect(badge.getAttribute("data-testid")).toBe("plan-qa-badge");
    expect(badge.textContent).toContain(i18n.t("planReview.qa.status.retried_passed"));
    expect(badge.className).toContain("bg-[var(--color-success-surface)]");
    expect(badge.className).toContain("text-[var(--color-success-text)]");

    const toggle = screen.getByTestId("plan-qa-provenance-toggle");
    expect(toggle.getAttribute("aria-expanded")).toBe("false");
    const panelId = toggle.getAttribute("aria-controls");
    expect(panelId).toBeTruthy();
    expect(screen.queryByTestId("plan-qa-provenance-panel")).toBeNull();

    fireEvent.click(toggle);
    expect(toggle.getAttribute("aria-expanded")).toBe("true");

    const panel = screen.getByTestId("plan-qa-provenance-panel");
    expect(panel.id).toBe(panelId);
    expect(panel.textContent).toContain(i18n.t("planReview.qa.retryCounter", { count: 1, max: 1 }));
    expect(panel.textContent).toContain(i18n.t("planReview.qa.defects.cutout_halo"));
    expect(panel.textContent).toContain("feather_px=1");
    expect(panel.textContent).toContain(i18n.t("planReview.qa.outcomes.retried_passed"));

    const revButton = screen.getByRole("button", {
      name: i18n.t("planReview.qa.revisionLink", { id: retriedRevId.slice(0, 8) }),
    });
    fireEvent.click(revButton);
    expect(onSelectRevision).toHaveBeenCalledWith(retriedRevId);
  });

  it("renders a non-interactive span for retried revision when onSelectRevision is omitted", () => {
    const retriedRevId = "aaaaaaaa-bbbb-cccc-dddd-eeeeeeeeeeee";
    const plan: PlanResponse = {
      ...makePlan("completed"),
      verify_status: "retried_passed",
      qa_enabled: true,
      qa_retry_count: 1,
      qa_report: {
        verdict: "pass",
        defects: [],
        retry_count: 1,
        max_retries: 1,
        mode: "mock",
        provenance: [
          {
            attempt: 1,
            source_revision_id: "11111111-2222-3333-4444-555555555555",
            retried_revision_id: retriedRevId,
            tool_run_id: "99999999-8888-7777-6666-555555555555",
            trigger_defects: ["cutout_halo"],
            adjusted_params: { feather_px: 1 },
            outcome: "retried_passed",
          },
        ],
      },
    };

    render(<PlanReviewCard plan={plan} onConfirm={() => {}} onCancel={() => {}} />);

    fireEvent.click(screen.getByTestId("plan-qa-provenance-toggle"));
    const label = i18n.t("planReview.qa.revisionLink", { id: retriedRevId.slice(0, 8) });
    expect(screen.queryByRole("button", { name: label })).toBeNull();
    const span = screen.getByText(label);
    expect(span.tagName).toBe("SPAN");
  });
});
