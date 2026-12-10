import { Check, ChevronDown } from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import type React from "react";
import { useEffect, useId, useRef, useState } from "react";
import { APPLE_SPRING } from "./GlassIsland";

export interface GlassSelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface GlassSelectProps {
  options: readonly GlassSelectOption[];
  value: string;
  onChange: (value: string) => void;
  ariaLabel: string;
  displayLabel?: string;
  disabled?: boolean;
  placement?: "top" | "bottom";
  align?: "left" | "center" | "right";
  className?: string;
  buttonClassName?: string;
  menuClassName?: string;
}

/** Custom Apple HIG glass dropdown selector with keyboard and ARIA support. */
export function GlassSelect({
  options,
  value,
  onChange,
  ariaLabel,
  displayLabel,
  disabled = false,
  placement = "bottom",
  align = "left",
  className,
  buttonClassName,
  menuClassName,
}: GlassSelectProps) {
  const [open, setOpen] = useState(false);
  const [activeIndex, setActiveIndex] = useState<number>(-1);
  const containerRef = useRef<HTMLDivElement>(null);
  const triggerRef = useRef<HTMLButtonElement>(null);
  const listboxId = useId();

  const enabledIndices = options
    .map((option, index) => (option.disabled ? -1 : index))
    .filter((index) => index >= 0);

  const selectedOption = options.find((option) => option.value === value);
  const triggerText = displayLabel ?? selectedOption?.label ?? value;

  useEffect(() => {
    if (!open) return;
    const handlePointerDown = (event: PointerEvent) => {
      if (containerRef.current && !containerRef.current.contains(event.target as Node)) {
        setOpen(false);
      }
    };
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        setOpen(false);
        triggerRef.current?.focus();
      }
    };
    window.addEventListener("pointerdown", handlePointerDown);
    window.addEventListener("keydown", handleKeyDown);
    return () => {
      window.removeEventListener("pointerdown", handlePointerDown);
      window.removeEventListener("keydown", handleKeyDown);
    };
  }, [open]);

  const openMenu = () => {
    if (disabled) return;
    const currentIndex = options.findIndex((option) => option.value === value && !option.disabled);
    setActiveIndex(currentIndex >= 0 ? currentIndex : (enabledIndices[0] ?? -1));
    setOpen(true);
  };

  const commitIndex = (index: number) => {
    const target = options[index];
    if (!target || target.disabled) return;
    onChange(target.value);
    setOpen(false);
    triggerRef.current?.focus();
  };

  const moveActive = (delta: 1 | -1) => {
    if (enabledIndices.length === 0) return;
    const currentPos = enabledIndices.indexOf(activeIndex);
    if (currentPos < 0) {
      setActiveIndex(delta === 1 ? enabledIndices[0] : enabledIndices[enabledIndices.length - 1]);
      return;
    }
    const nextPos = (currentPos + delta + enabledIndices.length) % enabledIndices.length;
    setActiveIndex(enabledIndices[nextPos]);
  };

  const handleKeyDown = (event: React.KeyboardEvent<HTMLButtonElement>) => {
    if (disabled) return;
    if (event.key === "ArrowDown") {
      event.preventDefault();
      if (!open) {
        openMenu();
      } else {
        moveActive(1);
      }
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      if (!open) {
        openMenu();
      } else {
        moveActive(-1);
      }
    } else if (event.key === "Home" && open && enabledIndices.length > 0) {
      event.preventDefault();
      setActiveIndex(enabledIndices[0]);
    } else if (event.key === "End" && open && enabledIndices.length > 0) {
      event.preventDefault();
      setActiveIndex(enabledIndices[enabledIndices.length - 1]);
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      if (!open) {
        openMenu();
      } else if (activeIndex >= 0) {
        commitIndex(activeIndex);
      }
    } else if (event.key === "Escape" && open) {
      event.preventDefault();
      event.stopPropagation();
      setOpen(false);
    }
  };

  const placementClass = placement === "top" ? "bottom-full mb-1.5" : "top-full mt-1.5";
  const alignClass =
    align === "right" ? "right-0" : align === "center" ? "left-1/2 -translate-x-1/2" : "left-0";

  return (
    <div ref={containerRef} className={`relative inline-flex ${className ?? ""}`}>
      <button
        ref={triggerRef}
        type="button"
        // biome-ignore lint/a11y/useSemanticElements: Custom Apple HIG glass dropdown intentionally replaces native <select>
        role="combobox"
        aria-label={ariaLabel}
        aria-expanded={open}
        aria-haspopup="listbox"
        aria-controls={listboxId}
        disabled={disabled}
        onClick={() => (open ? setOpen(false) : openMenu())}
        onKeyDown={handleKeyDown}
        className={`flex items-center justify-between gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2 py-1 text-xs font-medium text-[var(--color-text-primary)] outline-none transition-colors hover:bg-[var(--color-surface-hover)] focus-visible:border-[var(--color-accent-blue)] disabled:pointer-events-none disabled:opacity-40 ${buttonClassName ?? ""}`}
      >
        <span className="truncate">{triggerText}</span>
        <ChevronDown
          className={`h-3 w-3 shrink-0 text-[var(--color-text-tertiary)] transition-transform ${open ? "rotate-180" : ""}`}
        />
      </button>

      <AnimatePresence>
        {open && (
          <motion.div
            id={listboxId}
            // biome-ignore lint/a11y/useSemanticElements: Custom glass listbox pairs with combobox trigger
            role="listbox"
            aria-label={ariaLabel}
            initial={{ opacity: 0, y: placement === "top" ? 6 : -6, scale: 0.97 }}
            animate={{ opacity: 1, y: 0, scale: 1 }}
            exit={{ opacity: 0, y: placement === "top" ? 6 : -6, scale: 0.97 }}
            transition={APPLE_SPRING}
            className={`absolute ${placementClass} ${alignClass} z-50 min-w-[120px] max-h-60 overflow-y-auto rounded-[var(--radius-control)] border border-[var(--color-glass-highlight)] bg-[var(--color-glass-popover)] p-1 shadow-[var(--shadow-island)] backdrop-blur-2xl custom-scrollbar ${menuClassName ?? ""}`}
          >
            {options.map((option, index) => {
              const isSelected = option.value === value;
              const isHighlighted = index === activeIndex;
              return (
                <button
                  key={option.value}
                  type="button"
                  // biome-ignore lint/a11y/useSemanticElements: Custom glass option pairs with custom listbox
                  role="option"
                  aria-selected={isSelected}
                  disabled={option.disabled}
                  onMouseEnter={() => !option.disabled && setActiveIndex(index)}
                  onClick={() => commitIndex(index)}
                  className={`flex w-full items-center justify-between gap-2 rounded-[7px] px-2 py-1.5 text-left text-xs transition-colors disabled:pointer-events-none disabled:opacity-40 ${
                    isHighlighted || isSelected
                      ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)]"
                      : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
                  }`}
                >
                  <span className="truncate font-medium">{option.label}</span>
                  {isSelected && (
                    <Check className="h-3 w-3 shrink-0 text-[var(--color-accent-blue)]" />
                  )}
                </button>
              );
            })}
          </motion.div>
        )}
      </AnimatePresence>
    </div>
  );
}

export default GlassSelect;
