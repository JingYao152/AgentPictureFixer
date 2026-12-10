import { Columns2, Eye, RotateCcw, Sparkles, X } from "lucide-react";
import { useReducedMotion } from "motion/react";
import { useEffect } from "react";
import { useTranslation } from "react-i18next";
import { APPLE_SPRING, GlassIsland } from "../../../components/ui/GlassIsland";

export interface PostAiResultPillProps {
  beforeRevisionId: string;
  isComparingPreview: boolean;
  isSplitView: boolean;
  isRevertDisabled: boolean;
  onHoldCompareStart: (revisionId: string) => void;
  onHoldCompareEnd: () => void;
  onPrefetchRevision?: (revisionId: string) => void;
  onSplitCompare: (revisionId: string) => void;
  onRevert: (revisionId: string) => void;
  onDismiss: () => void;
}

export function PostAiResultPill({
  beforeRevisionId,
  isComparingPreview,
  isSplitView,
  isRevertDisabled,
  onHoldCompareStart,
  onHoldCompareEnd,
  onPrefetchRevision,
  onSplitCompare,
  onRevert,
  onDismiss,
}: Readonly<PostAiResultPillProps>) {
  const { t } = useTranslation();
  const prefersReducedMotion = useReducedMotion();

  useEffect(() => {
    onPrefetchRevision?.(beforeRevisionId);
  }, [beforeRevisionId, onPrefetchRevision]);

  return (
    <GlassIsland
      data-testid="post-ai-result-pill"
      surface="elevated"
      elevated
      initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, y: 8, scale: 0.98 }}
      animate={{ opacity: 1, y: 0, scale: 1 }}
      exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, y: 8, scale: 0.98 }}
      transition={prefersReducedMotion ? { duration: 0.12 } : APPLE_SPRING}
      className="pointer-events-auto flex flex-wrap items-center gap-1.5 rounded-[var(--radius-pill)] px-2.5 py-1.5 text-xs shadow-2xl"
    >
      <span className="flex items-center gap-1.5 pl-1 pr-1 font-medium text-[var(--color-text-primary)]">
        <Sparkles className="h-3.5 w-3.5 text-[var(--color-accent-blue)]" aria-hidden="true" />
        <span>{t("agentBar.postAiPill.title")}</span>
      </span>

      <button
        type="button"
        disabled={isSplitView}
        aria-pressed={isComparingPreview}
        onPointerEnter={() => onPrefetchRevision?.(beforeRevisionId)}
        onFocus={() => onPrefetchRevision?.(beforeRevisionId)}
        onPointerDown={(e) => {
          if (
            (typeof e.button === "number" && e.button !== 0) ||
            (e.pointerType === "touch" && e.isPrimary === false)
          ) {
            return;
          }
          onHoldCompareStart(beforeRevisionId);
        }}
        onPointerUp={onHoldCompareEnd}
        onPointerLeave={onHoldCompareEnd}
        onPointerCancel={onHoldCompareEnd}
        onBlur={onHoldCompareEnd}
        onContextMenu={(e) => e.preventDefault()}
        onKeyDown={(e) => {
          if (e.repeat) return;
          if (e.key === " " || e.key === "Enter") {
            e.preventDefault();
            onHoldCompareStart(beforeRevisionId);
          }
        }}
        onKeyUp={(e) => {
          if (e.key === " " || e.key === "Enter") {
            onHoldCompareEnd();
          }
        }}
        className={`flex min-h-[26px] items-center gap-1 rounded-[var(--radius-pill)] border px-2.5 py-1 text-[11px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)] disabled:pointer-events-none disabled:opacity-40 ${
          isComparingPreview
            ? "border-[var(--color-accent-amber)] bg-[var(--color-accent-amber)] text-[var(--color-text-on-amber)]"
            : "border-[var(--color-border)] bg-[var(--color-surface-muted)] text-[var(--color-text-primary)] hover:bg-[var(--color-surface-hover)]"
        }`}
      >
        <Eye className="h-3 w-3" aria-hidden="true" />
        <span>{t("agentBar.turnActions.holdCompare")}</span>
      </button>

      <button
        type="button"
        onClick={() => onSplitCompare(beforeRevisionId)}
        className="flex min-h-[26px] items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)]"
      >
        <Columns2 className="h-3 w-3" aria-hidden="true" />
        <span>{t("agentBar.turnActions.splitCompare")}</span>
      </button>

      <button
        type="button"
        disabled={isRevertDisabled}
        onClick={() => onRevert(beforeRevisionId)}
        className="flex min-h-[26px] items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-warning-surface)] hover:text-[var(--color-warning-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)] disabled:pointer-events-none disabled:opacity-40"
      >
        <RotateCcw className="h-3 w-3" aria-hidden="true" />
        <span>{t("agentBar.turnActions.revertBeforeTurn")}</span>
      </button>

      <button
        type="button"
        onClick={onDismiss}
        aria-label={t("agentBar.postAiPill.dismiss")}
        title={t("agentBar.postAiPill.dismiss")}
        className="flex h-6 w-6 items-center justify-center rounded-full text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)]"
      >
        <X className="h-3.5 w-3.5" aria-hidden="true" />
      </button>
    </GlassIsland>
  );
}

export default PostAiResultPill;
