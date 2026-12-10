import { useTranslation } from "react-i18next";
import type { DailyUsagePoint } from "../../api/generated/types.gen";

export interface UsageDailyChartProps {
  series: readonly DailyUsagePoint[];
  chartMetric: "cost" | "runs";
  onChartMetricChange: (metric: "cost" | "runs") => void;
  formatCost: (usd: number) => string;
}

/** Interactive SVG daily spend / run-volume bar chart for Usage Dashboard. */
export function UsageDailyChart({
  series,
  chartMetric,
  onChartMetricChange,
  formatCost,
}: Readonly<UsageDailyChartProps>) {
  const { t } = useTranslation();

  const maxChartValue = Math.max(
    0.0001,
    ...series.map((pt) => (chartMetric === "cost" ? pt.estimated_cost : pt.run_count)),
  );

  return (
    <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl">
      <div className="mb-4 flex flex-wrap items-center justify-between gap-3">
        <h2 className="text-sm font-semibold">{t("usage.dailyChartTitle")}</h2>
        <div className="flex rounded-lg border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-0.5 text-xs">
          <button
            type="button"
            onClick={() => onChartMetricChange("cost")}
            className={`rounded-md px-2.5 py-1 font-medium ${
              chartMetric === "cost"
                ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)]"
                : "text-[var(--color-text-secondary)]"
            }`}
          >
            {t("usage.metricCost")}
          </button>
          <button
            type="button"
            onClick={() => onChartMetricChange("runs")}
            className={`rounded-md px-2.5 py-1 font-medium ${
              chartMetric === "runs"
                ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)]"
                : "text-[var(--color-text-secondary)]"
            }`}
          >
            {t("usage.metricRuns")}
          </button>
        </div>
      </div>

      <div className="w-full overflow-x-auto">
        <svg
          role="img"
          aria-label={t("usage.dailyChartTitle")}
          viewBox={`0 0 ${Math.max(series.length * 18, 280)} 120`}
          className="h-36 w-full"
          preserveAspectRatio="none"
        >
          {series.map((point, index) => {
            const value = chartMetric === "cost" ? point.estimated_cost : point.run_count;
            const barHeight = value > 0 ? Math.max(4, (value / maxChartValue) * 96) : 2;
            const x = index * 18 + 3;
            const y = 108 - barHeight;
            return (
              <rect
                key={point.date}
                x={x}
                y={y}
                width={12}
                height={barHeight}
                rx={3}
                fill={value > 0 ? "var(--color-accent-blue)" : "var(--color-surface-hover)"}
                opacity={value > 0 ? 0.9 : 0.45}
              >
                <title>
                  {point.date}: {t("usage.runsCount", { count: point.run_count })} ·{" "}
                  {formatCost(point.estimated_cost)}
                </title>
              </rect>
            );
          })}
        </svg>
      </div>
      {series.length > 0 && (
        <div className="mt-2 flex justify-between text-[11px] text-[var(--color-text-tertiary)]">
          <span>{series[0]?.date}</span>
          {series.length >= 3 && <span>{series[Math.floor(series.length / 2)]?.date}</span>}
          {series.length >= 2 && <span>{series[series.length - 1]?.date}</span>}
        </div>
      )}
    </section>
  );
}
