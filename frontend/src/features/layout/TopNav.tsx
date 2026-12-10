import {
  ChevronLeft,
  Columns2,
  Download,
  History,
  Loader2,
  PanelRight,
  Redo2,
  Search,
  Sparkles,
  Undo2,
} from "lucide-react";
import { AnimatePresence } from "motion/react";
import { type ReactNode, type RefObject, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type { RevisionSummary } from "../../api/generated/types.gen";
import { GlassIsland } from "../../components/ui/GlassIsland";
import { ThemeToggle } from "../../components/ui/ThemeToggle";
import type { SSEConnectionState } from "../agent-bar/useSSE";
import { formatShortcut, isMacPlatform } from "../command-palette/commandTypes";

export type SaveStatus = "saving" | "saved" | "failed";

export interface TopNavProps {
  title?: string;
  saveStatus?: SaveStatus | null;
  onRetrySave?: () => void;
  canUndo?: boolean;
  canRedo?: boolean;
  isConnected?: boolean;
  connectionState?: SSEConnectionState;
  onRetryConnection?: () => void;
  revisions?: RevisionSummary[];
  currentRevisionId?: string | null;
  isRevisionsLoading?: boolean;
  isRevisionsError?: boolean;
  isReverting?: boolean;
  onBack?: () => void;
  onUndo?: () => void;
  onRedo?: () => void;
  onOpenHistory?: () => void;
  onRevertRevision?: (revisionId: string) => void;
  onCompareRevision?: (revisionId: string) => void;
  onRenameTitle?: (title: string) => Promise<void> | void;
  onExport?: () => void;
  onOpenCommandPalette?: () => void;
  isNarrowViewport?: boolean;
  isInspectorOpen?: boolean;
  onToggleInspector?: () => void;
  inspectorToggleRef?: RefObject<HTMLButtonElement | null>;
  providerBadge?: ReactNode;
  className?: string;
}

export function TopNav({
  title,
  saveStatus = null,
  onRetrySave,
  canUndo = false,
  canRedo = false,
  isConnected = false,
  connectionState,
  onRetryConnection,
  revisions,
  currentRevisionId = null,
  isRevisionsLoading = false,
  isRevisionsError = false,
  isReverting = false,
  onBack,
  onUndo,
  onRedo,
  onOpenHistory,
  onRevertRevision,
  onCompareRevision,
  onRenameTitle,
  onExport,
  onOpenCommandPalette,
  isNarrowViewport = false,
  isInspectorOpen = false,
  onToggleInspector,
  inspectorToggleRef,
  providerBadge,
  className,
}: TopNavProps) {
  const { t } = useTranslation();
  const commandShortcutLabel = useMemo(() => formatShortcut("⌘K", isMacPlatform()), []);
  const [isHistoryOpen, setIsHistoryOpen] = useState(false);
  const [isEditingTitle, setIsEditingTitle] = useState(false);
  const [draftTitle, setDraftTitle] = useState(title ?? "");
  const cancelEditRef = useRef(false);
  const titleInputRef = useRef<HTMLInputElement>(null);
  const showHistory = Boolean(
    onRevertRevision || onCompareRevision || revisions !== undefined || isRevisionsError,
  );

  useEffect(() => {
    if (!isEditingTitle) {
      setDraftTitle(title ?? "");
    }
  }, [title, isEditingTitle]);

  useEffect(() => {
    if (isEditingTitle) {
      titleInputRef.current?.focus();
      titleInputRef.current?.select();
    }
  }, [isEditingTitle]);

  const commitRename = () => {
    if (cancelEditRef.current) {
      cancelEditRef.current = false;
      setIsEditingTitle(false);
      setDraftTitle(title ?? "");
      return;
    }
    const trimmed = draftTitle.trim();
    setIsEditingTitle(false);
    if (!trimmed || trimmed === (title ?? "").trim()) {
      setDraftTitle(title ?? "");
      return;
    }
    void onRenameTitle?.(trimmed);
  };

  useEffect(() => {
    if (!isHistoryOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        setIsHistoryOpen(false);
      }
    };
    const handlePointerDown = (event: PointerEvent) => {
      const target = event.target;
      if (
        target instanceof Element &&
        (target.closest("[data-history-trigger]") || target.closest("[data-history-popover]"))
      ) {
        return;
      }
      setIsHistoryOpen(false);
    };
    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("pointerdown", handlePointerDown);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("pointerdown", handlePointerDown);
    };
  }, [isHistoryOpen]);

  const handleToggleHistory = () => {
    const next = !isHistoryOpen;
    setIsHistoryOpen(next);
    if (next) {
      onOpenHistory?.();
    }
  };

  const orderedRevisions = [...(revisions ?? [])].sort(
    (a, b) => b.revision_number - a.revision_number,
  );

  return (
    <>
      <GlassIsland
        className={`studio-top fixed top-4 left-1/2 -translate-x-1/2 z-40 flex max-w-[calc(100vw-24px)] items-center gap-1.5 min-[900px]:gap-2.5 overflow-hidden whitespace-nowrap px-2 min-[900px]:px-3.5 py-1.5 text-sm ${className || ""}`}
        initial={{ y: -20, opacity: 0 }}
        animate={{ y: 0, opacity: 1 }}
      >
        {/* Optional Back to Workspace Button */}
        {onBack && (
          <button
            type="button"
            onClick={onBack}
            aria-label={t("layout.topNav.backToWorkspace")}
            className="flex shrink-0 min-h-[36px] min-w-[36px] min-[900px]:min-h-0 min-[900px]:min-w-0 items-center justify-center gap-1 -ml-0.5 min-[900px]:-ml-1 pr-1.5 min-[900px]:pr-2 text-xs font-medium text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors border-r border-[var(--color-border)]"
            title={t("layout.topNav.backToWorkspace")}
          >
            <ChevronLeft className="w-4 h-4 shrink-0" />
            <span className="hidden min-[900px]:inline">{t("layout.topNav.workspace")}</span>
          </button>
        )}

        {/* Brand / Logo */}
        <div
          className="hidden sm:flex shrink-0 items-center pr-2 border-r border-[var(--color-border)]"
          title={t("app.shortName")}
        >
          <div className="w-5 h-5 rounded-md bg-gradient-to-tr from-[var(--color-accent-blue)] to-[var(--color-accent-indigo)] flex items-center justify-center shadow-sm">
            <Sparkles className="w-3 h-3 text-[var(--color-text-on-accent)]" />
          </div>
        </div>

        {/* Session Title */}
        {isEditingTitle && onRenameTitle ? (
          <input
            ref={titleInputRef}
            type="text"
            aria-label={t("layout.topNav.sessionTitleInput")}
            value={draftTitle}
            maxLength={255}
            onChange={(event) => setDraftTitle(event.target.value)}
            onBlur={commitRename}
            onKeyDown={(event) => {
              if (event.key === "Enter") {
                event.preventDefault();
                commitRename();
              } else if (event.key === "Escape") {
                event.preventDefault();
                cancelEditRef.current = true;
                setIsEditingTitle(false);
                setDraftTitle(title ?? "");
              }
            }}
            className="w-24 sm:w-32 rounded-[var(--radius-control)] border border-[var(--color-accent-blue)] bg-[var(--color-surface-muted)] px-1.5 py-0.5 text-xs font-medium text-[var(--color-text-primary)] outline-none"
          />
        ) : onRenameTitle ? (
          <button
            type="button"
            onClick={() => {
              cancelEditRef.current = false;
              setDraftTitle(title ?? "");
              setIsEditingTitle(true);
            }}
            title={t("layout.topNav.renameTitle")}
            className="min-w-0 flex-1 max-w-[84px] sm:max-w-[120px] min-[900px]:max-w-[140px] truncate rounded-[var(--radius-control)] px-1.5 py-0.5 text-left text-xs font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
          >
            {title ?? t("editor.untitledSession")}
          </button>
        ) : (
          <span className="font-medium text-xs text-[var(--color-text-secondary)] truncate max-w-[84px] sm:max-w-[120px]">
            {title ?? t("editor.untitledSession")}
          </span>
        )}

        {/* Document persistence state */}
        {saveStatus && (
          <output
            aria-label={t(
              saveStatus === "saving"
                ? "layout.topNav.saveSaving"
                : saveStatus === "failed"
                  ? "layout.topNav.saveFailed"
                  : "layout.topNav.saveSaved",
            )}
            className={`${saveStatus === "failed" ? "flex" : "hidden sm:flex"} shrink-0 items-center gap-1.5 rounded-[var(--radius-pill)] px-2 py-0.5 text-[11px] font-medium ${
              saveStatus === "failed"
                ? "bg-[var(--color-danger-surface)] text-[var(--color-danger-text)]"
                : "bg-[var(--color-surface-muted)] text-[var(--color-text-tertiary)]"
            }`}
          >
            {saveStatus === "saving" ? (
              <Loader2 className="h-3 w-3 animate-spin" />
            ) : (
              <span
                className={`h-1.5 w-1.5 rounded-full ${
                  saveStatus === "failed"
                    ? "bg-[var(--color-danger-text)]"
                    : "bg-[var(--color-success-text)]"
                }`}
              />
            )}
            <span className="hidden min-[900px]:inline">
              {t(
                saveStatus === "saving"
                  ? "layout.topNav.saveSaving"
                  : saveStatus === "failed"
                    ? "layout.topNav.saveFailed"
                    : "layout.topNav.saveSaved",
              )}
            </span>
            {saveStatus === "failed" && onRetrySave && (
              <button
                type="button"
                onClick={onRetrySave}
                className="rounded-full px-1.5 py-0.5 text-[10px] font-semibold text-[var(--color-danger-text)] underline-offset-2 hover:underline"
              >
                {t("layout.topNav.saveRetry")}
              </button>
            )}
          </output>
        )}

        {/* Undo / Redo / History Actions */}
        <div className="flex shrink-0 items-center gap-0.5 border-l border-[var(--color-border)] pl-1.5 min-[900px]:pl-2.5">
          <button
            type="button"
            onClick={onUndo}
            disabled={!canUndo}
            aria-label={t("layout.topNav.undo")}
            className="flex min-h-[36px] min-w-[36px] min-[900px]:min-h-0 min-[900px]:min-w-0 items-center justify-center p-1.5 rounded-[var(--radius-control)] hover:bg-[var(--color-surface-hover)] disabled:opacity-30 disabled:pointer-events-none text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors"
            title={t("layout.topNav.undo")}
          >
            <Undo2 className="w-4 h-4" />
          </button>
          <button
            type="button"
            onClick={onRedo}
            disabled={!canRedo}
            aria-label={t("layout.topNav.redo")}
            className="flex min-h-[36px] min-w-[36px] min-[900px]:min-h-0 min-[900px]:min-w-0 items-center justify-center p-1.5 rounded-[var(--radius-control)] hover:bg-[var(--color-surface-hover)] disabled:opacity-30 disabled:pointer-events-none text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] transition-colors"
            title={t("layout.topNav.redo")}
          >
            <Redo2 className="w-4 h-4" />
          </button>
          {showHistory && (
            <button
              type="button"
              data-history-trigger
              onClick={handleToggleHistory}
              aria-label={t("layout.topNav.history")}
              aria-expanded={isHistoryOpen}
              title={t("layout.topNav.history")}
              className={`flex min-h-[36px] min-w-[36px] min-[900px]:min-h-0 min-[900px]:min-w-0 items-center justify-center p-1.5 rounded-[var(--radius-control)] hover:bg-[var(--color-surface-hover)] transition-colors ${
                isHistoryOpen
                  ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)]"
                  : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
              }`}
            >
              <History className="w-4 h-4" />
            </button>
          )}
        </div>

        {/* Appearance, Provider Status, Export Action & SSE Connection Indicator */}
        <div className="flex shrink-0 items-center gap-1 min-[900px]:gap-2 border-l border-[var(--color-border)] pl-1.5 min-[900px]:pl-2.5">
          {onOpenCommandPalette && (
            <button
              type="button"
              onClick={onOpenCommandPalette}
              aria-label={t("layout.topNav.commandPalette")}
              title={`${t("layout.topNav.commandPalette")} (${commandShortcutLabel})`}
              className="flex shrink-0 min-h-[36px] min-w-[36px] min-[900px]:min-h-0 min-[900px]:min-w-0 items-center justify-center gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] p-1.5 min-[900px]:px-2 min-[900px]:py-1 text-xs text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
            >
              <Search className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
              <kbd className="hidden font-mono text-[10px] text-[var(--color-text-tertiary)] min-[900px]:inline">
                {commandShortcutLabel}
              </kbd>
            </button>
          )}
          {providerBadge}
          <ThemeToggle className="hidden min-[900px]:flex" />
          {!isConnected &&
            (connectionState === "degraded" && onRetryConnection ? (
              <button
                type="button"
                onClick={onRetryConnection}
                aria-label={t("layout.topNav.connectionDegraded")}
                title={t("layout.topNav.connectionDegraded")}
                className="flex shrink-0 items-center gap-1.5 rounded-[var(--radius-pill)] border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-warning-text)] transition-colors hover:brightness-110"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--color-warning-text)]" />
                <span>{t("layout.topNav.connectionDegraded")}</span>
              </button>
            ) : (
              <output
                aria-label={t("layout.topNav.disconnected")}
                title={t("layout.topNav.disconnected")}
                className="flex shrink-0 items-center gap-1.5 rounded-[var(--radius-pill)] border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] px-2 py-0.5 text-[11px] font-medium text-[var(--color-warning-text)]"
              >
                <span className="h-1.5 w-1.5 rounded-full bg-[var(--color-warning-text)]" />
                <span className="hidden min-[900px]:inline">{t("layout.topNav.disconnected")}</span>
              </output>
            ))}
          <button
            type="button"
            onClick={onExport}
            aria-label={t("layout.topNav.export")}
            title={t("layout.topNav.export")}
            className="flex shrink-0 min-h-[36px] min-w-[36px] min-[900px]:min-h-0 min-[900px]:min-w-0 items-center justify-center gap-1.5 whitespace-nowrap px-2 min-[900px]:px-3 py-1.5 rounded-[var(--radius-pill)] bg-[var(--color-accent-blue)] hover:brightness-110 text-[var(--color-text-on-accent)] font-medium text-xs shadow-sm transition-colors"
          >
            <Download className="w-3.5 h-3.5" />
            <span className="hidden min-[900px]:inline">{t("layout.topNav.export")}</span>
          </button>
          {isNarrowViewport && onToggleInspector && (
            <button
              ref={inspectorToggleRef}
              type="button"
              data-testid="topnav-inspector-toggle"
              onClick={onToggleInspector}
              aria-expanded={isInspectorOpen}
              aria-label={t("layout.topNav.toggleInspector")}
              title={t("layout.topNav.toggleInspector")}
              className={`flex min-h-[36px] min-w-[36px] items-center justify-center p-1.5 rounded-[var(--radius-control)] hover:bg-[var(--color-surface-hover)] transition-colors ${
                isInspectorOpen
                  ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)]"
                  : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)]"
              }`}
            >
              <PanelRight className="w-4 h-4" />
            </button>
          )}
        </div>
      </GlassIsland>

      <AnimatePresence>
        {showHistory && isHistoryOpen && (
          <GlassIsland
            elevated
            data-history-popover
            initial={{ opacity: 0, y: -8, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: -8, scale: 0.97 }}
            className="fixed top-16 left-1/2 -translate-x-1/2 z-50 w-80 max-w-[90vw] bg-[var(--color-glass-popover)] p-3"
          >
            <section aria-label={t("layout.topNav.historyTitle")} className="flex flex-col gap-2">
              <div className="flex items-center justify-between border-b border-[var(--color-border)] pb-2">
                <span className="text-xs font-semibold text-[var(--color-text-primary)]">
                  {t("layout.topNav.historyTitle")}
                </span>
              </div>

              {isRevisionsLoading ? (
                <div className="flex items-center gap-2 py-3 text-xs text-[var(--color-text-tertiary)]">
                  <Loader2 className="h-3.5 w-3.5 animate-spin" />
                  <span>{t("layout.topNav.historyLoading")}</span>
                </div>
              ) : isRevisionsError ? (
                <p role="alert" className="py-3 text-xs text-[var(--color-danger-text)]">
                  {t("layout.topNav.historyError")}
                </p>
              ) : orderedRevisions.length === 0 ? (
                <p className="py-3 text-xs text-[var(--color-text-tertiary)]">
                  {t("layout.topNav.historyEmpty")}
                </p>
              ) : (
                <div className="flex max-h-64 flex-col gap-1 overflow-y-auto pr-0.5 custom-scrollbar">
                  {orderedRevisions.map((rev) => {
                    const isCurrent = rev.id === currentRevisionId;
                    const summary = rev.action_summary || t("layout.topNav.revisionFallback");
                    return (
                      <div key={rev.id} className="flex items-center gap-1">
                        <button
                          type="button"
                          disabled={isCurrent || isReverting || !onRevertRevision}
                          onClick={() => {
                            onRevertRevision?.(rev.id);
                            setIsHistoryOpen(false);
                          }}
                          className={`flex min-w-0 flex-1 items-center justify-between gap-2 rounded-[var(--radius-control)] px-2.5 py-2 text-left text-xs transition-colors ${
                            isCurrent
                              ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] cursor-default"
                              : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] disabled:opacity-50"
                          }`}
                        >
                          <div className="flex min-w-0 items-center gap-2">
                            <span className="shrink-0 font-mono text-[11px] text-[var(--color-text-tertiary)]">
                              #{rev.revision_number}
                            </span>
                            <span className="truncate font-medium">{summary}</span>
                          </div>
                          {isCurrent ? (
                            <span className="shrink-0 rounded-full bg-[var(--color-accent-blue)]/20 px-2 py-0.5 text-[10px] font-medium text-[var(--color-accent-blue)]">
                              {t("layout.topNav.currentRevision")}
                            </span>
                          ) : (
                            onRevertRevision && (
                              <span className="shrink-0 text-[10px] font-medium text-[var(--color-accent-blue)]">
                                {t("layout.topNav.restoreRevision")}
                              </span>
                            )
                          )}
                        </button>
                        {!isCurrent && onCompareRevision && (
                          <button
                            type="button"
                            onClick={() => {
                              onCompareRevision(rev.id);
                              setIsHistoryOpen(false);
                            }}
                            title={t("layout.topNav.compareRevision")}
                            aria-label={`${t("layout.topNav.compareRevision")} #${rev.revision_number}`}
                            className="shrink-0 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-2 text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
                          >
                            <Columns2 className="h-3.5 w-3.5" />
                          </button>
                        )}
                      </div>
                    );
                  })}
                </div>
              )}
            </section>
          </GlassIsland>
        )}
      </AnimatePresence>
    </>
  );
}

export default TopNav;
