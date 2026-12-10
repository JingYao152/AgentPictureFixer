import { Check, Eraser, FlipHorizontal2, Paintbrush, Redo2, Trash2, Undo2, X } from "lucide-react";
import { useTranslation } from "react-i18next";
import { ScrubberSlider } from "../../components/ui/ScrubberSlider";
import { useViewportStore } from "../../stores/useViewportStore";
import type { SamExecutionProvider } from "./samOnnxPreview";
import type { SamPreviewStatus } from "./useSamHoverPreview";

export interface SelectionToolbarProps {
  canUndo: boolean;
  canRedo: boolean;
  canApply: boolean;
  isApplying: boolean;
  isRefining?: boolean;
  simulated?: boolean;
  docked?: boolean;
  samPreviewStatus?: SamPreviewStatus;
  samExecutionProvider?: SamExecutionProvider | null;
  onClear: () => void;
  onInvert: () => void;
  onApply: () => void;
  onCancel: () => void;
  onUndo: () => void;
  onRedo: () => void;
}

const iconButton =
  "flex h-8 w-8 items-center justify-center rounded-md text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] disabled:cursor-not-allowed disabled:opacity-40";

/** Floating toolbar for painting, refining, and committing a selection. */
export function SelectionToolbar({
  canUndo,
  canRedo,
  canApply,
  isApplying,
  isRefining = false,
  simulated = false,
  docked = false,
  samPreviewStatus = "idle",
  samExecutionProvider = null,
  onClear,
  onInvert,
  onApply,
  onCancel,
  onUndo,
  onRedo,
}: SelectionToolbarProps) {
  const { t } = useTranslation();
  const brushSize = useViewportStore((state) => state.brushSize);
  const setBrushSize = useViewportStore((state) => state.setBrushSize);
  const brushMode = useViewportStore((state) => state.brushMode);
  const setBrushMode = useViewportStore((state) => state.setBrushMode);

  const positionClass = docked
    ? "pointer-events-auto relative z-50"
    : "fixed bottom-24 left-1/2 z-50 -translate-x-1/2";

  const samBadgeLabel =
    samPreviewStatus === "loading"
      ? t("selection.samLoading")
      : samPreviewStatus === "ready"
        ? t("selection.samReady", {
            provider: samExecutionProvider === "webgpu" ? "WebGPU" : "WASM",
          })
        : samPreviewStatus === "fallback"
          ? t("selection.samFallback")
          : null;

  const samBadgeStyle =
    samPreviewStatus === "ready"
      ? "bg-[var(--color-accent-green)]/15 text-[var(--color-accent-green)]"
      : samPreviewStatus === "loading"
        ? "bg-[var(--color-accent-blue)]/15 text-[var(--color-accent-blue)]"
        : "bg-[var(--color-surface-muted)] text-[var(--color-text-secondary)]";

  return (
    <div
      className={`${positionClass} flex items-center gap-2 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-3 py-2 text-xs text-[var(--color-text-primary)] shadow-2xl backdrop-blur-2xl`}
    >
      <div className="flex items-center gap-1">
        <button
          type="button"
          onClick={() => setBrushMode("paint")}
          title={t("selection.paint")}
          aria-label={t("selection.paint")}
          className={`${iconButton} ${
            brushMode === "paint"
              ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)]"
              : ""
          }`}
        >
          <Paintbrush className="h-4 w-4" />
        </button>
        <button
          type="button"
          onClick={() => setBrushMode("erase")}
          title={t("selection.erase")}
          aria-label={t("selection.erase")}
          className={`${iconButton} ${
            brushMode === "erase"
              ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)]"
              : ""
          }`}
        >
          <Eraser className="h-4 w-4" />
        </button>
      </div>

      <div className="w-32">
        <ScrubberSlider
          label={t("selection.brushSize")}
          value={brushSize}
          min={1}
          max={100}
          defaultValue={28}
          unit="px"
          onChange={(value) => setBrushSize(Math.round(value))}
        />
      </div>

      {isRefining && (
        <span
          data-testid="sam-brush-refine-badge"
          className="rounded-full bg-[var(--color-accent-blue)]/15 px-2 py-0.5 text-[10px] font-medium text-[var(--color-accent-blue)] whitespace-nowrap"
        >
          {t("selection.refineBadge")}
        </span>
      )}

      {simulated && (
        <span className="rounded-full bg-[var(--color-accent-amber)]/15 px-2 py-0.5 text-[10px] font-medium text-[var(--color-accent-amber)]">
          {t("selection.simulated")}
        </span>
      )}

      {samBadgeLabel && (
        <span
          data-testid="sam-preview-status"
          className={`rounded-full px-2 py-0.5 text-[10px] font-medium whitespace-nowrap ${samBadgeStyle}`}
        >
          {samBadgeLabel}
        </span>
      )}

      <div className="h-6 w-px bg-[var(--color-border)]" />

      <button
        type="button"
        onClick={onClear}
        title={t("selection.clear")}
        aria-label={t("selection.clear")}
        className={iconButton}
      >
        <Trash2 className="h-4 w-4" />
      </button>
      <button
        type="button"
        onClick={onInvert}
        title={t("selection.invert")}
        aria-label={t("selection.invert")}
        className={iconButton}
      >
        <FlipHorizontal2 className="h-4 w-4" />
      </button>
      <button
        type="button"
        onClick={onUndo}
        disabled={!canUndo}
        title={t("selection.undo")}
        aria-label={t("selection.undo")}
        className={iconButton}
      >
        <Undo2 className="h-4 w-4" />
      </button>
      <button
        type="button"
        onClick={onRedo}
        disabled={!canRedo}
        title={t("selection.redo")}
        aria-label={t("selection.redo")}
        className={iconButton}
      >
        <Redo2 className="h-4 w-4" />
      </button>

      <div className="h-6 w-px bg-[var(--color-border)]" />

      <button
        type="button"
        onClick={onCancel}
        className="flex items-center gap-1 rounded-md px-2.5 py-1 font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
      >
        <X className="h-3.5 w-3.5" />
        <span>{t("selection.cancel")}</span>
      </button>
      <button
        type="button"
        onClick={onApply}
        disabled={!canApply || isApplying}
        className="flex items-center gap-1 rounded-md bg-[var(--color-accent-blue)] px-2.5 py-1 font-medium text-[var(--color-text-on-accent)] transition-colors hover:brightness-110 disabled:cursor-not-allowed disabled:opacity-40"
      >
        <Check className="h-3.5 w-3.5" />
        <span>{isApplying ? t("selection.applying") : t("selection.apply")}</span>
      </button>
    </div>
  );
}

export default SelectionToolbar;
