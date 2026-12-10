import { clsx } from "clsx";
import type { ReactNode } from "react";
import { twMerge } from "tailwind-merge";

export type StatusPillTone = "neutral" | "info" | "success" | "warning" | "danger";

export interface StatusPillProps {
  tone?: StatusPillTone;
  icon?: ReactNode;
  children: ReactNode;
  className?: string;
  "data-testid"?: string;
}

const TONE_CLASSES: Record<StatusPillTone, string> = {
  neutral:
    "border border-[var(--color-border)] bg-[var(--color-surface-muted)] text-[var(--color-text-secondary)]",
  info: "border border-[var(--color-accent-blue)]/30 bg-[var(--color-accent-blue)]/15 text-[var(--color-accent-blue)]",
  success:
    "border border-[var(--color-success-border)] bg-[var(--color-success-surface)] text-[var(--color-success-text)]",
  warning:
    "border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] text-[var(--color-warning-text)]",
  danger:
    "border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] text-[var(--color-danger-text)]",
};

/** Compact semantic status badge mapped strictly to Apple HIG CSS tokens. */
export function StatusPill({
  tone = "neutral",
  icon,
  children,
  className,
  "data-testid": testId,
}: Readonly<StatusPillProps>) {
  return (
    <span
      data-testid={testId}
      className={twMerge(
        clsx(
          "inline-flex items-center gap-1 rounded-full px-2 py-0.5 text-[10px] font-medium whitespace-nowrap",
          TONE_CLASSES[tone],
          className,
        ),
      )}
    >
      {icon}
      {children}
    </span>
  );
}
