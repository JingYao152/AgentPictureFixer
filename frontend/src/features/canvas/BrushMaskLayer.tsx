import Konva from "konva";
import {
  forwardRef,
  useCallback,
  useEffect,
  useImperativeHandle,
  useLayoutEffect,
  useMemo,
  useRef,
  useState,
} from "react";
import { Image as KonvaImage, Layer, Line } from "react-konva";
import type { Transform2D } from "../../api/generated/types.gen";
import { useThemeColors } from "./useThemeColors";

export interface MaskStroke {
  id: number;
  tool: "brush" | "eraser";
  points: number[];
  size: number;
}

export interface BrushMaskHandle {
  clear: () => void;
  invert: () => void;
  undoStroke: () => boolean;
  redoStroke: () => boolean;
  toDataURL: () => string | null;
}

export interface BrushLocalHistory {
  hasStrokes: boolean;
  canUndo: boolean;
  canRedo: boolean;
}

export interface BrushMaskLayerProps {
  enabled: boolean;
  canvasWidth: number;
  canvasHeight: number;
  brushSize?: number;
  isErasing?: boolean;
  baseMaskUrl?: string | null;
  hoverPreviewCanvas?: HTMLCanvasElement | null;
  hoverPreviewRevision?: number;
  hoverPreviewWidth?: number;
  hoverPreviewHeight?: number;
  hoverPreviewTransform?: Transform2D;
  onHoverPoint?: (point: { x: number; y: number }) => void;
  onHoverLeave?: () => void;
  onPointClick?: (point: { x: number; y: number }) => void;
  onStrokeComplete?: (strokes: MaskStroke[]) => void;
  onHistoryChange?: (history: BrushLocalHistory) => void;
}

/** Parse a CSS hex or rgb() string into an RGB triplet for pixel-level tinting. */
export function parseTintRgb(color: string): [number, number, number] {
  const trimmed = color.trim();
  if (trimmed.startsWith("#")) {
    const hex = trimmed.slice(1);
    if (hex.length === 3) {
      return [
        Number.parseInt(hex[0] + hex[0], 16) || 0,
        Number.parseInt(hex[1] + hex[1], 16) || 0,
        Number.parseInt(hex[2] + hex[2], 16) || 0,
      ];
    }
    if (hex.length >= 6) {
      return [
        Number.parseInt(hex.slice(0, 2), 16) || 0,
        Number.parseInt(hex.slice(2, 4), 16) || 0,
        Number.parseInt(hex.slice(4, 6), 16) || 0,
      ];
    }
  }
  const rgbMatch = trimmed.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
  if (rgbMatch) {
    return [Number(rgbMatch[1]), Number(rgbMatch[2]), Number(rgbMatch[3])];
  }
  return [59, 130, 246];
}

export interface RasterizeMaskParams {
  maskCanvas: HTMLCanvasElement;
  canvasWidth: number;
  canvasHeight: number;
  baseMaskImage: CanvasImageSource | null;
  strokes: MaskStroke[];
  inverted: boolean;
  tintColor: string;
}

/**
 * Composite baseMaskImage + paint/erase strokes onto the offscreen mask canvas,
 * and apply alpha inversion (255 - alpha) only after full compositing when
 * `inverted` is true.
 */
export function rasterizeMaskCanvas({
  maskCanvas,
  canvasWidth,
  canvasHeight,
  baseMaskImage,
  strokes,
  inverted,
  tintColor,
}: RasterizeMaskParams): void {
  if (maskCanvas.width !== canvasWidth) maskCanvas.width = canvasWidth;
  if (maskCanvas.height !== canvasHeight) maskCanvas.height = canvasHeight;
  const ctx = maskCanvas.getContext("2d");
  if (!ctx) return;

  ctx.globalCompositeOperation = "source-over";
  ctx.clearRect(0, 0, canvasWidth, canvasHeight);

  if (baseMaskImage) {
    ctx.drawImage(baseMaskImage, 0, 0, canvasWidth, canvasHeight);
    ctx.globalCompositeOperation = "source-in";
    ctx.fillStyle = tintColor;
    ctx.fillRect(0, 0, canvasWidth, canvasHeight);
    ctx.globalCompositeOperation = "source-over";
  }

  for (const stroke of strokes) {
    const erase = stroke.tool === "eraser";
    ctx.globalCompositeOperation = erase ? "destination-out" : "source-over";
    ctx.strokeStyle = tintColor;
    ctx.fillStyle = tintColor;
    ctx.lineWidth = stroke.size;
    ctx.lineCap = "round";
    ctx.lineJoin = "round";

    if (stroke.points.length <= 2) {
      ctx.beginPath();
      ctx.arc(stroke.points[0] ?? 0, stroke.points[1] ?? 0, stroke.size / 2, 0, Math.PI * 2);
      ctx.fill();
    } else {
      ctx.beginPath();
      ctx.moveTo(stroke.points[0] ?? 0, stroke.points[1] ?? 0);
      for (let index = 2; index < stroke.points.length; index += 2) {
        ctx.lineTo(stroke.points[index] ?? 0, stroke.points[index + 1] ?? 0);
      }
      ctx.stroke();
    }
  }

  ctx.globalCompositeOperation = "source-over";

  if (inverted && canvasWidth > 0 && canvasHeight > 0) {
    const imageData = ctx.getImageData(0, 0, canvasWidth, canvasHeight);
    const data = imageData.data;
    const [r, g, b] = parseTintRgb(tintColor);
    for (let i = 0; i < data.length; i += 4) {
      const invertedAlpha = 255 - data[i + 3];
      data[i + 3] = invertedAlpha;
      if (invertedAlpha > 0) {
        data[i] = r;
        data[i + 1] = g;
        data[i + 2] = b;
      } else {
        data[i] = 0;
        data[i + 1] = 0;
        data[i + 2] = 0;
      }
    }
    ctx.putImageData(imageData, 0, 0);
  }
}

export const BrushMaskLayer = forwardRef<BrushMaskHandle, BrushMaskLayerProps>(
  (
    {
      enabled,
      canvasWidth,
      canvasHeight,
      brushSize = 28,
      isErasing = false,
      baseMaskUrl = null,
      hoverPreviewCanvas = null,
      hoverPreviewRevision = 0,
      hoverPreviewWidth,
      hoverPreviewHeight,
      hoverPreviewTransform,
      onHoverPoint,
      onHoverLeave,
      onPointClick,
      onStrokeComplete,
      onHistoryChange,
    },
    ref,
  ) => {
    const themeColors = useThemeColors();
    const [strokes, setStrokes] = useState<MaskStroke[]>([]);
    const [undone, setUndone] = useState<MaskStroke[]>([]);
    const [inverted, setInverted] = useState(false);
    const [baseMaskImage, setBaseMaskImage] = useState<HTMLImageElement | null>(null);
    const isDrawing = useRef(false);
    const startPos = useRef<{ x: number; y: number } | null>(null);
    const strokesRef = useRef<MaskStroke[]>([]);
    const nextStrokeId = useRef(0);
    const layerRef = useRef<Konva.Layer>(null);
    const hoverImageRef = useRef<Konva.Image>(null);
    const maskCanvas = useMemo(() => document.createElement("canvas"), []);

    // SAM hover preview renders into a reused offscreen canvas; nudge Konva to redraw on pixel changes.
    useLayoutEffect(() => {
      if (!hoverPreviewCanvas || hoverPreviewRevision === 0) return;
      hoverImageRef.current?.getLayer()?.batchDraw();
    }, [hoverPreviewCanvas, hoverPreviewRevision]);

    // Clear uncommitted brush drafts when exiting brush mode.
    useEffect(() => {
      if (enabled) return;
      isDrawing.current = false;
      startPos.current = null;
      strokesRef.current = [];
      setStrokes([]);
      setUndone([]);
      setInverted(false);
    }, [enabled]);

    // Load the committed SAM2 mask from cache-friendly /api/assets/{id} URL.
    useEffect(() => {
      if (!baseMaskUrl) {
        setBaseMaskImage(null);
        return;
      }
      let cancelled = false;
      const element = new Image();
      element.crossOrigin = "anonymous";
      element.onload = () => {
        if (!cancelled) {
          setBaseMaskImage(element);
        }
      };
      element.onerror = () => {
        if (!cancelled) {
          setBaseMaskImage(null);
        }
      };
      element.src = baseMaskUrl;
      return () => {
        cancelled = true;
        element.onload = null;
        element.onerror = null;
      };
    }, [baseMaskUrl]);

    // Rasterize baseMaskImage + accumulated strokes into the offscreen canvas.
    useEffect(() => {
      rasterizeMaskCanvas({
        maskCanvas,
        canvasWidth,
        canvasHeight,
        baseMaskImage,
        strokes,
        inverted,
        tintColor: themeColors.selection,
      });
      layerRef.current?.batchDraw();
    }, [
      baseMaskImage,
      strokes,
      inverted,
      canvasWidth,
      canvasHeight,
      maskCanvas,
      themeColors.selection,
    ]);

    useEffect(() => {
      onHistoryChange?.({
        hasStrokes: strokes.length > 0 || inverted,
        canUndo: strokes.length > 0,
        canRedo: undone.length > 0,
      });
    }, [strokes.length, undone.length, inverted, onHistoryChange]);

    // Animate the dashed outline to read as marching ants only when active with brush strokes.
    const hasBrushStroke = strokes.some((s) => s.tool === "brush");
    useEffect(() => {
      if (!enabled || !hasBrushStroke) return;
      const layer = layerRef.current;
      if (!layer) return;
      const animation = new Konva.Animation((frame) => {
        const offset = -(((frame?.time ?? 0) / 40) % 12);
        for (const node of layer.find(".marching-ants")) {
          if (node instanceof Konva.Line) node.dashOffset(offset);
        }
      }, layer);
      animation.start();
      return () => {
        animation.stop();
      };
    }, [enabled, hasBrushStroke]);

    useEffect(() => {
      if (!enabled) return;
      const handleWindowPointerEnd = () => {
        if (!isDrawing.current) return;
        isDrawing.current = false;
        startPos.current = null;
        onStrokeComplete?.(strokesRef.current);
      };
      window.addEventListener("mouseup", handleWindowPointerEnd);
      window.addEventListener("touchend", handleWindowPointerEnd);
      return () => {
        window.removeEventListener("mouseup", handleWindowPointerEnd);
        window.removeEventListener("touchend", handleWindowPointerEnd);
      };
    }, [enabled, onStrokeComplete]);

    const handleMouseDown = useCallback(
      (e: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => {
        if (!enabled) return;
        const stage = e.target.getStage();
        const pos = stage?.getRelativePointerPosition();
        if (!pos) return;

        isDrawing.current = true;
        startPos.current = { x: pos.x, y: pos.y };
        setUndone([]);
        const nextStroke: MaskStroke = {
          id: nextStrokeId.current++,
          tool: isErasing ? "eraser" : "brush",
          points: [pos.x, pos.y],
          size: brushSize,
        };
        const nextStrokes = [...strokesRef.current, nextStroke];
        strokesRef.current = nextStrokes;
        setStrokes(nextStrokes);
      },
      [enabled, brushSize, isErasing],
    );

    const handleMouseMove = useCallback(
      (e: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => {
        if (!enabled) return;
        const stage = e.target.getStage();
        const pos = stage?.getRelativePointerPosition();
        if (!pos) return;
        if (!isDrawing.current) {
          onHoverPoint?.({ x: pos.x, y: pos.y });
          return;
        }

        const prev = strokesRef.current;
        if (prev.length === 0) return;
        const last = prev[prev.length - 1];
        if (!last) return;
        const nextStrokes = [
          ...prev.slice(0, -1),
          { ...last, points: [...last.points, pos.x, pos.y] },
        ];
        strokesRef.current = nextStrokes;
        setStrokes(nextStrokes);
      },
      [enabled, onHoverPoint],
    );

    const handleMouseUp = useCallback(
      (e: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => {
        if (!enabled || !isDrawing.current) return;
        isDrawing.current = false;

        const stage = e.target.getStage();
        const pos = stage?.getRelativePointerPosition();
        let completedStrokes = strokesRef.current;
        if (startPos.current && pos) {
          const stageScale = Math.abs(stage?.scaleX() ?? 1) || 1;
          const dx = Math.abs(pos.x - startPos.current.x) * stageScale;
          const dy = Math.abs(pos.y - startPos.current.y) * stageScale;
          if (dx < 4 && dy < 4) {
            // A tap is a point-click refinement, not a painted dot.
            completedStrokes = strokesRef.current.slice(0, -1);
            strokesRef.current = completedStrokes;
            setStrokes(completedStrokes);
            onPointClick?.(startPos.current);
          }
        }
        startPos.current = null;
        onStrokeComplete?.(completedStrokes);
      },
      [enabled, onPointClick, onStrokeComplete],
    );

    useImperativeHandle(
      ref,
      () => ({
        clear: () => {
          strokesRef.current = [];
          setStrokes([]);
          setUndone([]);
          setInverted(false);
        },
        invert: () => setInverted((value) => !value),
        undoStroke: () => {
          const last = strokesRef.current[strokesRef.current.length - 1];
          if (!last) return false;
          const next = strokesRef.current.slice(0, -1);
          strokesRef.current = next;
          setStrokes(next);
          setUndone((prev) => [...prev, last]);
          return true;
        },
        redoStroke: () => {
          const last = undone[undone.length - 1];
          if (!last) return false;
          setUndone((prev) => prev.slice(0, -1));
          const next = [...strokesRef.current, last];
          strokesRef.current = next;
          setStrokes(next);
          return true;
        },
        toDataURL: () => maskCanvas.toDataURL("image/png"),
      }),
      [maskCanvas, undone],
    );

    return (
      <Layer
        ref={layerRef}
        id="mask-drawing-layer"
        visible={enabled}
        listening={enabled}
        onMouseDown={handleMouseDown}
        onTouchStart={handleMouseDown}
        onMouseMove={handleMouseMove}
        onTouchMove={handleMouseMove}
        onMouseUp={handleMouseUp}
        onTouchEnd={handleMouseUp}
        onMouseLeave={onHoverLeave}
      >
        {hoverPreviewCanvas && (
          <KonvaImage
            ref={hoverImageRef}
            image={hoverPreviewCanvas}
            x={hoverPreviewTransform?.x ?? 0}
            y={hoverPreviewTransform?.y ?? 0}
            width={hoverPreviewWidth ?? canvasWidth}
            height={hoverPreviewHeight ?? canvasHeight}
            scaleX={
              (hoverPreviewTransform?.scale_x ?? 1) * (hoverPreviewTransform?.flip_x ? -1 : 1)
            }
            scaleY={
              (hoverPreviewTransform?.scale_y ?? 1) * (hoverPreviewTransform?.flip_y ? -1 : 1)
            }
            rotation={hoverPreviewTransform?.rotation ?? 0}
            opacity={0.85}
            listening={false}
          />
        )}
        <KonvaImage
          image={maskCanvas}
          x={0}
          y={0}
          width={canvasWidth}
          height={canvasHeight}
          opacity={0.45}
          listening={false}
        />
        {strokes.map((stroke) =>
          stroke.tool === "brush" ? (
            <Line
              key={`marching-ants-${stroke.id}`}
              name="marching-ants"
              points={stroke.points}
              stroke="#FFFFFF"
              strokeWidth={1.5}
              dash={[6, 6]}
              lineCap="round"
              lineJoin="round"
              opacity={0.9}
              listening={false}
            />
          ) : null,
        )}
      </Layer>
    );
  },
);

BrushMaskLayer.displayName = "BrushMaskLayer";
export default BrushMaskLayer;
