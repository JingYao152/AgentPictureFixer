import { useTranslation } from "react-i18next";

export interface VersionConflictModalProps {
  isOpen: boolean;
  onKeepChanges: () => void;
  onLoadLatest: () => void;
}

/** Modal dialog prompting the user to resolve an optimistic revision conflict. */
export function VersionConflictModal({
  isOpen,
  onKeepChanges,
  onLoadLatest,
}: Readonly<VersionConflictModalProps>) {
  const { t } = useTranslation();

  if (!isOpen) return null;

  return (
    <div className="fixed inset-0 z-[60] flex items-center justify-center bg-[var(--color-backdrop)] p-4">
      <dialog
        open
        aria-modal="true"
        aria-labelledby="version-conflict-title"
        className="m-0 w-full max-w-md rounded-2xl border border-[var(--color-border)] bg-[var(--color-glass-popover)] p-5 text-left shadow-2xl backdrop-blur-2xl"
      >
        <h2
          id="version-conflict-title"
          className="text-base font-semibold text-[var(--color-text-primary)]"
        >
          {t("editor.revisionConflictTitle")}
        </h2>
        <p className="mt-2 text-sm leading-relaxed text-[var(--color-text-secondary)]">
          {t("editor.revisionConflictDescription")}
        </p>
        <div className="mt-5 flex justify-end gap-2">
          <button
            type="button"
            onClick={onKeepChanges}
            className="rounded-xl bg-[var(--color-surface-muted)] px-4 py-2 text-xs font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
          >
            {t("editor.keepMyChanges")}
          </button>
          <button
            type="button"
            onClick={onLoadLatest}
            className="rounded-xl bg-[var(--color-accent-blue)] px-4 py-2 text-xs font-semibold text-[var(--color-text-on-accent)] shadow-sm transition-all hover:brightness-110"
          >
            {t("editor.loadLatestVersion")}
          </button>
        </div>
      </dialog>
    </div>
  );
}
