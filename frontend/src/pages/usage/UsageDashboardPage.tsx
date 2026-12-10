import { useQuery } from "@tanstack/react-query";
import { BarChart3, Clock, ExternalLink, Info } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import { Link } from "react-router";
import { readUsageSummaryApiUsageSummaryGet } from "../../api/generated/sdk.gen";
import type {
  DailyUsagePoint,
  RecentRunItem,
  UsageSummaryResponse,
} from "../../api/generated/types.gen";
import { StudioPageHeader } from "../../components/ui/StudioPageHeader";
import { UsageDailyChart } from "../../features/usage/UsageDailyChart";
import { UsageKpiGrid } from "../../features/usage/UsageKpiGrid";

const WINDOWS = [7, 30, 90] as const;
type WindowDays = (typeof WINDOWS)[number];

function formatBytes(bytes: number): string {
  if (bytes < 1024) return `${bytes} B`;
  if (bytes < 1024 * 1024) return `${(bytes / 1024).toFixed(1)} KB`;
  if (bytes < 1024 * 1024 * 1024) return `${(bytes / (1024 * 1024)).toFixed(1)} MB`;
  return `${(bytes / (1024 * 1024 * 1024)).toFixed(2)} GB`;
}

function formatCost(usd: number): string {
  if (usd === 0) return "$0.00";
  if (usd < 0.01) return `$${usd.toFixed(4)}`;
  return `$${usd.toFixed(3)}`;
}

function formatDuration(ms: number | null | undefined): string {
  if (ms == null) return "—";
  if (ms < 1000) return `${ms}ms`;
  return `${(ms / 1000).toFixed(1)}s`;
}

export function UsageDashboardPage() {
  const { t } = useTranslation();
  const [days, setDays] = useState<WindowDays>(30);
  const [chartMetric, setChartMetric] = useState<"cost" | "runs">("cost");

  const { data, isLoading } = useQuery({
    queryKey: ["usage", "summary", days],
    queryFn: async () => {
      const res = await readUsageSummaryApiUsageSummaryGet({
        query: { days },
      });
      if (res.error) throw res.error;
      return res.data as unknown as UsageSummaryResponse;
    },
  });

  const series: DailyUsagePoint[] = data?.daily_series ?? [];
  const maxToolRuns = Math.max(1, ...(data?.by_tool ?? []).map((row) => row.run_count));

  return (
    <div className="min-h-screen w-screen bg-[var(--color-canvas-bg)] text-[var(--color-text-primary)]">
      <StudioPageHeader
        backLabel={t("usage.backToWorkspace")}
        icon={<BarChart3 className="h-4 w-4 text-[var(--color-accent-blue)]" />}
        title={t("usage.title")}
        rightSlot={
          <div className="flex rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-1 text-xs">
            {WINDOWS.map((w) => (
              <button
                key={w}
                type="button"
                onClick={() => setDays(w)}
                className={`rounded-lg px-3 py-1 font-medium transition-all ${
                  days === w
                    ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
                    : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
                }`}
              >
                {w === 7
                  ? t("usage.window7")
                  : w === 30
                    ? t("usage.window30")
                    : t("usage.window90")}
              </button>
            ))}
          </div>
        }
      />

      <main className="mx-auto max-w-7xl space-y-6 px-8 py-8">
        <p className="text-sm text-[var(--color-text-secondary)]">{t("usage.subtitle")}</p>

        <UsageKpiGrid
          data={data}
          isLoading={isLoading}
          days={days}
          formatCost={formatCost}
          formatBytes={formatBytes}
        />

        <UsageDailyChart
          series={series}
          chartMetric={chartMetric}
          onChartMetricChange={setChartMetric}
          formatCost={formatCost}
        />

        {/* Breakdown Grid: By Tool & By Source */}
        <div className="grid grid-cols-1 gap-6 lg:grid-cols-12">
          <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl lg:col-span-7">
            <h2 className="mb-4 text-sm font-semibold">{t("usage.byToolTitle")}</h2>
            {(data?.by_tool ?? []).length === 0 ? (
              <p className="text-xs text-[var(--color-text-secondary)]">{t("usage.emptyRuns")}</p>
            ) : (
              <div className="space-y-3">
                {(data?.by_tool ?? []).map((row) => {
                  const pct = Math.max(4, Math.round((row.run_count / maxToolRuns) * 100));
                  return (
                    <div key={row.tool_name} className="space-y-1">
                      <div className="flex items-center justify-between text-xs">
                        <span className="font-mono font-medium text-[var(--color-text-primary)]">
                          {row.tool_name}
                        </span>
                        <span className="text-[var(--color-text-secondary)]">
                          {t("usage.runsCount", { count: row.run_count })} ·{" "}
                          {formatCost(row.estimated_cost)}
                        </span>
                      </div>
                      <div className="h-2 w-full overflow-hidden rounded-full bg-[var(--color-surface-muted)]">
                        <div
                          className="h-full rounded-full bg-[var(--color-accent-blue)]"
                          style={{ width: `${pct}%` }}
                        />
                      </div>
                    </div>
                  );
                })}
              </div>
            )}
          </section>

          <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl lg:col-span-5">
            <h2 className="mb-4 text-sm font-semibold">{t("usage.bySourceTitle")}</h2>
            {(data?.by_source ?? []).length === 0 ? (
              <p className="text-xs text-[var(--color-text-secondary)]">{t("usage.emptyRuns")}</p>
            ) : (
              <div className="space-y-2.5">
                {(data?.by_source ?? []).map((row) => (
                  <div
                    key={row.source}
                    className="flex items-center justify-between rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-4 py-3 text-xs"
                  >
                    <span className="font-medium capitalize text-[var(--color-text-primary)]">
                      {row.source}
                    </span>
                    <span className="text-[var(--color-text-secondary)]">
                      {t("usage.runsCount", { count: row.run_count })} ·{" "}
                      {formatCost(row.estimated_cost)}
                    </span>
                  </div>
                ))}
              </div>
            )}
          </section>
        </div>

        {/* Recent Runs Table */}
        <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl">
          <div className="mb-4 flex items-center gap-2">
            <Clock className="h-4 w-4 text-[var(--color-text-secondary)]" />
            <h2 className="text-sm font-semibold">{t("usage.recentRunsTitle")}</h2>
          </div>

          {(data?.recent_runs ?? []).length === 0 ? (
            <p className="text-xs text-[var(--color-text-secondary)]">{t("usage.emptyRuns")}</p>
          ) : (
            <div className="overflow-x-auto">
              <table className="w-full text-left text-xs">
                <thead className="border-b border-[var(--color-border)] text-[var(--color-text-tertiary)]">
                  <tr>
                    <th className="pb-2 font-medium">{t("usage.colTool")}</th>
                    <th className="pb-2 font-medium">{t("usage.colStatus")}</th>
                    <th className="pb-2 font-medium">{t("usage.colSource")}</th>
                    <th className="pb-2 font-medium">{t("usage.colDuration")}</th>
                    <th className="pb-2 font-medium">{t("usage.colCost")}</th>
                    <th className="pb-2 text-right font-medium">{t("usage.colAction")}</th>
                  </tr>
                </thead>
                <tbody className="divide-y divide-[var(--color-border)]/60">
                  {(data?.recent_runs ?? []).map((run: RecentRunItem) => (
                    <tr key={run.tool_run_id} className="hover:bg-[var(--color-surface-muted)]/60">
                      <td className="py-2.5 font-mono text-[var(--color-text-primary)]">
                        {run.tool_name}
                      </td>
                      <td className="py-2.5 capitalize text-[var(--color-text-secondary)]">
                        {run.status}
                      </td>
                      <td className="py-2.5 text-[var(--color-text-secondary)]">
                        {run.source ?? "—"}
                      </td>
                      <td className="py-2.5 text-[var(--color-text-secondary)]">
                        {formatDuration(run.duration_ms)}
                      </td>
                      <td className="py-2.5 font-mono text-[var(--color-text-primary)]">
                        {formatCost(run.estimated_cost)}
                      </td>
                      <td className="py-2.5 text-right">
                        <Link
                          to={`/editor/${run.session_id}`}
                          className="inline-flex items-center gap-1 text-[var(--color-accent-blue)] hover:underline"
                        >
                          <span>{t("usage.openSession")}</span>
                          <ExternalLink className="h-3 w-3" />
                        </Link>
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          )}
        </section>

        {/* Transparent Estimated-Pricing Disclaimer */}
        {data?.pricing_disclaimer && (
          <div className="flex items-center gap-2 rounded-2xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-4 py-3 text-xs text-[var(--color-text-secondary)]">
            <Info className="h-4 w-4 shrink-0 text-[var(--color-accent-blue)]" />
            <span>{data.pricing_disclaimer}</span>
          </div>
        )}
      </main>
    </div>
  );
}
