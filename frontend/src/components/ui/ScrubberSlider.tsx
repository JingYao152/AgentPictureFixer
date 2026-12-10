import { clsx } from "clsx";
import type React from "react";
import { useCallback, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { twMerge } from "tailwind-merge";

export interface ScrubberSliderProps {
  label: string;
  value: number;
  min?: number;
  max?: number;
  step?: number;
  defaultValue?: number;
  unit?: string;
  className?: string;
  onChange: (value: number) => void;
  onCommit?: (value: number) => void;
}

export function ScrubberSlider({
  label,
  value,
  min = -1.0,
  max = 1.0,
  defaultValue = 0.0,
  unit = "",
  className,
  onChange,
  onCommit,
}: ScrubberSliderProps) {
  const { t } = useTranslation();
  const trackRef = useRef<HTMLDivElement>(null);
  const [isDragging, setIsDragging] = useState(false);

  const isBipolar = min < 0 && max > 0;
  const range = max - min;
  const clampedValue = Math.max(min, Math.min(max, value));
  const normalizedProgress = (clampedValue - min) / range;

  const calculateValueFromPointer = useCallback(
    (clientX: number, isShiftKey: boolean): number => {
      if (!trackRef.current) return clampedValue;
      const rect = trackRef.current.getBoundingClientRect();
      const rawProgress = (clientX - rect.left) / rect.width;
      const progress = Math.max(0, Math.min(1, rawProgress));

      let nextVal = min + progress * range;

      // Center snap around 0 for bipolar
      if (isBipolar && Math.abs(nextVal) < 0.025) {
        nextVal = 0.0;
      }

      // Micro-stepping when holding Shift
      const effectiveStep = isShiftKey ? 0.005 : 0.01;
      const stepped = Math.round(nextVal / effectiveStep) * effectiveStep;
      return Math.max(min, Math.min(max, Number(stepped.toFixed(3))));
    },
    [clampedValue, isBipolar, min, max, range],
  );

  const handlePointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    e.preventDefault();
    setIsDragging(true);
    e.currentTarget.setPointerCapture(e.pointerId);

    const nextVal = calculateValueFromPointer(e.clientX, e.shiftKey);
    onChange(nextVal);
  };

  const handlePointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDragging) return;
    const nextVal = calculateValueFromPointer(e.clientX, e.shiftKey);
    onChange(nextVal);
  };

  const handlePointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!isDragging) return;
    setIsDragging(false);
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // Ignore if pointer capture was already released
    }
    const nextVal = calculateValueFromPointer(e.clientX, e.shiftKey);
    onCommit?.(nextVal);
  };

  const handleDoubleClick = () => {
    onChange(defaultValue);
    onCommit?.(defaultValue);
  };

  // Compute fill style
  let fillLeft = "0%";
  let fillWidth = "0%";
  if (isBipolar) {
    const zeroProgress = (0 - min) / range; // 0.5
    if (clampedValue >= 0) {
      fillLeft = `${zeroProgress * 100}%`;
      fillWidth = `${(normalizedProgress - zeroProgress) * 100}%`;
    } else {
      fillLeft = `${normalizedProgress * 100}%`;
      fillWidth = `${(zeroProgress - normalizedProgress) * 100}%`;
    }
  } else {
    fillLeft = "0%";
    fillWidth = `${normalizedProgress * 100}%`;
  }

  const formatDisplayValue = (val: number): string => {
    const sign = isBipolar && val > 0 ? "+" : "";
    return `${sign}${val.toFixed(2)}${unit}`;
  };

  return (
    <div
      className={twMerge(clsx("flex flex-col gap-1.5 py-1 select-none text-xs group", className))}
    >
      <div className="flex justify-between items-center text-[var(--color-text-secondary)]">
        <span
          className="font-medium cursor-pointer hover:text-[var(--color-text-primary)] transition-colors"
          onDoubleClick={handleDoubleClick}
          title={t("scrubber.reset")}
        >
          {label}
        </span>
        <span
          className={clsx(
            "font-mono cursor-pointer transition-colors px-1 rounded hover:bg-[var(--color-surface-muted)]",
            Math.abs(clampedValue - defaultValue) > 0.001
              ? "text-[var(--color-accent-blue)] font-semibold"
              : "text-[var(--color-text-tertiary)]",
          )}
          onDoubleClick={handleDoubleClick}
          title={t("scrubber.reset")}
        >
          {formatDisplayValue(clampedValue)}
        </span>
      </div>

      <div
        ref={trackRef}
        onPointerDown={handlePointerDown}
        onPointerMove={handlePointerMove}
        onPointerUp={handlePointerUp}
        onPointerCancel={handlePointerUp}
        onDoubleClick={handleDoubleClick}
        className="relative h-5 w-full flex items-center cursor-ew-resize touch-none"
      >
        {/* Background Track */}
        <div className="absolute inset-x-0 h-1.5 rounded-full bg-[var(--color-surface-hover)] overflow-hidden">
          {/* Active Fill */}
          <div
            className="absolute top-0 bottom-0 bg-[var(--color-accent-blue)] rounded-full"
            style={{ left: fillLeft, width: fillWidth }}
          />
        </div>

        {/* Center mark for bipolar sliders */}
        {isBipolar && (
          <div className="absolute left-1/2 -translate-x-1/2 w-0.5 h-2.5 bg-[var(--color-border-strong)] rounded-full pointer-events-none" />
        )}

        {/* Thumb */}
        <div
          className={clsx(
            "absolute -translate-x-1/2 w-3.5 h-3.5 rounded-full bg-[var(--color-thumb)] shadow-md pointer-events-none",
            isDragging ? "scale-125 bg-[var(--color-thumb)]" : "group-hover:scale-110",
          )}
          style={{ left: `${normalizedProgress * 100}%` }}
        />
      </div>
    </div>
  );
}

export default ScrubberSlider;
