import { Columns2, RotateCcw } from "lucide-react";
import { useState } from "react";
import { useTranslation } from "react-i18next";
import type { AgentTurnResponse } from "../../api/generated/types.gen";
import { formatToolParams, formatToolTitle } from "./formatPlanStep";

export type AgentStopReason = NonNullable<AgentTurnResponse["stop_reason"]>;

export interface ReactTraceItem {
  iteration: number;
  tool: string;
  params_summary?: Record<string, unknown>;
  status: "succeeded" | "failed" | "blocked" | "handoff";
  revision_id?: string | null;
  revision_number?: number | null;
  observation?: string;
}

export interface ReactTraceListProps {
  steps: ReactTraceItem[];
  stopReason?: AgentStopReason | null;
  onCompareRevision?: (revisionId: string) => void;
  onRevertRevision?: (revisionId: string) => void;
}

const STATUS_BADGE_CLASS: Record<ReactTraceItem["status"], string> = {
  succeeded: "bg-[var(--color-success-surface)] text-[var(--color-success-text)]",
  failed: "bg-[var(--color-danger-surface)] text-[var(--color-danger-text)]",
  blocked: "bg-[var(--color-accent-amber)]/15 text-[var(--color-accent-amber)]",
  handoff: "bg-[var(--color-accent-indigo)]/15 text-[var(--color-accent-indigo)]",
};

const STATUS_LABEL_KEY: Record<
  ReactTraceItem["status"],
  | "agentBar.reactTrace.status.succeeded"
  | "agentBar.reactTrace.status.failed"
  | "agentBar.reactTrace.status.blocked"
  | "agentBar.reactTrace.status.handoff"
> = {
  succeeded: "agentBar.reactTrace.status.succeeded",
  failed: "agentBar.reactTrace.status.failed",
  blocked: "agentBar.reactTrace.status.blocked",
  handoff: "agentBar.reactTrace.status.handoff",
};

const LONG_OBSERVATION_THRESHOLD = 90;

export function ReactTraceList({
  steps,
  stopReason,
  onCompareRevision,
  onRevertRevision,
}: ReactTraceListProps) {
  const { t } = useTranslation();
  const [expandedObs, setExpandedObs] = useState<Record<string, boolean>>({});
  const [openRevMenuKey, setOpenRevMenuKey] = useState<string | null>(null);

  if (steps.length === 0) return null;

  return (
    <div
      data-testid="react-trace-list"
      className="flex flex-col gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-subtle)] p-2 text-[11px]"
    >
      <div className="flex items-center justify-between gap-2">
        <span className="text-[10px] font-semibold text-[var(--color-text-secondary)]">
          {t("agentBar.reactTrace.title")}
        </span>
        {stopReason && (
          <span className="rounded-full bg-[var(--color-surface-hover)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-text-secondary)]">
            {t(`agentBar.stopReason.${stopReason}`)}
          </span>
        )}
      </div>

      <ol className="flex flex-col gap-1.5">
        {steps.map((step) => {
          const stepKey = `${step.iteration}-${step.tool}-${step.revision_id ?? "none"}`;
          const stepTitle = formatToolTitle(step.tool, undefined, t);
          const stepParams = formatToolParams(step.tool, step.params_summary, t);
          const obs = step.observation?.trim() ?? "";
          const isLongObs = obs.length > LONG_OBSERVATION_THRESHOLD || obs.includes("\n");
          const isObsExpanded = Boolean(expandedObs[stepKey]);
          const revLabel =
            step.revision_number != null
              ? t("agentBar.reactTrace.revision", { number: step.revision_number })
              : step.revision_id
                ? step.revision_id.slice(0, 8)
                : null;
          const canActOnRevision = Boolean(
            step.revision_id && (onCompareRevision || onRevertRevision),
          );
          const isRevMenuOpen = openRevMenuKey === stepKey;

          return (
            <li
              key={stepKey}
              className="flex flex-col gap-1 rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-muted)] px-2 py-1.5"
            >
              <div className="flex items-center justify-between gap-2">
                <div className="flex min-w-0 items-center gap-1.5">
                  <span className="shrink-0 rounded-full bg-[var(--color-surface-hover)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-text-secondary)]">
                    {t("agentBar.reactTrace.iteration", { count: step.iteration })}
                  </span>
                  <span className="truncate text-[11px] font-medium text-[var(--color-text-primary)]">
                    {stepTitle}
                  </span>
                </div>

                <div className="flex shrink-0 items-center gap-1.5">
                  {revLabel &&
                    (canActOnRevision && step.revision_id ? (
                      <button
                        type="button"
                        aria-expanded={isRevMenuOpen}
                        onClick={() => setOpenRevMenuKey(isRevMenuOpen ? null : stepKey)}
                        className="rounded-full bg-[var(--color-surface-hover)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-accent-blue)] transition-colors hover:bg-[var(--color-surface-active)]"
                      >
                        {revLabel}
                      </button>
                    ) : (
                      <span className="rounded-full bg-[var(--color-surface-hover)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-text-tertiary)]">
                        {revLabel}
                      </span>
                    ))}
                  <span
                    className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${STATUS_BADGE_CLASS[step.status]}`}
                  >
                    {t(STATUS_LABEL_KEY[step.status])}
                  </span>
                </div>
              </div>

              {stepParams && (
                <p className="truncate text-[10px] text-[var(--color-text-secondary)]">
                  {stepParams}
                </p>
              )}

              {canActOnRevision && step.revision_id && isRevMenuOpen && (
                <div className="flex items-center justify-end gap-1.5 pt-0.5">
                  {onCompareRevision && (
                    <button
                      type="button"
                      onClick={() => {
                        onCompareRevision(step.revision_id as string);
                        setOpenRevMenuKey(null);
                      }}
                      className="flex items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)]"
                    >
                      <Columns2 className="h-2.5 w-2.5" />
                      <span>{t("agentBar.reactTrace.compareRevision")}</span>
                    </button>
                  )}
                  {onRevertRevision && (
                    <button
                      type="button"
                      onClick={() => {
                        onRevertRevision(step.revision_id as string);
                        setOpenRevMenuKey(null);
                      }}
                      className="flex items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2 py-0.5 text-[10px] font-medium text-[var(--color-accent-blue)] transition-colors hover:bg-[var(--color-surface-hover)]"
                    >
                      <RotateCcw className="h-2.5 w-2.5" />
                      <span>{t("agentBar.reactTrace.revertRevision")}</span>
                    </button>
                  )}
                </div>
              )}

              {obs && (
                <div className="flex flex-col items-start gap-0.5">
                  <p
                    className={`${isObsExpanded ? "" : "line-clamp-2"} text-[10px] leading-snug text-[var(--color-text-secondary)]`}
                  >
                    {obs}
                  </p>
                  {isLongObs && (
                    <button
                      type="button"
                      aria-expanded={isObsExpanded}
                      onClick={() =>
                        setExpandedObs((prev) => ({ ...prev, [stepKey]: !isObsExpanded }))
                      }
                      className="text-[10px] font-medium text-[var(--color-accent-blue)] hover:underline"
                    >
                      {isObsExpanded
                        ? t("agentBar.reactTrace.showLess")
                        : t("agentBar.reactTrace.showMore")}
                    </button>
                  )}
                </div>
              )}
            </li>
          );
        })}
      </ol>
    </div>
  );
}

export default ReactTraceList;
