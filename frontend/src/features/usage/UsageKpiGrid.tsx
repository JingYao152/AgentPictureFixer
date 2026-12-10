import { Activity, Cpu, DollarSign, HardDrive } from "lucide-react";
import { useTranslation } from "react-i18next";
import type { UsageSummaryResponse } from "../../api/generated/types.gen";

export interface UsageKpiGridProps {
  data?: UsageSummaryResponse;
  isLoading: boolean;
  days: 7 | 30 | 90;
  formatCost: (usd: number) => string;
  formatBytes: (bytes: number) => string;
}

/** 4-column KPI summary row for the Usage & Cost Dashboard. */
export function UsageKpiGrid({
  data,
  isLoading,
  days,
  formatCost,
  formatBytes,
}: Readonly<UsageKpiGridProps>) {
  const { t } = useTranslation();

  const windowLabel =
    days === 7 ? t("usage.window7") : days === 30 ? t("usage.window30") : t("usage.window90");

  return (
    <div className="grid grid-cols-1 gap-4 sm:grid-cols-2 lg:grid-cols-4">
      <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-5 backdrop-blur-2xl">
        <div className="flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
          <span>{t("usage.kpiCost")}</span>
          <DollarSign className="h-4 w-4 text-[var(--color-accent-blue)]" />
        </div>
        <div className="mt-2 text-2xl font-semibold tracking-tight">
          {isLoading ? "…" : formatCost(data?.totals.total_estimated_cost ?? 0)}
        </div>
        <div className="mt-1 text-[11px] text-[var(--color-text-tertiary)]">
          {data?.currency ?? "USD"} · {windowLabel}
        </div>
      </div>

      <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-5 backdrop-blur-2xl">
        <div className="flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
          <span>{t("usage.kpiRuns")}</span>
          <Activity className="h-4 w-4 text-[var(--color-accent-green)]" />
        </div>
        <div className="mt-2 text-2xl font-semibold tracking-tight">
          {isLoading ? "…" : (data?.totals.total_runs ?? 0)}
        </div>
        <div className="mt-1 text-[11px] text-[var(--color-text-tertiary)]">
          {t("usage.kpiSuccessRate", {
            rate: Math.round((data?.totals.success_rate ?? 0) * 100),
          })}
        </div>
      </div>

      <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-5 backdrop-blur-2xl">
        <div className="flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
          <span>{t("usage.kpiQuota")}</span>
          <Cpu className="h-4 w-4 text-[var(--color-accent-amber)]" />
        </div>
        <div className="mt-2 text-2xl font-semibold tracking-tight">
          {isLoading ? "…" : `${Math.round((data?.quota.utilization_ratio ?? 0) * 100)}%`}
        </div>
        <div className="mt-1 text-[11px] text-[var(--color-text-tertiary)]">
          {t("usage.kpiQuotaSub", {
            running: data?.quota.active_running_runs ?? 0,
            queued: data?.quota.active_queued_runs ?? 0,
            max: data?.quota.max_queued_runs ?? 1,
          })}
        </div>
      </div>

      <div className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-5 backdrop-blur-2xl">
        <div className="flex items-center justify-between text-xs text-[var(--color-text-secondary)]">
          <span>{t("usage.kpiFootprint")}</span>
          <HardDrive className="h-4 w-4 text-[var(--color-accent-indigo)]" />
        </div>
        <div className="mt-2 text-2xl font-semibold tracking-tight">
          {isLoading ? "…" : formatBytes(data?.totals.storage_bytes ?? 0)}
        </div>
        <div className="mt-1 text-[11px] text-[var(--color-text-tertiary)]">
          {t("usage.kpiFootprintSub", {
            assets: data?.totals.asset_count ?? 0,
            batches: data?.totals.total_batch_jobs ?? 0,
          })}
        </div>
      </div>
    </div>
  );
}
