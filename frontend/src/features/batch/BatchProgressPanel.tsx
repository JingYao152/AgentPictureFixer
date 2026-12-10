import { Download, Loader2, XCircle } from "lucide-react";
import type { ReactNode } from "react";
import { useTranslation } from "react-i18next";
import type {
  BatchJobDetailResponse,
  BatchJobItemResponse,
  BatchJobResponse,
} from "../../api/generated/types.gen";

export interface BatchProgressPanelProps {
  activeBatch: BatchJobDetailResponse | null;
  activeBatchId: string | null;
  recentBatches: readonly BatchJobResponse[];
  isCancelling: boolean;
  isExporting: boolean;
  className?: string;
  isTerminal: (status: string) => boolean;
  renderStatusBadge: (status: string) => ReactNode;
  onCancelBatch: () => void;
  onExportZip: (batchId: string) => void;
  onSelectBatch: (batchId: string) => void;
}

/** Live SSE progress monitor and recent batch history panel for Batch Studio. */
export function BatchProgressPanel({
  activeBatch,
  activeBatchId,
  recentBatches,
  isCancelling,
  isExporting,
  className,
  isTerminal,
  renderStatusBadge,
  onCancelBatch,
  onExportZip,
  onSelectBatch,
}: Readonly<BatchProgressPanelProps>) {
  const { t } = useTranslation();

  return (
    <div className={className ? `space-y-6 ${className}` : "space-y-6"}>
      {activeBatch && (
        <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl">
          <div className="mb-3 flex items-center justify-between gap-2">
            <h2 className="truncate text-sm font-semibold">{activeBatch.title}</h2>
            {renderStatusBadge(activeBatch.status)}
          </div>

          <p className="mb-4 text-xs text-[var(--color-text-secondary)]">
            {t("batch.summaryStats", {
              completed: activeBatch.completed_items,
              failed: activeBatch.failed_items,
              total: activeBatch.total_items,
            })}
          </p>

          <div className="mb-4 flex flex-wrap gap-2">
            {!isTerminal(activeBatch.status) && (
              <button
                type="button"
                disabled={isCancelling}
                onClick={onCancelBatch}
                className="inline-flex items-center gap-1.5 rounded-xl border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] px-3 py-1.5 text-xs font-medium text-[var(--color-danger-text)] disabled:opacity-50"
              >
                {isCancelling ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <XCircle className="h-3.5 w-3.5" />
                )}
                {t("batch.cancelBatch")}
              </button>
            )}

            {activeBatch.completed_items > 0 && (
              <button
                type="button"
                disabled={isExporting}
                onClick={() => onExportZip(activeBatch.id)}
                className="inline-flex items-center gap-1.5 rounded-xl bg-[var(--color-accent-blue)] px-3.5 py-1.5 text-xs font-semibold text-[var(--color-text-on-accent)] shadow-md hover:brightness-110 disabled:opacity-50"
              >
                {isExporting ? (
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                ) : (
                  <Download className="h-3.5 w-3.5" />
                )}
                {isExporting ? t("batch.exporting") : t("batch.exportZip")}
              </button>
            )}
          </div>

          <div className="max-h-96 space-y-2.5 overflow-y-auto pr-1">
            {(activeBatch.items ?? []).map((item: BatchJobItemResponse) => (
              <div
                key={item.id}
                className="rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-3"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="truncate text-xs font-medium text-[var(--color-text-primary)]">
                    {item.item_index + 1}. {item.source_filename}
                  </span>
                  {renderStatusBadge(item.status)}
                </div>
                <div className="mt-2 h-1.5 w-full overflow-hidden rounded-full bg-[var(--color-canvas-bg)]">
                  <div
                    className={`h-full transition-all ${
                      item.status === "failed"
                        ? "bg-[var(--color-accent-red)]"
                        : item.status === "succeeded"
                          ? "bg-[var(--color-accent-green)]"
                          : "bg-[var(--color-accent-blue)]"
                    }`}
                    style={{ width: `${item.progress}%` }}
                  />
                </div>
                {item.error_message && (
                  <p className="mt-1.5 text-[11px] text-[var(--color-danger-text)]">
                    {item.error_message}
                  </p>
                )}
              </div>
            ))}
          </div>
        </section>
      )}

      <section className="rounded-3xl border border-[var(--color-border)] bg-[var(--color-glass-surface)] p-6 backdrop-blur-2xl">
        <h2 className="mb-4 text-sm font-semibold">{t("batch.recentBatches")}</h2>
        {recentBatches.length === 0 ? (
          <p className="text-xs text-[var(--color-text-secondary)]">{t("batch.noRecentBatches")}</p>
        ) : (
          <div className="space-y-2.5">
            {recentBatches.map((job) => (
              <button
                key={job.id}
                type="button"
                onClick={() => onSelectBatch(job.id)}
                className={`flex w-full items-center justify-between rounded-2xl border p-3 text-left transition-colors ${
                  activeBatchId === job.id
                    ? "border-[var(--color-accent-blue)] bg-[var(--color-surface-hover)]"
                    : "border-[var(--color-border)] bg-[var(--color-surface-muted)] hover:bg-[var(--color-surface-hover)]"
                }`}
              >
                <div className="min-w-0 pr-2">
                  <div className="truncate text-xs font-semibold text-[var(--color-text-primary)]">
                    {job.title}
                  </div>
                  <div className="mt-0.5 text-[11px] text-[var(--color-text-secondary)]">
                    {t("batch.summaryStats", {
                      completed: job.completed_items,
                      failed: job.failed_items,
                      total: job.total_items,
                    })}
                  </div>
                </div>
                {renderStatusBadge(job.status)}
              </button>
            ))}
          </div>
        )}
      </section>
    </div>
  );
}
