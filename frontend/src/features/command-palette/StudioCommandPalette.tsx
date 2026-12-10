import { Check, Search } from "lucide-react";
import { AnimatePresence, motion, useReducedMotion } from "motion/react";
import type React from "react";
import { useCallback, useEffect, useId, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { APPLE_SPRING } from "../../components/ui/GlassIsland";
import {
  type CommandGroupId,
  type StudioCommandItem,
  filterCommands,
  formatShortcut,
  isMacPlatform,
} from "./commandTypes";

export interface StudioCommandPaletteProps {
  isOpen: boolean;
  commands: readonly StudioCommandItem[];
  onClose: () => void;
  /** Optional shared ref owned by the parent page so modal swaps preserve the original trigger focus. */
  returnFocusRef?: React.RefObject<HTMLElement | null>;
}

const GROUP_ORDER: readonly CommandGroupId[] = [
  "tools",
  "view",
  "edit",
  "presets",
  "agent",
  "preferences",
];

function findFirstEnabledIndex(items: readonly StudioCommandItem[]): number {
  return items.findIndex((item) => !item.disabled);
}

function findLastEnabledIndex(items: readonly StudioCommandItem[]): number {
  for (let i = items.length - 1; i >= 0; i--) {
    if (!items[i]?.disabled) return i;
  }
  return -1;
}

function findNextEnabledIndex(
  items: readonly StudioCommandItem[],
  currentIndex: number,
  delta: 1 | -1,
): number {
  if (items.length === 0) return -1;
  const start =
    currentIndex < 0 || currentIndex >= items.length
      ? delta === 1
        ? -1
        : items.length
      : currentIndex;
  for (let step = 1; step <= items.length; step++) {
    const candidate = (start + delta * step + items.length) % items.length;
    if (!items[candidate]?.disabled) {
      return candidate;
    }
  }
  return -1;
}

export function StudioCommandPalette({
  isOpen,
  commands,
  onClose,
  returnFocusRef,
}: Readonly<StudioCommandPaletteProps>) {
  const { t } = useTranslation();
  const prefersReducedMotion = useReducedMotion();
  const listboxId = useId();
  const inputRef = useRef<HTMLInputElement>(null);
  const optionRefs = useRef<Map<string, HTMLButtonElement>>(new Map());
  const localPreviousFocusRef = useRef<HTMLElement | null>(null);
  const restoreFocusFrameRef = useRef<number | null>(null);
  const effectiveReturnFocusRef = returnFocusRef ?? localPreviousFocusRef;

  const [query, setQuery] = useState("");
  const [activeId, setActiveId] = useState<string | null>(null);
  const isMac = useMemo(() => isMacPlatform(), []);

  const filtered = useMemo(() => filterCommands(commands, query), [commands, query]);

  const groupedSections = useMemo(() => {
    // When query is empty, group cleanly by canonical group order.
    if (query.trim().length === 0) {
      const ordered: Array<{
        group: CommandGroupId;
        label: string;
        items: StudioCommandItem[];
      }> = [];

      for (const group of GROUP_ORDER) {
        const matches = filtered.filter((item) => item.group === group);
        if (matches.length === 0) continue;
        ordered.push({
          group,
          label: matches[0].groupLabel,
          items: matches,
        });
      }
      return ordered;
    }

    // When searching, group in order of highest-scoring group appearance while
    // preserving relevance order within each group.
    const byGroup = new Map<CommandGroupId, { label: string; items: StudioCommandItem[] }>();
    for (const item of filtered) {
      const existing = byGroup.get(item.group);
      if (existing) {
        existing.items.push(item);
      } else {
        byGroup.set(item.group, { label: item.groupLabel, items: [item] });
      }
    }

    return Array.from(byGroup.entries()).map(([group, data]) => ({
      group,
      label: data.label,
      items: data.items,
    }));
  }, [filtered, query]);

  const orderedItems = useMemo(
    () => groupedSections.flatMap((section) => section.items),
    [groupedSections],
  );

  const activeIndex = useMemo(() => {
    if (!activeId) return -1;
    return orderedItems.findIndex((item) => item.id === activeId && !item.disabled);
  }, [activeId, orderedItems]);

  useEffect(() => {
    return () => {
      if (restoreFocusFrameRef.current !== null) {
        cancelAnimationFrame(restoreFocusFrameRef.current);
        restoreFocusFrameRef.current = null;
      }
    };
  }, []);

  // Capture focus when opening, reset search state, and clear stale ref on parent auto-close.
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
    setQuery("");
    const frame = requestAnimationFrame(() => {
      inputRef.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [effectiveReturnFocusRef, isOpen, returnFocusRef]);

  // Preserve current highlighted item across background re-renders; fall back to
  // the first enabled item only on open, query change, or when the item disappears/disables.
  const prevQueryRef = useRef(query);
  useEffect(() => {
    if (!isOpen) {
      setActiveId(null);
      return;
    }
    const queryChanged = prevQueryRef.current !== query;
    prevQueryRef.current = query;

    setActiveId((currentId) => {
      if (
        !queryChanged &&
        currentId &&
        orderedItems.some((item) => item.id === currentId && !item.disabled)
      ) {
        return currentId;
      }
      const firstIndex = findFirstEnabledIndex(orderedItems);
      return firstIndex >= 0 ? orderedItems[firstIndex].id : null;
    });
  }, [isOpen, orderedItems, query]);

  // Scroll highlighted option into view on keyboard navigation.
  useEffect(() => {
    if (!isOpen || !activeId) return;
    const el = optionRefs.current.get(activeId);
    if (el && typeof el.scrollIntoView === "function") {
      el.scrollIntoView({ block: "nearest" });
    }
  }, [isOpen, activeId]);

  const restoreFocusOnCancel = useCallback(() => {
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

  const handleCancelClose = useCallback(() => {
    onClose();
    restoreFocusOnCancel();
  }, [onClose, restoreFocusOnCancel]);

  // Window-level capture guard for Escape / ⌘K / Ctrl+K so canvas/global listeners never race.
  useEffect(() => {
    if (!isOpen) return;
    const handleWindowKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.repeat || event.isComposing || event.keyCode === 229) {
        return;
      }
      const hasMod = event.metaKey || event.ctrlKey;
      const lower = event.key.toLowerCase();
      if (event.key === "Escape" || (hasMod && !event.altKey && !event.shiftKey && lower === "k")) {
        event.preventDefault();
        event.stopPropagation();
        event.stopImmediatePropagation();
        handleCancelClose();
      }
    };
    window.addEventListener("keydown", handleWindowKeyDown, { capture: true });
    return () => window.removeEventListener("keydown", handleWindowKeyDown, { capture: true });
  }, [isOpen, handleCancelClose]);

  const handleExecute = useCallback(
    (item: StudioCommandItem) => {
      if (item.disabled) return;
      if (!returnFocusRef) {
        localPreviousFocusRef.current = null;
      }
      onClose();
      item.onSelect();
    },
    [onClose, returnFocusRef],
  );

  const handleDialogKeyDown = (event: React.KeyboardEvent<HTMLDivElement>) => {
    if (event.nativeEvent.isComposing || event.keyCode === 229) return;

    const hasMod = event.metaKey || event.ctrlKey;
    const lower = event.key.toLowerCase();

    if (hasMod && !event.altKey && !event.shiftKey && lower === "k") {
      event.preventDefault();
      event.stopPropagation();
      event.nativeEvent.stopPropagation();
      handleCancelClose();
      return;
    }

    if (event.key === "Escape") {
      event.preventDefault();
      event.stopPropagation();
      event.nativeEvent.stopPropagation();
      handleCancelClose();
      return;
    }

    if (event.key === "Tab") {
      event.preventDefault();
      inputRef.current?.focus();
      return;
    }

    if (event.key === "ArrowDown") {
      event.preventDefault();
      const nextIndex = findNextEnabledIndex(orderedItems, activeIndex, 1);
      setActiveId(nextIndex >= 0 ? orderedItems[nextIndex].id : null);
      return;
    }

    if (event.key === "ArrowUp") {
      event.preventDefault();
      const nextIndex = findNextEnabledIndex(orderedItems, activeIndex, -1);
      setActiveId(nextIndex >= 0 ? orderedItems[nextIndex].id : null);
      return;
    }

    if (event.key === "Home") {
      event.preventDefault();
      const firstIndex = findFirstEnabledIndex(orderedItems);
      setActiveId(firstIndex >= 0 ? orderedItems[firstIndex].id : null);
      return;
    }

    if (event.key === "End") {
      event.preventDefault();
      const lastIndex = findLastEnabledIndex(orderedItems);
      setActiveId(lastIndex >= 0 ? orderedItems[lastIndex].id : null);
      return;
    }

    if (event.key === "Enter") {
      event.preventDefault();
      event.stopPropagation();
      event.nativeEvent.stopPropagation();
      const target = activeIndex >= 0 ? orderedItems[activeIndex] : undefined;
      if (target && !target.disabled) {
        handleExecute(target);
      }
    }
  };

  const activeOptionId =
    activeIndex >= 0 && orderedItems[activeIndex] && !orderedItems[activeIndex].disabled
      ? `${listboxId}-option-${orderedItems[activeIndex].id}`
      : undefined;

  return (
    <AnimatePresence>
      {isOpen && (
        <motion.div
          key="studio-command-palette-backdrop"
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          exit={{ opacity: 0 }}
          transition={prefersReducedMotion ? { duration: 0.05 } : { duration: 0.14 }}
          onMouseDown={(event) => {
            if (event.target === event.currentTarget) {
              handleCancelClose();
            }
          }}
          className="fixed inset-0 z-50 flex items-start justify-center bg-[var(--color-backdrop)] px-4 pt-[14vh] backdrop-blur-sm"
        >
          <dialog
            open={isOpen}
            aria-modal={isOpen ? "true" : undefined}
            data-exiting={isOpen ? undefined : "true"}
            aria-label={t("commandPalette.dialogLabel")}
            className="m-0 w-full max-w-[540px] border-0 bg-transparent p-0 text-inherit"
          >
            <motion.div
              initial={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, y: -12, scale: 0.97 }}
              animate={prefersReducedMotion ? { opacity: 1 } : { opacity: 1, y: 0, scale: 1 }}
              exit={prefersReducedMotion ? { opacity: 0 } : { opacity: 0, y: -8, scale: 0.98 }}
              transition={prefersReducedMotion ? { duration: 0.05 } : APPLE_SPRING}
              onMouseDown={(event) => {
                if (event.target !== inputRef.current) {
                  event.preventDefault();
                }
              }}
              onKeyDown={handleDialogKeyDown}
              className="w-full overflow-hidden rounded-[var(--radius-island)] border border-[var(--color-glass-highlight)] bg-[var(--color-glass-elevated)] shadow-[var(--shadow-island)] backdrop-blur-2xl"
            >
              {/* Search Input */}
              <div className="flex items-center gap-2.5 border-b border-[var(--color-border)] px-3.5 py-2.5">
                <Search
                  className="h-4 w-4 shrink-0 text-[var(--color-text-tertiary)]"
                  aria-hidden="true"
                />
                <input
                  ref={inputRef}
                  type="text"
                  role="combobox"
                  aria-expanded="true"
                  aria-controls={listboxId}
                  aria-autocomplete="list"
                  aria-activedescendant={activeOptionId}
                  aria-label={t("commandPalette.searchLabel")}
                  value={query}
                  onChange={(event) => setQuery(event.target.value)}
                  placeholder={t("commandPalette.placeholder")}
                  className="w-full bg-transparent text-sm text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] outline-none"
                />
                <kbd className="hidden shrink-0 rounded-[6px] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-1.5 py-0.5 font-mono text-[10px] text-[var(--color-text-tertiary)] sm:inline-block">
                  ESC
                </kbd>
              </div>

              {/* Command List */}
              <div
                id={listboxId}
                // biome-ignore lint/a11y/useSemanticElements: Custom glass listbox pairs with combobox input
                role="listbox"
                tabIndex={-1}
                aria-label={t("commandPalette.listLabel")}
                className="max-h-[360px] overflow-y-auto p-1.5 custom-scrollbar"
              >
                {groupedSections.length === 0 ? (
                  <div className="px-4 py-8 text-center text-xs text-[var(--color-text-tertiary)]">
                    {t("commandPalette.empty")}
                  </div>
                ) : (
                  groupedSections.map((section) => {
                    const groupHeadingId = `${listboxId}-group-${section.group}`;
                    return (
                      <fieldset
                        key={section.group}
                        aria-labelledby={groupHeadingId}
                        className="m-0 mb-1 border-0 p-0 last:mb-0"
                      >
                        <div
                          id={groupHeadingId}
                          className="px-2.5 pb-1 pt-2 text-[10px] font-semibold uppercase tracking-wider text-[var(--color-text-tertiary)]"
                        >
                          {section.label}
                        </div>
                        <div className="flex flex-col gap-0.5">
                          {section.items.map((item) => {
                            const isHighlighted = !item.disabled && item.id === activeId;
                            const optionId = `${listboxId}-option-${item.id}`;
                            return (
                              <button
                                key={item.id}
                                ref={(el) => {
                                  if (el) optionRefs.current.set(item.id, el);
                                  else optionRefs.current.delete(item.id);
                                }}
                                id={optionId}
                                type="button"
                                // biome-ignore lint/a11y/useSemanticElements: Custom glass option pairs with custom listbox
                                role="option"
                                tabIndex={-1}
                                aria-selected={isHighlighted}
                                aria-disabled={item.disabled ? "true" : undefined}
                                disabled={item.disabled}
                                onMouseEnter={() => {
                                  if (!item.disabled) setActiveId(item.id);
                                }}
                                onClick={() => handleExecute(item)}
                                className={`flex w-full items-center justify-between gap-3 rounded-[var(--radius-control)] px-2.5 py-2 text-left text-xs transition-colors ${
                                  item.disabled
                                    ? "cursor-not-allowed opacity-40 text-[var(--color-text-tertiary)]"
                                    : isHighlighted
                                      ? "bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)]"
                                      : "text-[var(--color-text-primary)] hover:bg-[var(--color-surface-hover)]"
                                }`}
                              >
                                <span className="flex min-w-0 items-center gap-2.5">
                                  {item.icon && (
                                    <span
                                      className={`flex h-4 w-4 shrink-0 items-center justify-center ${
                                        isHighlighted
                                          ? "text-[var(--color-text-on-accent)]"
                                          : "text-[var(--color-text-secondary)]"
                                      }`}
                                      aria-hidden="true"
                                    >
                                      {item.icon}
                                    </span>
                                  )}
                                  <span className="min-w-0">
                                    <span className="block truncate font-medium">{item.label}</span>
                                    {item.description && (
                                      <span
                                        className={`block truncate text-[11px] ${
                                          isHighlighted
                                            ? "text-[var(--color-text-on-accent)]/80"
                                            : "text-[var(--color-text-tertiary)]"
                                        }`}
                                      >
                                        {item.description}
                                      </span>
                                    )}
                                  </span>
                                </span>

                                <span className="flex shrink-0 items-center gap-1.5">
                                  {item.active && (
                                    <Check className="h-3.5 w-3.5 shrink-0" aria-hidden="true" />
                                  )}
                                  {item.shortcut && (
                                    <kbd
                                      className={`rounded border px-1.5 py-0.5 font-mono text-[10px] ${
                                        isHighlighted
                                          ? "border-white/30 bg-white/15 text-[var(--color-text-on-accent)]"
                                          : "border-[var(--color-border)] bg-[var(--color-surface-subtle)] text-[var(--color-text-tertiary)]"
                                      }`}
                                    >
                                      {formatShortcut(item.shortcut, isMac)}
                                    </kbd>
                                  )}
                                </span>
                              </button>
                            );
                          })}
                        </div>
                      </fieldset>
                    );
                  })
                )}
              </div>

              {/* Footer Hints */}
              <div className="flex items-center justify-between border-t border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-3.5 py-1.5 text-[10px] text-[var(--color-text-tertiary)]">
                <span>{t("commandPalette.footerNavigate")}</span>
                <span>{t("commandPalette.footerExecute")}</span>
              </div>
            </motion.div>
          </dialog>
        </motion.div>
      )}
    </AnimatePresence>
  );
}

export default StudioCommandPalette;
