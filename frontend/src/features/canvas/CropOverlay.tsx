import { Layer, Rect } from "react-konva";
import type { ThemeColors } from "./useThemeColors";

export interface CropRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface CropOverlayProps {
  canvasWidth: number;
  canvasHeight: number;
  rect: CropRect | null;
  colors: ThemeColors;
}

const HANDLE_SIZE = 10;

/** Dimmed mask, selection border, and corner resize handles for the Crop tool. */
export function CropOverlay({ canvasWidth, canvasHeight, rect, colors }: CropOverlayProps) {
  if (!rect) return null;

  const { x, y, width, height } = rect;
  const shade = colors.overlay;
  const handles = [
    { name: "crop-handle-nw", x, y },
    { name: "crop-handle-ne", x: x + width, y },
    { name: "crop-handle-sw", x, y: y + height },
    { name: "crop-handle-se", x: x + width, y: y + height },
  ];

  return (
    <Layer id="crop-overlay">
      <Rect x={0} y={0} width={canvasWidth} height={y} fill={shade} listening={false} />
      <Rect
        x={0}
        y={y + height}
        width={canvasWidth}
        height={Math.max(0, canvasHeight - y - height)}
        fill={shade}
        listening={false}
      />
      <Rect x={0} y={y} width={x} height={height} fill={shade} listening={false} />
      <Rect
        x={x + width}
        y={y}
        width={Math.max(0, canvasWidth - x - width)}
        height={height}
        fill={shade}
        listening={false}
      />
      <Rect
        x={x}
        y={y}
        width={width}
        height={height}
        stroke={colors.selection}
        strokeWidth={1.5}
        dash={[6, 4]}
        listening={false}
        strokeScaleEnabled={false}
      />
      {handles.map((handle) => (
        <Rect
          key={handle.name}
          name={handle.name}
          x={handle.x - HANDLE_SIZE / 2}
          y={handle.y - HANDLE_SIZE / 2}
          width={HANDLE_SIZE}
          height={HANDLE_SIZE}
          fill={colors.selectionFill}
          stroke={colors.selection}
          strokeWidth={1.5}
          cornerRadius={2}
          strokeScaleEnabled={false}
        />
      ))}
    </Layer>
  );
}

export default CropOverlay;
