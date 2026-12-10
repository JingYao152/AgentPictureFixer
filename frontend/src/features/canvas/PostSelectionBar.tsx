import { Eraser, Paintbrush, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { GlassIsland } from "../../components/ui/GlassIsland";

export interface PostSelectionBarProps {
  isClearing: boolean;
  onEraseSelection: () => void;
  onReplaceSelection: () => void;
  onClearSelection: () => void;
}

/** Contextual action island shown above AgentBar when a committed selection mask exists. */
export function PostSelectionBar({
  isClearing,
  onEraseSelection,
  onReplaceSelection,
  onClearSelection,
}: Readonly<PostSelectionBarProps>) {
  const { t } = useTranslation();

  return (
    <GlassIsland
      data-testid="post-selection-bar"
      elevated
      className="pointer-events-auto flex items-center gap-1.5 px-2.5 py-1.5 text-xs shadow-xl"
    >
      <button
        type="button"
        onClick={onEraseSelection}
        className="flex items-center gap-1 rounded-[var(--radius-control)] bg-[var(--color-surface-muted)] px-2.5 py-1 font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)]"
      >
        <Eraser className="h-3.5 w-3.5 text-[var(--color-accent-blue)]" />
        <span>{t("selection.eraseSelection")}</span>
      </button>
      <button
        type="button"
        onClick={onReplaceSelection}
        className="flex items-center gap-1 rounded-[var(--radius-control)] bg-[var(--color-accent-blue)] px-2.5 py-1 font-medium text-[var(--color-text-on-accent)] transition-all hover:brightness-110"
      >
        <Paintbrush className="h-3.5 w-3.5" />
        <span>{t("selection.replaceSelection")}</span>
      </button>
      <button
        type="button"
        disabled={isClearing}
        onClick={onClearSelection}
        className="flex items-center gap-1 rounded-[var(--radius-control)] px-2.5 py-1 font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] disabled:opacity-40"
      >
        <X className="h-3.5 w-3.5" />
        <span>{t("selection.clearSelection")}</span>
      </button>
    </GlassIsland>
  );
}
