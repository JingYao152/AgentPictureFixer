interface FullScreenLoaderProps {
  label?: string;
}

/** Full-viewport loading state shared by route guards and pages. */
export function FullScreenLoader({ label }: FullScreenLoaderProps) {
  return (
    <div className="flex min-h-screen w-screen items-center justify-center bg-[var(--color-canvas-bg)]">
      <div className="flex flex-col items-center gap-4">
        <div className="h-8 w-8 animate-spin rounded-full border-2 border-[var(--color-border)] border-t-[var(--color-accent-blue)]" />
        {label ? (
          <span className="text-sm font-medium tracking-wide text-[var(--color-text-secondary)]">
            {label}
          </span>
        ) : null}
      </div>
    </div>
  );
}
