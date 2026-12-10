import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { UsageDashboardPage } from "../UsageDashboardPage";

const mocks = vi.hoisted(() => ({
  readUsageSummary: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  readUsageSummaryApiUsageSummaryGet: mocks.readUsageSummary,
}));

function makeSummary(days: number) {
  return {
    window_days: days,
    currency: "USD",
    pricing_disclaimer: "Estimated from configured provider unit rates.",
    totals: {
      total_runs: 4,
      succeeded_runs: 3,
      failed_runs: 1,
      success_rate: 0.75,
      total_estimated_cost: 0.065,
      avg_duration_ms: 750,
      total_sessions: 5,
      total_batch_jobs: 2,
      total_batch_items_processed: 9,
      asset_count: 12,
      storage_bytes: 4194304,
    },
    quota: {
      active_queued_runs: 1,
      active_running_runs: 1,
      max_queued_runs: 5,
      utilization_ratio: 0.2,
    },
    daily_series: [
      {
        date: "2026-11-26",
        run_count: 2,
        succeeded_count: 2,
        failed_count: 0,
        estimated_cost: 0.025,
      },
      {
        date: "2026-11-27",
        run_count: 2,
        succeeded_count: 1,
        failed_count: 1,
        estimated_cost: 0.04,
      },
    ],
    by_tool: [
      {
        tool_name: "generate_image",
        run_count: 2,
        succeeded_count: 1,
        failed_count: 1,
        estimated_cost: 0.05,
        avg_duration_ms: 1050,
      },
    ],
    by_source: [
      {
        source: "cloud",
        run_count: 3,
        estimated_cost: 0.065,
      },
    ],
    recent_runs: [
      {
        tool_run_id: "run-1",
        session_id: "sess-1",
        tool_name: "generate_image",
        status: "succeeded",
        source: "cloud",
        estimated_cost: 0.04,
        duration_ms: 1200,
        created_at: "2026-11-27T12:00:00Z",
      },
    ],
  };
}

function renderDashboard() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <UsageDashboardPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("UsageDashboardPage", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
    mocks.readUsageSummary.mockReset();
    mocks.readUsageSummary.mockImplementation(async ({ query }: { query?: { days?: number } }) => ({
      data: makeSummary(query?.days ?? 30),
    }));
  });

  afterEach(() => {
    cleanup();
  });

  it("renders KPIs, breakdowns, and switches time window to 7 days", async () => {
    renderDashboard();

    await screen.findByText("$0.065");
    expect(screen.getAllByText("generate_image").length).toBeGreaterThan(0);
    expect(screen.getByText("Estimated from configured provider unit rates.")).toBeTruthy();

    fireEvent.click(screen.getByRole("button", { name: "7 days" }));

    await waitFor(() => {
      expect(mocks.readUsageSummary).toHaveBeenCalledWith({
        query: { days: 7 },
      });
    });
  });
});
