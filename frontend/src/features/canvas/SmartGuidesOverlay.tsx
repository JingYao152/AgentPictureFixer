import React, { useImperativeHandle, useMemo, useState } from "react";
import { Line } from "react-konva";
import { useResolvedTheme } from "../../stores/usePreferencesStore";
import { useViewportStore } from "../../stores/useViewportStore";
import { type SnapGuideLine, areSmartGuidesEqual } from "./smartGuides";
import { useThemeColors } from "./useThemeColors";

export interface SmartGuidesOverlayHandle {
  setGuides: (next: SnapGuideLine[]) => void;
  clear: () => void;
}

export interface SmartGuidesOverlayProps {
  /** Optional controlled guides list (used by standalone tests). */
  guides?: readonly SnapGuideLine[];
  /** Optional zoom override; defaults to live viewport zoom store value. */
  zoom?: number;
}

const EMPTY_GUIDES: SnapGuideLine[] = [];

export const SmartGuidesOverlay = React.memo(
  React.forwardRef<SmartGuidesOverlayHandle, SmartGuidesOverlayProps>(
    ({ guides: controlledGuides, zoom: zoomOverride }, ref) => {
      const [imperativeGuides, setImperativeGuides] = useState<SnapGuideLine[]>(EMPTY_GUIDES);
      const storeZoom = useViewportStore((state) => state.zoom);
      const themeColors = useThemeColors();
      const resolvedTheme = useResolvedTheme();

      useImperativeHandle(
        ref,
        () => ({
          setGuides: (next) => {
            setImperativeGuides((prev) => (areSmartGuidesEqual(prev, next) ? prev : next));
          },
          clear: () => {
            setImperativeGuides((prev) => (prev.length === 0 ? prev : EMPTY_GUIDES));
          },
        }),
        [],
      );

      const guides = controlledGuides ?? imperativeGuides;
      const safeZoom = Math.max(zoomOverride ?? storeZoom, 0.1);
      const strokeWidth = 1 / safeZoom;
      const dash = useMemo(() => [6 / safeZoom, 4 / safeZoom], [safeZoom]);
      const shadowColor =
        resolvedTheme === "dark" ? "rgba(0, 0, 0, 0.65)" : "rgba(255, 255, 255, 0.85)";
      const shadowBlur = 2 / safeZoom;

      if (guides.length === 0) return null;

      return (
        <>
          {guides.map((guide, index) => {
            const points =
              guide.orientation === "vertical"
                ? [guide.position, guide.start, guide.position, guide.end]
                : [guide.start, guide.position, guide.end, guide.position];

            return (
              <Line
                key={`${guide.orientation}-${index}`}
                points={points}
                stroke={themeColors.selection}
                strokeWidth={strokeWidth}
                dash={guide.kind === "artboard-center" ? undefined : dash}
                shadowColor={shadowColor}
                shadowBlur={shadowBlur}
                listening={false}
                perfectDrawEnabled={false}
              />
            );
          })}
        </>
      );
    },
  ),
);

SmartGuidesOverlay.displayName = "SmartGuidesOverlay";
export default SmartGuidesOverlay;
