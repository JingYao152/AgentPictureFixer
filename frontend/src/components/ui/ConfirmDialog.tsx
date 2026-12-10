import { AnimatePresence, motion } from "motion/react";
import { useEffect } from "react";
import { GlassIsland } from "./GlassIsland";

export interface ConfirmDialogProps {
  isOpen: boolean;
  title: string;
  description: string;
  confirmLabel: string;
  cancelLabel: string;
  isPending?: boolean;
  isDestructive?: boolean;
  onConfirm: () => void;
  onCancel: () => void;
}

/** In-app confirmation dialog replacing browser `confirm`. */
export function ConfirmDialog({
  isOpen,
  title,
  description,
  confirmLabel,
  cancelLabel,
  isPending = false,
  isDestructive = false,
  onConfirm,
  onCancel,
}: ConfirmDialogProps) {
  useEffect(() => {
    if (!isOpen) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.key === "Escape" && !isPending) onCancel();
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isOpen, isPending, onCancel]);

  return (
    <AnimatePresence>
      {isOpen && (
        <div
          className="fixed inset-0 z-[70] flex items-center justify-center bg-[var(--color-backdrop)] p-4 backdrop-blur-md"
          onMouseDown={(event) => {
            if (event.target === event.currentTarget && !isPending) onCancel();
          }}
        >
          <dialog
            open
            aria-modal="true"
            aria-labelledby="confirm-dialog-title"
            className="m-0 w-[360px] max-w-[95vw] border-0 bg-transparent p-0 text-inherit"
          >
            <motion.div
              initial={{ opacity: 0, scale: 0.95, y: 12 }}
              animate={{ opacity: 1, scale: 1, y: 0 }}
            >
              <GlassIsland elevated className="flex flex-col gap-4 p-5 text-xs">
                <div>
                  <h2
                    id="confirm-dialog-title"
                    className="text-sm font-semibold text-[var(--color-text-primary)]"
                  >
                    {title}
                  </h2>
                  <p className="mt-2 text-xs leading-relaxed text-[var(--color-text-secondary)]">
                    {description}
                  </p>
                </div>
                <div className="flex justify-end gap-2 border-t border-[var(--color-border)] pt-3">
                  <button
                    type="button"
                    onClick={onCancel}
                    disabled={isPending}
                    className="rounded-[var(--radius-control)] px-3 py-1.5 font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] disabled:opacity-50"
                  >
                    {cancelLabel}
                  </button>
                  <button
                    type="button"
                    onClick={onConfirm}
                    disabled={isPending}
                    className={`rounded-[var(--radius-control)] px-3 py-1.5 font-semibold text-[var(--color-text-on-accent)] shadow-sm transition-all hover:brightness-110 disabled:opacity-50 ${
                      isDestructive
                        ? "bg-[var(--color-danger-text)]"
                        : "bg-[var(--color-accent-blue)]"
                    }`}
                  >
                    {confirmLabel}
                  </button>
                </div>
              </GlassIsland>
            </motion.div>
          </dialog>
        </div>
      )}
    </AnimatePresence>
  );
}

export default ConfirmDialog;
