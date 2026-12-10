import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { DailyUsagePoint } from "../../../api/generated/types.gen";
import i18n from "../../../i18n";
import { UsageDailyChart } from "../UsageDailyChart";

const formatCost = (usd: number) => `$${usd.toFixed(4)}`;

function makePoint(date: string, runCount: number, estimatedCost: number): DailyUsagePoint {
  return {
    date,
    run_count: runCount,
    succeeded_count: runCount,
    failed_count: 0,
    estimated_cost: estimatedCost,
  };
}

describe("UsageDailyChart", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
  });

  afterEach(() => {
    cleanup();
  });

  it("renders a single date label without duplicates when series has 1 day", () => {
    const series = [makePoint("2026-11-30", 3, 0.045)];
    const { container } = render(
      <UsageDailyChart
        series={series}
        chartMetric="cost"
        onChartMetricChange={vi.fn()}
        formatCost={formatCost}
      />,
    );

    const dateSpans = container.querySelectorAll("div.justify-between > span");
    expect(Array.from(dateSpans).map((el) => el.textContent)).toEqual(["2026-11-30"]);
  });

  it("renders exactly 2 date labels (start and end) when series has 2 days", () => {
    const series = [makePoint("2026-11-29", 1, 0.01), makePoint("2026-11-30", 2, 0.02)];
    const { container } = render(
      <UsageDailyChart
        series={series}
        chartMetric="cost"
        onChartMetricChange={vi.fn()}
        formatCost={formatCost}
      />,
    );

    const dateSpans = container.querySelectorAll("div.justify-between > span");
    expect(Array.from(dateSpans).map((el) => el.textContent)).toEqual(["2026-11-29", "2026-11-30"]);
  });

  it("renders start, middle, and end date labels when series has 3 or more days", () => {
    const series = [
      makePoint("2026-11-26", 1, 0.01),
      makePoint("2026-11-27", 0, 0),
      makePoint("2026-11-28", 4, 0.05),
      makePoint("2026-11-29", 2, 0.02),
      makePoint("2026-11-30", 3, 0.03),
    ];
    const { container } = render(
      <UsageDailyChart
        series={series}
        chartMetric="cost"
        onChartMetricChange={vi.fn()}
        formatCost={formatCost}
      />,
    );

    const dateSpans = container.querySelectorAll("div.justify-between > span");
    expect(Array.from(dateSpans).map((el) => el.textContent)).toEqual([
      "2026-11-26",
      "2026-11-28",
      "2026-11-30",
    ]);
  });

  it("uses var(--color-accent-blue) for non-zero bars and var(--color-surface-hover) for zero bars across cost and runs without redundant <g> wrappers", () => {
    const series = [makePoint("2026-11-29", 0, 0), makePoint("2026-11-30", 5, 0.12)];
    const onMetricChange = vi.fn();

    const { container, rerender } = render(
      <UsageDailyChart
        series={series}
        chartMetric="cost"
        onChartMetricChange={onMetricChange}
        formatCost={formatCost}
      />,
    );

    expect(container.querySelectorAll("svg g").length).toBe(0);
    const costRects = container.querySelectorAll("svg > rect");
    expect(costRects.length).toBe(2);
    expect(costRects[0]?.getAttribute("fill")).toBe("var(--color-surface-hover)");
    expect(costRects[1]?.getAttribute("fill")).toBe("var(--color-accent-blue)");

    fireEvent.click(screen.getByRole("button", { name: /runs/i }));
    expect(onMetricChange).toHaveBeenCalledWith("runs");

    rerender(
      <UsageDailyChart
        series={series}
        chartMetric="runs"
        onChartMetricChange={onMetricChange}
        formatCost={formatCost}
      />,
    );

    const runRects = container.querySelectorAll("svg > rect");
    expect(runRects[0]?.getAttribute("fill")).toBe("var(--color-surface-hover)");
    expect(runRects[1]?.getAttribute("fill")).toBe("var(--color-accent-blue)");
  });
});
