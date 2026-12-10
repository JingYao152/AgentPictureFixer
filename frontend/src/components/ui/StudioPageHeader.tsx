import { ArrowLeft } from "lucide-react";
import type { ReactNode } from "react";
import { Link } from "react-router";

export interface StudioPageHeaderProps {
  backTo?: string;
  backLabel: string;
  icon: ReactNode;
  title: string;
  rightSlot?: ReactNode;
}

/** Shared sticky translucent top header for full-page studio surfaces (/batch, /usage). */
export function StudioPageHeader({
  backTo = "/workspace",
  backLabel,
  icon,
  title,
  rightSlot,
}: Readonly<StudioPageHeaderProps>) {
  return (
    <header className="sticky top-0 z-30 flex h-16 items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-canvas-bg-translucent)] px-8 backdrop-blur-xl">
      <div className="flex items-center gap-4">
        <Link
          to={backTo}
          className="flex items-center gap-1.5 rounded-xl border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
        >
          <ArrowLeft className="h-3.5 w-3.5" />
          <span>{backLabel}</span>
        </Link>
        <div className="flex items-center gap-2">
          {icon}
          <h1 className="text-base font-semibold tracking-tight">{title}</h1>
        </div>
      </div>
      {rightSlot}
    </header>
  );
}
