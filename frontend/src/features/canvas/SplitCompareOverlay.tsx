import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from "react";
import { useTranslation } from "react-i18next";
import { GlassSelect, type GlassSelectOption } from "../../components/ui/GlassSelect";

export interface SplitCompareOverlayProps {
  showsSplit: boolean;
  isLoading: boolean;
  parentRevisionNumber?: number | null;
  currentRevisionNumber?: number | null;
  originalRevisionId?: string | null;
  currentRevisionId?: string | null;
  activeSplitLeftRevisionId?: string | null;
  splitOptions: GlassSelectOption[];
  splitRatio: number;
  onSelectRevision: (revisionId: string) => void;
  onDividerPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onDividerPointerMove: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onDividerPointerUp: (event: ReactPointerEvent<HTMLDivElement>) => void;
  onDividerKeyDown: (event: ReactKeyboardEvent<HTMLElement>) => void;
}

/** Floating split-view revision labels, historical selector, and draggable divider. */
export function SplitCompareOverlay({
  showsSplit,
  isLoading,
  parentRevisionNumber,
  currentRevisionNumber,
  originalRevisionId,
  currentRevisionId,
  activeSplitLeftRevisionId,
  splitOptions,
  splitRatio,
  onSelectRevision,
  onDividerPointerDown,
  onDividerPointerMove,
  onDividerPointerUp,
  onDividerKeyDown,
}: Readonly<SplitCompareOverlayProps>) {
  const { t } = useTranslation();

  return (
    <>
      {showsSplit && (
        <>
          <div className="pointer-events-none fixed inset-0 z-30">
            <div className="pointer-events-auto absolute top-20 left-4 flex flex-wrap items-center gap-1.5">
              <span className="rounded-full border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-3 py-1 text-[11px] font-medium text-[var(--color-text-primary)] shadow-lg backdrop-blur-xl">
                {t("editor.compareBefore", { number: parentRevisionNumber ?? "–" })}
              </span>
              {originalRevisionId &&
                originalRevisionId !== currentRevisionId &&
                originalRevisionId !== activeSplitLeftRevisionId && (
                  <button
                    type="button"
                    onClick={() => onSelectRevision(originalRevisionId)}
                    className="rounded-full border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-accent-blue)] shadow-lg backdrop-blur-xl transition-colors hover:bg-[var(--color-surface-hover)]"
                  >
                    {t("editor.compareOriginalPreset")}
                  </button>
                )}
              {splitOptions.length > 1 && activeSplitLeftRevisionId && (
                <GlassSelect
                  ariaLabel={t("editor.compareChooseRevision")}
                  value={activeSplitLeftRevisionId}
                  displayLabel={`#${parentRevisionNumber ?? "–"}`}
                  options={splitOptions}
                  onChange={onSelectRevision}
                  buttonClassName="rounded-full bg-[var(--color-glass-elevated)] px-2.5 py-1 text-[11px] shadow-lg backdrop-blur-xl"
                  menuClassName="min-w-[200px]"
                />
              )}
            </div>
            <span className="absolute top-20 right-4 rounded-full border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-3 py-1 text-[11px] font-medium text-[var(--color-text-primary)] shadow-lg backdrop-blur-xl">
              {t("editor.compareAfter", { number: currentRevisionNumber ?? "–" })}
            </span>
          </div>
          <div
            className="fixed top-0 bottom-0 z-30 w-3 -translate-x-1/2 cursor-col-resize touch-none"
            style={{ left: `${splitRatio * 100}%` }}
            onPointerDown={onDividerPointerDown}
            onPointerMove={onDividerPointerMove}
            onPointerUp={onDividerPointerUp}
            onPointerCancel={onDividerPointerUp}
          >
            <hr
              aria-orientation="vertical"
              aria-label={t("editor.compareDivider")}
              aria-valuemin={5}
              aria-valuemax={95}
              aria-valuenow={Math.round(splitRatio * 100)}
              tabIndex={0}
              onKeyDown={onDividerKeyDown}
              className="absolute inset-y-0 left-1/2 m-0 w-px -translate-x-1/2 cursor-col-resize border-0 bg-[var(--color-text-primary)] opacity-40 outline-none transition-all focus-visible:w-0.5 focus-visible:opacity-100 focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)] focus-visible:ring-offset-1 focus-visible:ring-offset-transparent"
            />
            <span className="pointer-events-none absolute top-1/2 left-1/2 flex h-10 w-6 -translate-x-1/2 -translate-y-1/2 items-center justify-center rounded-full border border-[var(--color-border)] bg-[var(--color-glass-elevated)] shadow-lg backdrop-blur-xl">
              <span className="h-3.5 w-px bg-[var(--color-text-tertiary)]" />
            </span>
          </div>
        </>
      )}
      {isLoading && (
        <div className="pointer-events-none fixed inset-0 z-30 flex items-center justify-center">
          <span className="rounded-full border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-3 py-1.5 text-xs text-[var(--color-text-secondary)] shadow-lg backdrop-blur-xl">
            {t("editor.compareLoading")}
          </span>
        </div>
      )}
    </>
  );
}
