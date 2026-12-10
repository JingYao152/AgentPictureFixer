import { Columns2, Eye } from "lucide-react";
import { useTranslation } from "react-i18next";
import { GlassIsland } from "../../../components/ui/GlassIsland";

export interface CompareFloatingIslandProps {
  isComparing: boolean;
  isSplitView: boolean;
  canOpenSplit: boolean;
  onSetComparing: (comparing: boolean) => void;
  onToggleSplit: () => void;
}

export function CompareFloatingIsland({
  isComparing,
  isSplitView,
  canOpenSplit,
  onSetComparing,
  onToggleSplit,
}: Readonly<CompareFloatingIslandProps>) {
  const { t } = useTranslation();

  return (
    <GlassIsland
      className="studio-compare-btn fixed bottom-4 left-3 sm:left-4 z-40 flex items-center p-1"
      initial={{ y: 20, opacity: 0 }}
      animate={{ y: 0, opacity: 1 }}
    >
      <button
        type="button"
        aria-label={t("editor.compare")}
        onPointerDown={() => onSetComparing(true)}
        onPointerUp={() => onSetComparing(false)}
        onPointerLeave={() => onSetComparing(false)}
        onPointerCancel={() => onSetComparing(false)}
        className={`flex min-h-[36px] min-w-[36px] md:min-h-0 md:min-w-0 items-center justify-center gap-1.5 touch-none select-none px-2 md:px-3 py-1.5 rounded-[var(--radius-control)] font-medium text-xs transition-colors ${
          isComparing
            ? "bg-[var(--color-accent-amber)] text-[var(--color-text-on-amber)] font-semibold shadow-sm"
            : "bg-[var(--color-surface-muted)] hover:bg-[var(--color-surface-hover)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
        }`}
        title={t("editor.compareHint")}
      >
        <Eye className="w-3.5 h-3.5" />
        <span className="hidden md:inline">{t("editor.compare")}</span>
      </button>
      <button
        type="button"
        aria-label={t("editor.compareSplit")}
        onClick={onToggleSplit}
        disabled={!isSplitView && !canOpenSplit}
        aria-pressed={isSplitView}
        className={`ml-1 flex min-h-[36px] min-w-[36px] md:min-h-0 md:min-w-0 items-center justify-center gap-1.5 px-2 md:px-3 py-1.5 rounded-[var(--radius-control)] font-medium text-xs transition-colors disabled:opacity-40 disabled:pointer-events-none ${
          isSplitView
            ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)] font-semibold shadow-sm"
            : "bg-[var(--color-surface-muted)] hover:bg-[var(--color-surface-hover)] text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
        }`}
        title={
          canOpenSplit || isSplitView ? t("editor.compareSplitHint") : t("editor.compareNoParent")
        }
      >
        <Columns2 className="w-3.5 h-3.5" />
        <span className="hidden md:inline">{t("editor.compareSplit")}</span>
      </button>
    </GlassIsland>
  );
}
