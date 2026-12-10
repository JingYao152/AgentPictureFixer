import { clsx } from "clsx";
import { type HTMLMotionProps, motion } from "motion/react";
import type { ReactNode } from "react";
import { twMerge } from "tailwind-merge";

export interface GlassIslandProps extends HTMLMotionProps<"div"> {
  children: ReactNode;
  className?: string;
  elevated?: boolean;
  surface?: "default" | "elevated" | "popover";
}

export const APPLE_SPRING = {
  type: "spring" as const,
  stiffness: 380,
  damping: 32,
  mass: 0.8,
};

export function GlassIsland({
  children,
  className,
  elevated = false,
  surface,
  ...motionProps
}: GlassIslandProps) {
  const resolvedSurface = surface ?? (elevated ? "elevated" : "default");
  const surfaceClass =
    resolvedSurface === "popover"
      ? "bg-[var(--color-glass-popover)] border border-[var(--color-glass-highlight)] shadow-[var(--shadow-island)]"
      : resolvedSurface === "elevated"
        ? "bg-[var(--color-glass-elevated)] border border-[var(--color-glass-highlight)] shadow-[var(--shadow-island)]"
        : "bg-[var(--color-glass-surface)] border border-[var(--color-glass-border)] shadow-[var(--shadow-island)]";

  return (
    <motion.div
      transition={APPLE_SPRING}
      className={twMerge(
        clsx(
          "rounded-[var(--radius-island)] p-3 select-none backdrop-blur-2xl transition-colors duration-150",
          surfaceClass,
          className,
        ),
      )}
      {...motionProps}
    >
      {children}
    </motion.div>
  );
}

export default GlassIsland;
