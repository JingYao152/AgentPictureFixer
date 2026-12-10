import { useQuery } from "@tanstack/react-query";
import { Check, ChevronDown, Loader2, RotateCcw, ShieldCheck, Sparkles, X } from "lucide-react";
import { motion } from "motion/react";
import { useEffect, useId, useState } from "react";
import { useTranslation } from "react-i18next";
import { readPlanTraceApiSessionsSessionIdPlansPlanIdTraceGet } from "../../api/generated/sdk.gen";
import type {
  DagStep,
  ExecutionTraceResponse,
  PlanResponse,
  QaDefect,
  QaReport,
  StepTraceView,
} from "../../api/generated/types.gen";
import { GlassIsland } from "../../components/ui/GlassIsland";
import { resolveErrorMessage } from "../../i18n/errorMessage";
import { formatPlanStepParams, formatPlanStepTitle } from "./formatPlanStep";

export interface PlanReviewCardProps {
  plan: PlanResponse;
  sessionId?: string;
  onConfirm: () => void;
  onCancel: () => void;
  onDismiss?: () => void;
  onRetry?: () => void;
  onSelectRevision?: (revisionId: string) => void;
  inline?: boolean;
  docked?: boolean;
  className?: string;
}

type DisplayQaStatus = "passed" | "retried_passed" | "refined" | "needs_user_action" | "skipped";

const QA_STATUS_BADGE: Record<
  DisplayQaStatus,
  {
    labelKey:
      | "planReview.qa.status.passed"
      | "planReview.qa.status.retried_passed"
      | "planReview.qa.status.refined"
      | "planReview.qa.status.needs_user_action"
      | "planReview.qa.status.skipped";
    className: string;
  }
> = {
  passed: {
    labelKey: "planReview.qa.status.passed",
    className: "bg-[var(--color-success-surface)] text-[var(--color-success-text)]",
  },
  retried_passed: {
    labelKey: "planReview.qa.status.retried_passed",
    className: "bg-[var(--color-success-surface)] text-[var(--color-success-text)]",
  },
  refined: {
    labelKey: "planReview.qa.status.refined",
    className: "bg-[var(--color-accent-indigo)]/15 text-[var(--color-accent-indigo)]",
  },
  needs_user_action: {
    labelKey: "planReview.qa.status.needs_user_action",
    className: "bg-[var(--color-accent-amber)]/15 text-[var(--color-accent-amber)]",
  },
  skipped: {
    labelKey: "planReview.qa.status.skipped",
    className: "bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)]",
  },
};

function resolveQaStatus(status?: PlanResponse["verify_status"]): DisplayQaStatus | null {
  if (
    status === "passed" ||
    status === "retried_passed" ||
    status === "refined" ||
    status === "needs_user_action" ||
    status === "skipped"
  ) {
    return status;
  }
  return null;
}

function QaStatusBadge({ status }: { status?: PlanResponse["verify_status"] }) {
  const { t } = useTranslation();
  const key = resolveQaStatus(status);
  if (!key) return null;
  const badge = QA_STATUS_BADGE[key];
  return (
    <output
      data-testid="plan-qa-badge"
      className={`inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium shrink-0 ${badge.className}`}
    >
      <ShieldCheck className="h-2.5 w-2.5 shrink-0" />
      <span>{t(badge.labelKey)}</span>
    </output>
  );
}

function formatAdjustedParams(params?: Record<string, unknown>): string {
  if (!params) return "";
  const entries = Object.entries(params);
  if (entries.length === 0) return "";
  return entries
    .map(([key, value]) => `${key}=${typeof value === "string" ? value : JSON.stringify(value)}`)
    .join(", ");
}

function QaProvenancePanel({
  panelId,
  report,
  retryCount,
  onSelectRevision,
}: {
  panelId: string;
  report: QaReport;
  retryCount: number;
  onSelectRevision?: (revisionId: string) => void;
}) {
  const { t } = useTranslation();
  const defects = report.defects ?? [];
  const provenance = report.provenance ?? [];
  const maxRetries = report.max_retries ?? 1;
  const effectiveRetries = report.retry_count ?? retryCount;

  const defectCategories = Array.from(
    new Set<QaDefect["category"]>([
      ...defects.map((defect) => defect.category),
      ...provenance.flatMap((entry) => entry.trigger_defects ?? []),
    ]),
  );

  return (
    <div
      id={panelId}
      data-testid="plan-qa-provenance-panel"
      className="flex flex-col gap-2 rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-subtle)] p-2 text-[10px]"
    >
      <div className="flex flex-wrap items-center justify-between gap-2 text-[var(--color-text-secondary)]">
        <span className="font-medium">
          {t("planReview.qa.retryCounter", { count: effectiveRetries, max: maxRetries })}
        </span>
        {report.mode && (
          <span className="rounded-full bg-[var(--color-surface-hover)] px-1.5 py-0.5 text-[9px] text-[var(--color-text-tertiary)]">
            {t("planReview.qa.modeLabel", { mode: report.mode })}
          </span>
        )}
      </div>

      {defectCategories.length > 0 && (
        <div className="flex flex-col gap-1">
          <span className="text-[var(--color-text-tertiary)]">
            {t("planReview.qa.defectsLabel")}
          </span>
          <div className="flex flex-wrap gap-1">
            {defectCategories.map((category) => (
              <span
                key={category}
                className="rounded-full border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-warning-text)]"
              >
                {t(`planReview.qa.defects.${category}`)}
              </span>
            ))}
          </div>
        </div>
      )}

      {provenance.length > 0 && (
        <div className="flex flex-col gap-1.5">
          {provenance.map((entry) => {
            const paramSummary = formatAdjustedParams(entry.adjusted_params);
            return (
              <div
                key={`${entry.attempt}-${entry.source_revision_id}`}
                className="flex flex-col gap-1 rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] bg-[var(--color-glass-popover)] px-2 py-1.5"
              >
                <div className="flex items-center justify-between gap-2">
                  <span className="font-medium text-[var(--color-text-primary)]">
                    #{entry.attempt} · {t(`planReview.qa.outcomes.${entry.outcome}`)}
                  </span>
                  {entry.retried_revision_id &&
                    (onSelectRevision ? (
                      <button
                        type="button"
                        onClick={() => onSelectRevision(entry.retried_revision_id as string)}
                        className="text-[10px] font-medium text-[var(--color-accent-blue)] hover:underline"
                      >
                        {t("planReview.qa.revisionLink", {
                          id: entry.retried_revision_id.slice(0, 8),
                        })}
                      </button>
                    ) : (
                      <span className="text-[10px] font-medium text-[var(--color-text-tertiary)]">
                        {t("planReview.qa.revisionLink", {
                          id: entry.retried_revision_id.slice(0, 8),
                        })}
                      </span>
                    ))}
                </div>
                {paramSummary && (
                  <p className="break-all text-[var(--color-text-secondary)]">
                    <span className="text-[var(--color-text-tertiary)]">
                      {t("planReview.qa.adjustedParamsLabel")}:{" "}
                    </span>
                    {paramSummary}
                  </p>
                )}
              </div>
            );
          })}
        </div>
      )}
    </div>
  );
}

const STEP_BADGE_CLASS: Record<string, string> = {
  pending: "bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)]",
  waiting: "bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)]",
  queued: "bg-[var(--color-accent-blue)]/20 text-[var(--color-accent-blue)]",
  running: "bg-[var(--color-accent-blue)]/20 text-[var(--color-accent-blue)]",
  succeeded: "bg-[var(--color-success-surface)] text-[var(--color-success-text)]",
  failed: "bg-[var(--color-danger-surface)] text-[var(--color-danger-text)]",
  cancelled: "bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] line-through",
  skipped: "bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)]",
};

const STEP_STATUS_KEYS = [
  "pending",
  "waiting",
  "queued",
  "running",
  "succeeded",
  "failed",
  "cancelled",
  "skipped",
] as const;

type StepStatusKey = (typeof STEP_STATUS_KEYS)[number];

function StepBadge({ status }: { status?: string }) {
  const { t } = useTranslation();
  const key: StepStatusKey = (STEP_STATUS_KEYS as readonly string[]).includes(status ?? "")
    ? (status as StepStatusKey)
    : "pending";
  const label: Record<StepStatusKey, string> = {
    pending: t("planReview.stepStatus.pending"),
    waiting: t("planReview.stepStatus.waiting"),
    queued: t("planReview.stepStatus.queued"),
    running: t("planReview.stepStatus.running"),
    succeeded: t("planReview.stepStatus.succeeded"),
    failed: t("planReview.stepStatus.failed"),
    cancelled: t("planReview.stepStatus.cancelled"),
    skipped: t("planReview.stepStatus.skipped"),
  };
  return (
    <span
      className={`flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium shrink-0 ${STEP_BADGE_CLASS[key]}`}
    >
      {key === "running" && <Loader2 className="w-2.5 h-2.5 animate-spin" />}
      {label[key]}
    </span>
  );
}

function formatDuration(ms?: number | null): string {
  if (ms == null) return "—";
  return ms >= 1000 ? `${(ms / 1000).toFixed(1)}s` : `${ms}ms`;
}

function StepTraceRow({ step }: { step: StepTraceView }) {
  const { t } = useTranslation();
  const attempts = step.attempts ?? [];
  if (attempts.length === 0 && step.duration_ms == null && !step.source) return null;

  return (
    <div className="rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] px-2 py-1.5 text-[10px]">
      <div className="flex items-center justify-between gap-2">
        <span className="truncate font-medium text-[var(--color-text-secondary)]">
          {step.tool_name}
        </span>
        <span className="shrink-0 text-[var(--color-text-tertiary)]">
          {formatDuration(step.duration_ms)}
          {step.cost ? ` · ${t("planReview.traceCost")} ${step.cost.toFixed(4)}` : ""}
        </span>
      </div>
      {step.source && (
        <p className="mt-0.5 truncate text-[var(--color-text-tertiary)]">
          {t("planReview.traceSource")}: {step.source}
          {step.fallback_reason ? ` · ${t("planReview.traceMock")}: ${step.fallback_reason}` : ""}
        </p>
      )}
      {attempts.length > 0 && (
        <ul className="mt-1 flex flex-col gap-0.5">
          {attempts.map((attempt) => (
            <li
              key={`${attempt.provider}-${attempt.ordinal}-${attempt.task}`}
              className="flex items-center justify-between gap-2 text-[var(--color-text-tertiary)]"
            >
              <span className="truncate">
                {t("planReview.traceAttempt", { ordinal: attempt.ordinal })} · {attempt.provider}/
                {attempt.model}
              </span>
              <span className="shrink-0">
                {attempt.outcome} · {formatDuration(attempt.duration_ms)}
              </span>
            </li>
          ))}
        </ul>
      )}
      {step.error_message && (
        <p className="mt-0.5 text-[var(--color-danger-text)]">{step.error_message}</p>
      )}
    </div>
  );
}

function PlanTraceDetails({ sessionId, planId }: { sessionId: string; planId: string }) {
  const { t } = useTranslation();
  const query = useQuery<ExecutionTraceResponse>({
    queryKey: ["plan-trace", planId],
    queryFn: async () => {
      const res = await readPlanTraceApiSessionsSessionIdPlansPlanIdTraceGet({
        path: { session_id: sessionId, plan_id: planId },
        throwOnError: true as const,
      });
      return res.data as unknown as ExecutionTraceResponse;
    },
    staleTime: 5_000,
  });

  if (query.isLoading) {
    return (
      <div className="flex items-center gap-1.5 text-[10px] text-[var(--color-text-tertiary)]">
        <Loader2 className="h-3 w-3 animate-spin" />
        <span>{t("planReview.traceToggle")}</span>
      </div>
    );
  }

  if (query.isError || !query.data || !query.data.recorded) {
    return (
      <p className="text-[10px] text-[var(--color-text-tertiary)]">{t("planReview.traceEmpty")}</p>
    );
  }

  return (
    <div className="flex max-h-40 flex-col gap-1.5 overflow-y-auto">
      {(query.data.steps ?? []).map((step) => (
        <StepTraceRow key={step.step_id ?? step.tool_run_id ?? step.tool_name} step={step} />
      ))}
    </div>
  );
}

export function PlanReviewCard({
  plan,
  sessionId,
  onConfirm,
  onCancel,
  onDismiss,
  onRetry,
  onSelectRevision,
  inline = false,
  docked = false,
  className,
}: PlanReviewCardProps) {
  const { t } = useTranslation();
  const [isTraceOpen, setIsTraceOpen] = useState(false);
  const [isQaOpen, setIsQaOpen] = useState(false);
  const qaPanelId = useId();
  const steps: DagStep[] = plan.dag_steps || [];
  const isPendingConfirm = plan.status === "pending_confirm";
  const isActive = plan.status === "queued" || plan.status === "running";
  const isFailed = plan.status === "failed";
  const isTerminalInline = inline && (plan.status === "completed" || plan.status === "cancelled");
  const [isCardExpanded, setIsCardExpanded] = useState(!isTerminalInline);
  const qaReport = plan.qa_report ?? null;
  const hasQaProvenance = Boolean(
    qaReport && ((qaReport.defects?.length ?? 0) > 0 || (qaReport.provenance?.length ?? 0) > 0),
  );

  useEffect(() => {
    if (isTerminalInline) {
      setIsCardExpanded(false);
    } else if (inline) {
      setIsCardExpanded(true);
    }
  }, [inline, isTerminalInline]);

  if (isTerminalInline && !isCardExpanded) {
    const statusLabel =
      plan.status === "completed"
        ? t("planReview.stepStatus.succeeded")
        : t("planReview.stepStatus.cancelled");
    const statusClass =
      plan.status === "completed"
        ? "bg-[var(--color-success-surface)] text-[var(--color-success-text)]"
        : "bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)]";

    return (
      <button
        type="button"
        data-testid="collapsed-plan-summary"
        aria-expanded={false}
        aria-label={t("planReview.expand")}
        onClick={() => setIsCardExpanded(true)}
        className={`flex w-full items-center justify-between gap-2 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-glass-popover)] px-3 py-2 text-left text-xs transition-colors hover:bg-[var(--color-surface-hover)] ${
          className || ""
        }`}
      >
        <div className="flex min-w-0 items-center gap-2">
          <Sparkles className="h-3.5 w-3.5 shrink-0 text-[var(--color-accent-blue)]" />
          <span className="font-semibold text-[var(--color-text-primary)]">
            {t("planReview.title")}
          </span>
          <span className="text-[11px] text-[var(--color-text-tertiary)]">
            {t("planReview.stepsCount", { count: steps.length })}
          </span>
        </div>
        <div className="flex shrink-0 items-center gap-1.5">
          <QaStatusBadge status={plan.verify_status} />
          <span className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${statusClass}`}>
            {statusLabel}
          </span>
          <ChevronDown className="h-3.5 w-3.5 text-[var(--color-text-tertiary)]" />
        </div>
      </button>
    );
  }

  const containerClass = inline
    ? "w-full p-3 flex flex-col gap-2.5 border border-[var(--color-glass-highlight)] bg-[var(--color-glass-popover)] shadow-none"
    : docked
      ? "pointer-events-auto relative z-50 w-[420px] max-w-[90vw] p-4 flex flex-col gap-3 shadow-2xl border border-[var(--color-glass-highlight)] bg-[var(--color-glass-popover)]"
      : "fixed bottom-24 left-1/2 -translate-x-1/2 z-50 w-[420px] max-w-[90vw] p-4 flex flex-col gap-3 shadow-2xl border border-[var(--color-glass-highlight)] bg-[var(--color-glass-popover)]";

  return (
    <GlassIsland
      surface="popover"
      className={`${containerClass} ${className || ""}`}
      initial={inline ? false : { opacity: 0, y: 20, scale: 0.95 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={inline ? undefined : { opacity: 0, y: 20, scale: 0.95 }}
    >
      {/* Header */}
      <div className="flex items-center justify-between gap-2 border-b border-[var(--color-border)] pb-2.5">
        <div className="flex min-w-0 items-center gap-2">
          <div className="w-5 h-5 shrink-0 rounded-md bg-gradient-to-tr from-[var(--color-accent-blue)] to-[var(--color-accent-indigo)] flex items-center justify-center shadow-sm">
            <Sparkles className="w-3 h-3 text-[var(--color-text-primary)]" />
          </div>
          <span className="font-semibold text-xs text-[var(--color-text-primary)]">
            {t("planReview.title")}
          </span>
          <QaStatusBadge status={plan.verify_status} />
        </div>

        <div className="flex shrink-0 items-center gap-1">
          {hasQaProvenance && (
            <button
              type="button"
              data-testid="plan-qa-provenance-toggle"
              onClick={() => setIsQaOpen((open) => !open)}
              aria-expanded={isQaOpen}
              aria-controls={qaPanelId}
              className="flex items-center gap-1 rounded-full px-2 py-1 text-[10px] font-medium text-[var(--color-text-tertiary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
            >
              <span>{t("planReview.qa.provenanceToggle")}</span>
              <ChevronDown
                className={`h-3 w-3 transition-transform ${isQaOpen ? "rotate-180" : ""}`}
              />
            </button>
          )}
          {isTerminalInline && (
            <button
              type="button"
              onClick={() => setIsCardExpanded(false)}
              aria-expanded={true}
              aria-label={t("planReview.collapse")}
              title={t("planReview.collapse")}
              className="p-1 rounded-full hover:bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)] transition-colors"
            >
              <ChevronDown className="h-3.5 w-3.5 rotate-180" />
            </button>
          )}
          {sessionId && (
            <button
              type="button"
              onClick={() => setIsTraceOpen((open) => !open)}
              aria-expanded={isTraceOpen}
              className="flex items-center gap-1 rounded-full px-2 py-1 text-[10px] font-medium text-[var(--color-text-tertiary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
            >
              <span>{t("planReview.traceToggle")}</span>
              <ChevronDown
                className={`h-3 w-3 transition-transform ${isTraceOpen ? "rotate-180" : ""}`}
              />
            </button>
          )}
          {!inline && onDismiss && (
            <button
              type="button"
              onClick={onDismiss}
              className="p-1 rounded-full hover:bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)] transition-colors"
              title={t("planReview.dismiss")}
            >
              <X className="w-3.5 h-3.5" />
            </button>
          )}
        </div>
      </div>

      {isQaOpen && qaReport && hasQaProvenance && (
        <QaProvenancePanel
          panelId={qaPanelId}
          report={qaReport}
          retryCount={plan.qa_retry_count ?? 0}
          onSelectRevision={onSelectRevision}
        />
      )}

      {isTraceOpen && sessionId && <PlanTraceDetails sessionId={sessionId} planId={plan.id} />}

      {/* User Prompt Context */}
      <div className="text-[11px] text-[var(--color-text-secondary)] italic bg-[var(--color-surface-subtle)] p-2 rounded-[var(--radius-control)] border border-[var(--color-border-subtle)]">
        &ldquo;{plan.user_prompt}&rdquo;
      </div>

      {/* Step Sequence List */}
      <div className="flex flex-col gap-2 max-h-56 overflow-y-auto pr-1 custom-scrollbar">
        {steps.map((step, idx) => {
          const stepTitle = formatPlanStepTitle(step, t);
          const stepParams = formatPlanStepParams(step, t);
          const failureMessage =
            step.status === "failed" && step.error_message
              ? resolveErrorMessage({
                  error_code: step.error_code ?? undefined,
                  params: step.error_params ?? undefined,
                  detail: step.error_message,
                })
              : null;
          return (
            <motion.div
              key={step.step_id}
              initial={{ opacity: 0, x: -10 }}
              animate={{ opacity: 1, x: 0 }}
              transition={{ delay: idx * 0.05 }}
              className="flex items-center justify-between gap-3 p-2 rounded-[var(--radius-control)] bg-[var(--color-surface-subtle)] border border-[var(--color-border-subtle)] text-xs"
            >
              <div className="flex items-center gap-2.5 min-w-0">
                <span className="w-4 h-4 rounded-full bg-[var(--color-surface-hover)] flex items-center justify-center font-mono text-[10px] text-[var(--color-text-secondary)] shrink-0">
                  {idx + 1}
                </span>
                <div className="flex flex-col min-w-0">
                  <span className="font-medium text-[var(--color-text-primary)] truncate">
                    {stepTitle}
                  </span>
                  {stepParams && (
                    <span className="truncate text-[10px] text-[var(--color-text-secondary)]">
                      {stepParams}
                    </span>
                  )}
                  {failureMessage && (
                    <span role="alert" className="text-[10px] text-[var(--color-danger-text)]">
                      {failureMessage}
                    </span>
                  )}
                </div>
              </div>
              <div className="flex items-center gap-1.5 shrink-0">
                {step.simulated && (
                  <span className="rounded-full border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-warning-text)]">
                    {t("planReview.simulated")}
                  </span>
                )}
                <StepBadge status={step.status} />
              </div>
            </motion.div>
          );
        })}
      </div>

      {/* Failure reason */}
      {isFailed && plan.error_message && (
        <p
          role="alert"
          className="rounded-[var(--radius-control)] border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] px-2.5 py-2 text-[11px] leading-relaxed text-[var(--color-danger-text)]"
        >
          {plan.error_message}
        </p>
      )}

      {/* Action Footer */}
      <div className="flex items-center justify-end gap-2 pt-2 border-t border-[var(--color-border)]">
        {isFailed && onRetry && (
          <button
            type="button"
            onClick={onRetry}
            className="flex items-center gap-1.5 px-4 py-1.5 rounded-[var(--radius-pill)] bg-[var(--color-accent-blue)] hover:brightness-110 text-[var(--color-text-on-accent)] font-semibold text-xs shadow-md transition-all"
          >
            <RotateCcw className="w-3.5 h-3.5" />
            <span>{t("planReview.retry")}</span>
          </button>
        )}
        {(isPendingConfirm || isActive) && (
          <button
            type="button"
            onClick={onCancel}
            className="flex items-center gap-1.5 px-4 py-1.5 rounded-[var(--radius-pill)] bg-[var(--color-surface-hover)] hover:brightness-125 text-[var(--color-text-primary)] font-medium text-xs transition-all"
          >
            <X className="w-3.5 h-3.5" />
            <span>{t("planReview.cancel")}</span>
          </button>
        )}
        {isPendingConfirm && (
          <button
            type="button"
            onClick={onConfirm}
            className="flex items-center gap-1.5 px-4 py-1.5 rounded-[var(--radius-pill)] bg-[var(--color-accent-blue)] hover:brightness-110 text-[var(--color-text-on-accent)] font-semibold text-xs shadow-md transition-all"
          >
            <Check className="w-3.5 h-3.5" />
            <span>{t("planReview.confirm")}</span>
          </button>
        )}
      </div>
    </GlassIsland>
  );
}

export default PlanReviewCard;
