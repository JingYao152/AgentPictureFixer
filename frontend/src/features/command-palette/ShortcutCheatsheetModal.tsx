import { Keyboard, X } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import {
  Fragment,
  type RefObject,
  memo,
  useCallback,
  useEffect,
  useId,
  useMemo,
  useRef,
} from "react";
import { useTranslation } from "react-i18next";
import { APPLE_SPRING, GlassIsland } from "../../components/ui/GlassIsland";
import { isMacPlatform } from "./commandTypes";
import {
  SHORTCUT_LEFT_COLUMN_GROUPS,
  SHORTCUT_RIGHT_COLUMN_GROUPS,
  STUDIO_SHORTCUT_GROUPS,
  type ShortcutCategoryId,
  formatShortcutKeycap,
} from "./shortcutCatalog";

export interface ShortcutCheatsheetModalProps {
  isOpen: boolean;
  onClose: () => void;
  onOpenCommandPalette?: () => void;
  /** Optional shared ref owned by the parent page so modal swaps preserve the original trigger focus. */
  returnFocusRef?: RefObject<HTMLElement | null>;
}

const KEYCAP_CLASS =
  "inline-flex min-w-[22px] items-center justify-center rounded-[6px] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-1.5 py-0.5 font-mono text-[11px] font-medium text-[var(--color-text-secondary)] shadow-[0_1px_0_var(--color-border)]";

function ShortcutCheatsheetModalComponent({
  isOpen,
  onClose,
  onOpenCommandPalette,
  returnFocusRef,
}: Readonly<ShortcutCheatsheetModalProps>) {
  const { t } = useTranslation();
  const prefersReducedMotion = useReducedMotion();
  const titleId = useId();
  const closeButtonRef = useRef<HTMLButtonElement>(null);
  const localPreviousFocusRef = useRef<HTMLElement | null>(null);
  const restoreFocusFrameRef = useRef<number | null>(null);
  const effectiveReturnFocusRef = returnFocusRef ?? localPreviousFocusRef;
  const isMac = useMemo(() => isMacPlatform(), []);

  const { leftColumnGroups, rightColumnGroups, commandPaletteKeycap } = useMemo(() => {
    const byId = new Map(STUDIO_SHORTCUT_GROUPS.map((group) => [group.id, group]));
    const pick = (ids: readonly ShortcutCategoryId[]) =>
      ids
        .map((id) => byId.get(id))
        .filter((group): group is (typeof STUDIO_SHORTCUT_GROUPS)[number] => Boolean(group))
        .map((group) => ({
          ...group,
          items: group.items.map((item) => ({
            ...item,
            formattedKeys: item.keys.map((token) => formatShortcutKeycap(token, isMac)),
          })),
        }));

    return {
      leftColumnGroups: pick(SHORTCUT_LEFT_COLUMN_GROUPS),
      rightColumnGroups: pick(SHORTCUT_RIGHT_COLUMN_GROUPS),
      commandPaletteKeycap: formatShortcutKeycap("⌘K", isMac),
    };
  }, [isMac]);

  useEffect(() => {
    return () => {
      if (restoreFocusFrameRef.current !== null) {
        cancelAnimationFrame(restoreFocusFrameRef.current);
        restoreFocusFrameRef.current = null;
      }
    };
  }, []);

  useEffect(() => {
    if (!isOpen) {
      if (!returnFocusRef) {
        localPreviousFocusRef.current = null;
      }
      return;
    }

    if (restoreFocusFrameRef.current !== null) {
      cancelAnimationFrame(restoreFocusFrameRef.current);
      restoreFocusFrameRef.current = null;
    }

    if (!effectiveReturnFocusRef.current) {
      const active = document.activeElement;
      if (active instanceof HTMLElement && !active.closest('dialog, [role="dialog"]')) {
        effectiveReturnFocusRef.current = active;
      }
    }

    const frame = requestAnimationFrame(() => {
      closeButtonRef.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [effectiveReturnFocusRef, isOpen, returnFocusRef]);

  const restoreFocus = useCallback(() => {
    const prev = effectiveReturnFocusRef.current;
    effectiveReturnFocusRef.current = null;
    if (restoreFocusFrameRef.current !== null) {
      cancelAnimationFrame(restoreFocusFrameRef.current);
      restoreFocusFrameRef.current = null;
    }
    if (prev?.isConnected) {
      restoreFocusFrameRef.current = requestAnimationFrame(() => {
        restoreFocusFrameRef.current = null;
        if (prev.isConnected) {
          prev.focus();
        }
      });
    }
  }, [effectiveReturnFocusRef]);

  const handleClose = useCallback(() => {
    onClose();
    restoreFocus();
  }, [onClose, restoreFocus]);

  const handleSwitchToCommandPalette = useCallback(() => {
    if (!onOpenCommandPalette) return;
    if (!returnFocusRef) {
      localPreviousFocusRef.current = null;
    }
    onOpenCommandPalette();
  }, [onOpenCommandPalette, returnFocusRef]);

  useEffect(() => {
    if (!isOpen) return;

    const handleWindowKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.keyCode === 229) {
        return;
      }

      const hasMod = event.metaKey || event.ctrlKey;
      if (
        onOpenCommandPalette &&
        hasMod &&
        !event.altKey &&
        !event.shiftKey &&
        event.key.toLowerCase() === "k"
      ) {
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
        handleSwitchToCommandPalette();
        return;
      }

      if (
        event.key === "Escape" ||
        (event.key === "?" && !event.metaKey && !event.ctrlKey && !event.altKey)
      ) {
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
        handleClose();
      }
    };

    window.addEventListener("keydown", handleWindowKeyDown, { capture: true });
    return () => window.removeEventListener("keydown", handleWindowKeyDown, { capture: true });
  }, [handleClose, handleSwitchToCommandPalette, isOpen, onOpenCommandPalette]);

  const renderColumn = (groups: typeof leftColumnGroups) => (
    <div className="space-y-5">
      {groups.map((group) => (
        <section key={group.id} className="space-y-2">
          <h3 className="px-2 text-[11px] font-semibold uppercase tracking-wider text-[var(--color-text-tertiary)]">
            {t(group.titleKey)}
          </h3>
          <ul className="space-y-1">
            {group.items.map((item) => (
              <li
                key={item.id}
                className="flex items-center justify-between gap-3 rounded-lg px-2 py-1 text-xs text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-subtle)]"
              >
                <span className="truncate text-[var(--color-text-primary)]">
                  {t(item.labelKey)}
                </span>
                <span className="flex shrink-0 items-center gap-1">
                  {item.formattedKeys.map((formattedKey, index) => (
                    <Fragment key={`${item.id}-${item.keys[index]}`}>
                      {index > 0 && item.separator && (
                        <span
                          aria-hidden="true"
                          className="text-[10px] text-[var(--color-text-tertiary)]"
                        >
                          {item.separator}
                        </span>
                      )}
                      <kbd className={KEYCAP_CLASS}>{formattedKey}</kbd>
                    </Fragment>
                  ))}
                </span>
              </li>
            ))}
          </ul>
        </section>
      ))}
    </div>
  );

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          key="shortcut-cheatsheet-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={prefersReducedMotion ? { duration: 0.05 } : { duration: 0.14 }}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              handleClose();
            }
          }}
          className="fixed inset-0 z-50 flex items-center justify-center bg-[var(--color-backdrop)] p-4"
        >
          <dialog
            open={isOpen}
            aria-modal={isOpen ? "true" : undefined}
            data-exiting={isOpen ? undefined : "true"}
            aria-labelledby={titleId}
            className="m-0 w-full max-w-[680px] border-0 bg-transparent p-0 text-inherit"
          >
            <GlassIsland
              surface="elevated"
              initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, y: 12, scale: 0.97 }}
              animate={prefersReducedMotion ? { opacity: 1 } : { opacity: 1, y: 0, scale: 1 }}
              exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, y: 8, scale: 0.98 }}
              transition={prefersReducedMotion ? { duration: 0.05 } : APPLE_SPRING}
              className="flex max-h-[82vh] w-full flex-col overflow-hidden p-0 will-change-transform"
            >
              {/* Header */}
              <div className="flex items-center justify-between border-b border-[var(--color-border)] px-5 py-3.5">
                <div className="flex items-center gap-2.5">
                  <span className="flex h-7 w-7 items-center justify-center rounded-lg border border-[var(--color-border-subtle)] bg-[var(--color-surface-muted)] text-[var(--color-text-secondary)]">
                    <Keyboard className="h-4 w-4" aria-hidden="true" />
                  </span>
                  <div>
                    <h2
                      id={titleId}
                      className="text-sm font-semibold text-[var(--color-text-primary)]"
                    >
                      {t("shortcutsModal.title")}
                    </h2>
                    <p className="text-[11px] text-[var(--color-text-tertiary)]">
                      {t("shortcutsModal.subtitle")}
                    </p>
                  </div>
                </div>
                <button
                  ref={closeButtonRef}
                  type="button"
                  onClick={handleClose}
                  aria-label={t("shortcutsModal.close")}
                  className="rounded-[var(--radius-control)] p-1.5 text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)]/60"
                >
                  <X className="h-4 w-4" aria-hidden="true" />
                </button>
              </div>

              {/* Balanced Two-Column Categorized Shortcuts Grid */}
              <div className="custom-scrollbar grid grid-cols-1 gap-6 overflow-y-auto px-5 py-4 sm:grid-cols-2">
                {renderColumn(leftColumnGroups)}
                {renderColumn(rightColumnGroups)}
              </div>

              {/* Footer */}
              <div className="flex flex-wrap items-center justify-between gap-3 border-t border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-5 py-2.5 text-[11px] text-[var(--color-text-tertiary)]">
                {onOpenCommandPalette ? (
                  <button
                    type="button"
                    onClick={handleSwitchToCommandPalette}
                    className="rounded-[var(--radius-control)] text-left text-[var(--color-text-secondary)] transition-colors hover:text-[var(--color-text-primary)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)]/60"
                  >
                    {t("shortcutsModal.footerCommandPalette", { shortcut: commandPaletteKeycap })}
                  </button>
                ) : (
                  <span>{t("shortcutsModal.footerTip")}</span>
                )}
                <span>{t("shortcutsModal.footerClose")}</span>
              </div>
            </GlassIsland>
          </dialog>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export const ShortcutCheatsheetModal = memo(ShortcutCheatsheetModalComponent);
export default ShortcutCheatsheetModal;
