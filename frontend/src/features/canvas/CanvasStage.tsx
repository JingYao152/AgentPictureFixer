import type { TFunction } from "i18next";
import type Konva from "konva";
import { Loader2 } from "lucide-react";
import type React from "react";
import { useCallback, useEffect, useRef, useState } from "react";
import { createPortal } from "react-dom";
import { useTranslation } from "react-i18next";
import { Group, Layer, Rect, Stage } from "react-konva";
import type { CropBox } from "../../api/generated/types.gen";
import { MAX_ZOOM, MIN_ZOOM, useViewportStore } from "../../stores/useViewportStore";
import { formatToolTitle } from "../agent-bar/formatPlanStep";
import { CropOverlay, type CropRect } from "./CropOverlay";
import { clamp, constrainRectToRatio, ratioRect } from "./cropGeometry";
import { useThemeColors } from "./useThemeColors";

export interface AiProcessingMeta {
  toolName: string;
  status: "queued" | "running";
  progress?: number | null;
  scope?: "canvas" | "selection" | "layer";
}

function resolveHudToolLabel(toolName: string, t: TFunction): string {
  switch (toolName) {
    case "ocr":
      return t("agentBar.task.ocr");
    case "segment":
      return t("agentBar.task.segment");
    case "inpaint":
      return t("agentBar.task.inpaint");
    default: {
      const title = formatToolTitle(toolName, undefined, t);
      return title === t("planReview.stepFallback") ? t("canvas.aiProcessing") : title;
    }
  }
}

export interface SplitArtboardRegion {
  clipX: number;
  clipWidth: number;
  width: number;
  height: number;
}

export interface CanvasStageProps {
  canvasWidth: number;
  canvasHeight: number;
  children?: React.ReactNode;
  overlay?: React.ReactNode;
  showArtboard?: boolean;
  isAiProcessing?: boolean;
  aiProcessingMeta?: AiProcessingMeta | null;
  isComparingBeforeTurn?: boolean;
  splitArtboards?: { left: SplitArtboardRegion; right: SplitArtboardRegion } | null;
  cropBarContainer?: HTMLElement | null;
  pendingSegmentPoint?: { x: number; y: number } | null;
  onDropImage?: (file: File) => void;
  onStageClick?: (e: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => void;
  onCropCommit?: (box: CropBox) => void;
}

type CropDragMode = "draw" | "move" | "resize-nw" | "resize-ne" | "resize-sw" | "resize-se";

interface SampledColor {
  hex: string;
  r: number;
  g: number;
  b: number;
  x: number;
  y: number;
}

const CROP_RATIOS: { label: string; value: number | null }[] = [
  { label: "", value: null },
  { label: "1:1", value: 1 },
  { label: "4:5", value: 4 / 5 },
  { label: "9:16", value: 9 / 16 },
  { label: "16:9", value: 16 / 9 },
];

const normalizeRect = (x1: number, y1: number, x2: number, y2: number): CropRect => ({
  x: Math.min(x1, x2),
  y: Math.min(y1, y2),
  width: Math.abs(x2 - x1),
  height: Math.abs(y2 - y1),
});

const toHex = (r: number, g: number, b: number): string =>
  `#${[r, g, b]
    .map((v) => v.toString(16).padStart(2, "0"))
    .join("")
    .toUpperCase()}`;

function isEditableSpaceTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement
  ) {
    return true;
  }
  if (target.isContentEditable) return true;
  return Boolean(target.closest('[contenteditable="true"]'));
}

function hasOpenModalDialog(): boolean {
  return Boolean(
    document.querySelector(
      'dialog[open]:not([data-exiting="true"]), [role="dialog"]:not([data-exiting="true"])',
    ),
  );
}

function hasOpenAriaModalDialog(): boolean {
  return Boolean(
    document.querySelector(
      'dialog[open][aria-modal="true"]:not([data-exiting="true"]), [role="dialog"][aria-modal="true"]:not([data-exiting="true"])',
    ),
  );
}

export function CanvasStage({
  canvasWidth,
  canvasHeight,
  children,
  overlay,
  showArtboard = false,
  isAiProcessing = false,
  aiProcessingMeta = null,
  isComparingBeforeTurn = false,
  splitArtboards = null,
  cropBarContainer = null,
  pendingSegmentPoint = null,
  onDropImage,
  onStageClick,
  onCropCommit,
}: CanvasStageProps) {
  const { t } = useTranslation();
  const containerRef = useRef<HTMLDivElement>(null);
  const stageRef = useRef<Konva.Stage>(null);
  const brushCursorRef = useRef<HTMLDivElement>(null);

  const [containerSize, setContainerSize] = useState({
    width: window.innerWidth,
    height: window.innerHeight,
  });
  const [isDragOver, setIsDragOver] = useState(false);
  const [isPanningStage, setIsPanningStage] = useState(false);

  const zoom = useViewportStore((state) => state.zoom);
  const pan = useViewportStore((state) => state.pan);
  const setPan = useViewportStore((state) => state.setPan);
  const setViewport = useViewportStore((state) => state.setViewport);
  const zoomToFit = useViewportStore((state) => state.zoomToFit);
  const activeTool = useViewportStore((state) => state.activeTool);
  const brushSize = useViewportStore((state) => state.brushSize);
  const brushMode = useViewportStore((state) => state.brushMode);
  const isSpacePressed = useViewportStore((state) => state.isSpacePressed);
  const setIsSpacePressed = useViewportStore((state) => state.setIsSpacePressed);
  const setSelectedLayerId = useViewportStore((state) => state.setSelectedLayerId);
  const themeColors = useThemeColors();

  useEffect(() => {
    const container = containerRef.current;
    if (!container) return;

    const resize = () => {
      const width = container.clientWidth;
      const height = container.clientHeight;
      if (!width || !height) return;
      setContainerSize({ width, height });
      useViewportStore.getState().setWorkspaceSize(width, height);
      zoomToFit(canvasWidth, canvasHeight, width, height);
    };
    const observer = new ResizeObserver(resize);
    observer.observe(container);
    resize();
    return () => {
      observer.disconnect();
      useViewportStore.setState({ workspaceSize: null });
    };
  }, [canvasWidth, canvasHeight, zoomToFit]);

  // Spacebar hotkey listener for hand tool toggle
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (e.code !== "Space") return;
      if (e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
      if (isEditableSpaceTarget(e.target) || hasOpenModalDialog()) return;
      e.preventDefault();
      if (!useViewportStore.getState().isSpacePressed) {
        setIsSpacePressed(true);
      }
    };

    const handleKeyUp = (e: KeyboardEvent) => {
      if (e.code === "Space") {
        setIsSpacePressed(false);
      }
    };

    const handleBlur = () => {
      setIsSpacePressed(false);
    };

    const handleVisibilityChange = () => {
      if (document.hidden) {
        setIsSpacePressed(false);
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    window.addEventListener("keyup", handleKeyUp);
    window.addEventListener("blur", handleBlur);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      window.removeEventListener("keydown", handleKeyDown);
      window.removeEventListener("keyup", handleKeyUp);
      window.removeEventListener("blur", handleBlur);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
      setIsSpacePressed(false);
    };
  }, [setIsSpacePressed]);

  // Cursor centered wheel zoom (reads latest zoom imperatively and writes atomically)
  const handleWheel = useCallback(
    (e: Konva.KonvaEventObject<WheelEvent>) => {
      if (hasOpenAriaModalDialog() || e.evt.deltaY === 0) return;
      e.evt.preventDefault();
      const stage = stageRef.current;
      if (!stage) return;

      const oldZoom = useViewportStore.getState().zoom;
      const pointer = stage.getPointerPosition();
      if (!pointer) return;

      const mousePointTo = {
        x: (pointer.x - stage.x()) / oldZoom,
        y: (pointer.y - stage.y()) / oldZoom,
      };

      // Smooth bounded exponential scaling for trackpad pinch (ctrlKey) and mouse wheel
      const clampedDeltaY = clamp(e.evt.deltaY, -120, 120);
      const sensitivity = e.evt.ctrlKey ? 0.008 : 0.0022;
      const nextZoom = oldZoom * Math.exp(-clampedDeltaY * sensitivity);

      const clampedZoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(nextZoom.toFixed(4))));

      const newPan = {
        x: Number((pointer.x - mousePointTo.x * clampedZoom).toFixed(2)),
        y: Number((pointer.y - mousePointTo.y * clampedZoom).toFixed(2)),
      };

      setViewport(clampedZoom, newPan);
    },
    [setViewport],
  );

  // Infinite-canvas pan: empty-space drag pans in select/hand/space modes,
  // while dragging a child layer in select mode moves that layer instead.
  const isDraggable = activeTool === "hand" || activeTool === "select" || isSpacePressed;

  const handleStageDragStart = useCallback((e: Konva.KonvaEventObject<DragEvent>) => {
    if (e.target === stageRef.current) {
      setIsPanningStage(true);
    }
  }, []);

  const syncStagePan = useCallback(
    (e: Konva.KonvaEventObject<DragEvent>) => {
      if (e.target === stageRef.current) {
        setPan({
          x: Math.round(e.target.x()),
          y: Math.round(e.target.y()),
        });
      }
    },
    [setPan],
  );

  const handleStageDragEnd = useCallback(
    (e: Konva.KonvaEventObject<DragEvent>) => {
      if (e.target === stageRef.current) {
        setIsPanningStage(false);
        setPan({
          x: Math.round(e.target.x()),
          y: Math.round(e.target.y()),
        });
      }
    },
    [setPan],
  );

  // Crop tool state
  const [cropRect, setCropRect] = useState<CropRect | null>(null);
  const [cropRatio, setCropRatio] = useState<number | null>(null);
  const cropDragRef = useRef<{
    mode: CropDragMode;
    startX: number;
    startY: number;
    rect: CropRect | null;
  } | null>(null);

  // Color sampler state
  const [sample, setSample] = useState<SampledColor | null>(null);
  const [isCopied, setIsCopied] = useState(false);

  const getDocPointer = useCallback(() => {
    const stage = stageRef.current;
    return stage ? stage.getRelativePointerPosition() : null;
  }, []);

  const handleCropPointerDown = useCallback(
    (e: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => {
      const pointer = getDocPointer();
      if (!pointer) return;
      const px = clamp(pointer.x, 0, canvasWidth);
      const py = clamp(pointer.y, 0, canvasHeight);
      const targetName = e.target.name();
      const scale = stageRef.current?.scaleX() ?? 1;
      const handleTolerance = 8 / scale;

      const cornerHit = cropRect
        ? (
            [
              ["nw", cropRect.x, cropRect.y],
              ["ne", cropRect.x + cropRect.width, cropRect.y],
              ["sw", cropRect.x, cropRect.y + cropRect.height],
              ["se", cropRect.x + cropRect.width, cropRect.y + cropRect.height],
            ] as const
          ).find(
            ([, cx, cy]) =>
              Math.abs(px - cx) <= handleTolerance && Math.abs(py - cy) <= handleTolerance,
          )
        : undefined;

      if (cornerHit) {
        cropDragRef.current = {
          mode: `resize-${cornerHit[0]}` as CropDragMode,
          startX: px,
          startY: py,
          rect: cropRect,
        };
        return;
      }

      if (cropRect && targetName.startsWith("crop-handle-")) {
        const direction = targetName.slice("crop-handle-".length);
        cropDragRef.current = {
          mode: `resize-${direction}` as CropDragMode,
          startX: px,
          startY: py,
          rect: cropRect,
        };
        return;
      }

      if (
        cropRect &&
        px >= cropRect.x &&
        px <= cropRect.x + cropRect.width &&
        py >= cropRect.y &&
        py <= cropRect.y + cropRect.height
      ) {
        cropDragRef.current = { mode: "move", startX: px, startY: py, rect: cropRect };
        return;
      }

      cropDragRef.current = { mode: "draw", startX: px, startY: py, rect: null };
      setCropRect({ x: px, y: py, width: 0, height: 0 });
    },
    [canvasHeight, canvasWidth, cropRect, getDocPointer],
  );

  const handleCropPointerMove = useCallback(() => {
    const drag = cropDragRef.current;
    if (!drag) return;
    const pointer = getDocPointer();
    if (!pointer) return;
    const px = clamp(pointer.x, 0, canvasWidth);
    const py = clamp(pointer.y, 0, canvasHeight);

    if (drag.mode === "draw") {
      if (cropRatio) {
        setCropRect(
          ratioRect(
            drag.startX,
            drag.startY,
            Math.abs(px - drag.startX),
            Math.abs(py - drag.startY),
            px >= drag.startX ? 1 : -1,
            py >= drag.startY ? 1 : -1,
            cropRatio,
            canvasWidth,
            canvasHeight,
          ),
        );
        return;
      }
      setCropRect(normalizeRect(drag.startX, drag.startY, px, py));
      return;
    }

    const base = drag.rect;
    if (!base) return;

    if (drag.mode === "move") {
      const dx = clamp(px - drag.startX, -base.x, canvasWidth - base.x - base.width);
      const dy = clamp(py - drag.startY, -base.y, canvasHeight - base.y - base.height);
      setCropRect({ ...base, x: base.x + dx, y: base.y + dy });
      return;
    }

    const direction = drag.mode.slice("resize-".length);
    if (cropRatio) {
      const anchorX = direction.includes("w") ? base.x + base.width : base.x;
      const anchorY = direction.includes("n") ? base.y + base.height : base.y;
      const dirX = direction.includes("w") ? -1 : 1;
      const dirY = direction.includes("n") ? -1 : 1;
      setCropRect(
        ratioRect(
          anchorX,
          anchorY,
          Math.max(0, (px - anchorX) * dirX),
          Math.max(0, (py - anchorY) * dirY),
          dirX,
          dirY,
          cropRatio,
          canvasWidth,
          canvasHeight,
        ),
      );
      return;
    }

    let left = base.x;
    let top = base.y;
    let right = base.x + base.width;
    let bottom = base.y + base.height;
    if (direction.includes("n")) top = Math.min(py, bottom - 1);
    if (direction.includes("s")) bottom = Math.max(py, top + 1);
    if (direction.includes("w")) left = Math.min(px, right - 1);
    if (direction.includes("e")) right = Math.max(px, left + 1);
    setCropRect({ x: left, y: top, width: right - left, height: bottom - top });
  }, [canvasHeight, canvasWidth, cropRatio, getDocPointer]);

  const handleCropPointerUp = useCallback(() => {
    const drag = cropDragRef.current;
    cropDragRef.current = null;
    if (drag?.mode === "draw") {
      setCropRect((prev) => (prev && prev.width >= 1 && prev.height >= 1 ? prev : null));
    }
  }, []);

  const applyCrop = useCallback(() => {
    if (!cropRect || cropRect.width < 1 || cropRect.height < 1) return;
    onCropCommit?.(cropRect);
    setCropRect(null);
  }, [cropRect, onCropCommit]);

  const handleSampleColor = useCallback(() => {
    const stage = stageRef.current;
    if (!stage) return;
    const pointer = stage.getPointerPosition();
    if (!pointer) return;
    const sampleX = Math.floor(pointer.x);
    const sampleY = Math.floor(pointer.y);
    if (sampleX < 0 || sampleY < 0 || sampleX >= stage.width() || sampleY >= stage.height()) {
      return;
    }
    const canvas = stage.toCanvas({
      x: sampleX,
      y: sampleY,
      width: 1,
      height: 1,
      pixelRatio: 1,
    });
    const ctx = canvas.getContext("2d");
    if (!ctx) {
      canvas.width = 0;
      canvas.height = 0;
      return;
    }
    const [r, g, b, alpha] = ctx.getImageData(0, 0, 1, 1).data;
    canvas.width = 0;
    canvas.height = 0;
    if (alpha === 0) {
      // Clicked outside the artboard: nothing meaningful to sample.
      setSample(null);
      return;
    }
    setSample({ hex: toHex(r, g, b), r, g, b, x: pointer.x, y: pointer.y });
    setIsCopied(false);
  }, []);

  const copySample = useCallback(async () => {
    if (!sample) return;
    try {
      await navigator.clipboard.writeText(sample.hex);
      setIsCopied(true);
    } catch {
      // Clipboard access can be denied; the value stays visible for manual copy.
    }
  }, [sample]);

  // Drop tool-specific overlays when switching tools
  useEffect(() => {
    if (activeTool !== "crop") {
      setCropRect(null);
      setCropRatio(null);
    }
    if (activeTool !== "eyedropper") setSample(null);
    if (activeTool !== "brush" && brushCursorRef.current) {
      brushCursorRef.current.style.opacity = "0";
    }
  }, [activeTool]);

  // Crop keyboard: Escape cancels, Enter applies (guarded against editable/modal contexts)
  useEffect(() => {
    if (activeTool !== "crop") return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (
        e.defaultPrevented ||
        e.isComposing ||
        e.keyCode === 229 ||
        isEditableSpaceTarget(e.target) ||
        hasOpenModalDialog()
      ) {
        return;
      }
      if (e.key === "Escape") setCropRect(null);
      if (e.key === "Enter" && cropRect && cropRect.width >= 1 && cropRect.height >= 1) {
        onCropCommit?.(cropRect);
        setCropRect(null);
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [activeTool, cropRect, onCropCommit]);

  // Sampler: Escape dismisses the swatch (guarded against editable/modal contexts)
  useEffect(() => {
    if (!sample) return;
    const handleKeyDown = (e: KeyboardEvent) => {
      if (
        e.defaultPrevented ||
        e.isComposing ||
        e.keyCode === 229 ||
        isEditableSpaceTarget(e.target) ||
        hasOpenModalDialog()
      ) {
        return;
      }
      if (e.key === "Escape") setSample(null);
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [sample]);

  const handleStageMouseDown = (e: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => {
    if (activeTool === "brush") {
      return;
    }
    if (activeTool === "crop") {
      handleCropPointerDown(e);
      return;
    }
    if (activeTool === "eyedropper") {
      handleSampleColor();
      return;
    }

    // Clicked on empty canvas or stage background
    if (e.target === stageRef.current || e.target.hasName("canvas-background")) {
      setSelectedLayerId(null);
    }
    onStageClick?.(e);
  };

  const getCursorStyle = () => {
    if (isPanningStage) return "grabbing";
    if (isSpacePressed) return "grab";
    if (activeTool === "hand") return "grab";
    if (activeTool === "crop") return "crosshair";
    if (activeTool === "text") return "text";
    if (activeTool === "eyedropper") return "crosshair";
    if (activeTool === "brush") return "none";
    return "default";
  };

  const handleContainerPointerMove = (event: React.PointerEvent<HTMLDivElement>) => {
    if (activeTool !== "brush" || isSpacePressed) return;
    const container = containerRef.current;
    const cursorEl = brushCursorRef.current;
    if (!container || !cursorEl) return;
    const rect = container.getBoundingClientRect();
    const x = event.clientX - rect.left;
    const y = event.clientY - rect.top;
    cursorEl.style.transform = `translate3d(${x}px, ${y}px, 0) translate(-50%, -50%)`;
    cursorEl.style.opacity = "1";
  };

  const handleContainerPointerLeave = () => {
    if (brushCursorRef.current) {
      brushCursorRef.current.style.opacity = "0";
    }
  };

  const handleContainerDragOver = (event: React.DragEvent<HTMLDivElement>) => {
    if (!onDropImage) return;
    if (!Array.from(event.dataTransfer.types).includes("Files")) return;
    event.preventDefault();
    event.dataTransfer.dropEffect = "copy";
    setIsDragOver(true);
  };

  const handleContainerDragLeave = (event: React.DragEvent<HTMLDivElement>) => {
    if (!onDropImage) return;
    if (event.currentTarget.contains(event.relatedTarget as Node | null)) return;
    setIsDragOver(false);
  };

  const handleContainerDrop = (event: React.DragEvent<HTMLDivElement>) => {
    if (!onDropImage) return;
    event.preventDefault();
    setIsDragOver(false);
    const file = event.dataTransfer.files?.[0];
    if (file) {
      onDropImage(file);
    }
  };

  const cropBarElement =
    activeTool === "crop" && cropRect && cropRect.width >= 1 && cropRect.height >= 1 ? (
      <div
        className={`${
          cropBarContainer
            ? "relative z-50 pointer-events-auto"
            : "absolute bottom-24 left-1/2 z-50 -translate-x-1/2"
        } flex items-center gap-2 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-3 py-2 text-xs text-[var(--color-text-primary)] shadow-2xl backdrop-blur-2xl`}
      >
        <span className="font-mono text-[var(--color-text-tertiary)]">
          {Math.round(cropRect.width)} × {Math.round(cropRect.height)}
        </span>
        <button
          type="button"
          onClick={applyCrop}
          className="rounded-md bg-[var(--color-accent-blue)] px-2.5 py-1 font-medium text-[var(--color-text-on-accent)] transition-colors hover:brightness-110"
        >
          {t("canvas.applyCrop")}
        </button>
        <button
          type="button"
          onClick={() => setCropRect(null)}
          className="rounded-md px-2.5 py-1 font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
        >
          {t("canvas.cancel")}
        </button>
      </div>
    ) : null;

  const brushDiameterPx = Math.max(4, brushSize * (Number.isFinite(zoom) ? zoom : 1));
  const safePanX = Number.isFinite(pan.x) ? pan.x : 0;
  const safePanY = Number.isFinite(pan.y) ? pan.y : 0;
  const safeZoom = Number.isFinite(zoom) ? zoom : 1;
  const artboardWidth = Math.max(0, canvasWidth * safeZoom);
  const artboardHeight = Math.max(0, canvasHeight * safeZoom);
  const stageWidth = Math.max(1, containerSize.width || window.innerWidth || 800);
  const stageHeight = Math.max(1, containerSize.height || window.innerHeight || 600);
  const hudPadX = Math.min(196, stageWidth / 2);
  const hudMinTop = Math.min(76, Math.max(12, stageHeight - 48));
  const hudMaxTop = Math.max(hudMinTop, stageHeight - 160);
  const hudLeft = clamp(
    safePanX + artboardWidth / 2,
    hudPadX,
    Math.max(hudPadX, stageWidth - hudPadX),
  );
  const hudTop = clamp(safePanY + 16, hudMinTop, hudMaxTop);
  const hudProgressLabel =
    aiProcessingMeta?.status === "queued"
      ? t("canvas.aiHud.queued")
      : typeof aiProcessingMeta?.progress === "number" && Number.isFinite(aiProcessingMeta.progress)
        ? `${Math.round(clamp(aiProcessingMeta.progress, 0, 100))}%`
        : t("canvas.aiHud.running");

  return (
    <div
      ref={containerRef}
      onPointerMove={handleContainerPointerMove}
      onPointerLeave={handleContainerPointerLeave}
      onDragOver={handleContainerDragOver}
      onDragLeave={handleContainerDragLeave}
      onDrop={handleContainerDrop}
      className="studio-canvas absolute overflow-hidden select-none bg-[var(--color-canvas-bg)]"
      style={{ cursor: getCursorStyle() }}
    >
      <Stage
        ref={stageRef}
        width={Math.max(1, containerSize.width || window.innerWidth || 800)}
        height={Math.max(1, containerSize.height || window.innerHeight || 600)}
        x={Number.isFinite(pan.x) ? pan.x : 0}
        y={Number.isFinite(pan.y) ? pan.y : 0}
        scaleX={Number.isFinite(zoom) ? zoom : 1}
        scaleY={Number.isFinite(zoom) ? zoom : 1}
        draggable={isDraggable}
        onWheel={handleWheel}
        onDragStart={handleStageDragStart}
        onDragMove={syncStagePan}
        onDragEnd={handleStageDragEnd}
        onMouseDown={handleStageMouseDown}
        onTouchStart={handleStageMouseDown}
        onMouseMove={handleCropPointerMove}
        onTouchMove={handleCropPointerMove}
        onMouseUp={handleCropPointerUp}
        onTouchEnd={handleCropPointerUp}
      >
        {/* Document Artboard boundary: only shown when explicitly requested or during crop */}
        {(showArtboard || activeTool === "crop") && (
          <Layer id="artboard-background">
            <Rect
              name="canvas-background"
              x={0}
              y={0}
              width={canvasWidth}
              height={canvasHeight}
              fill={themeColors.artboard}
              shadowColor={themeColors.artboardShadow}
              shadowBlur={40}
              shadowOffset={{ x: 0, y: 15 }}
              shadowOpacity={0.8}
              cornerRadius={2}
            />
          </Layer>
        )}

        {/* Split artboards: each side keeps its own document boundary */}
        {splitArtboards && (
          <Layer id="split-artboard-background">
            {(["left", "right"] as const).map((side) => {
              const region = splitArtboards[side];
              return (
                <Group
                  key={side}
                  clip={{ x: region.clipX, y: 0, width: region.clipWidth, height: region.height }}
                >
                  <Rect
                    x={0}
                    y={0}
                    width={region.width}
                    height={region.height}
                    fill={themeColors.artboard}
                    shadowColor={themeColors.artboardShadow}
                    shadowBlur={40}
                    shadowOffset={{ x: 0, y: 15 }}
                    shadowOpacity={0.8}
                    cornerRadius={2}
                  />
                </Group>
              );
            })}
          </Layer>
        )}

        {/* Content Layers & Selection */}
        {children}

        {/* Crop selection overlay */}
        {activeTool === "crop" && (
          <CropOverlay
            canvasWidth={canvasWidth}
            canvasHeight={canvasHeight}
            rect={cropRect}
            colors={themeColors}
          />
        )}
      </Stage>

      {/* Crop aspect-ratio presets */}
      {activeTool === "crop" && (
        <div className="absolute top-4 left-1/2 z-50 flex -translate-x-1/2 items-center gap-1 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-1.5 py-1 text-xs shadow-2xl backdrop-blur-2xl">
          {CROP_RATIOS.map((preset) => {
            const selected = cropRatio === preset.value;
            return (
              <button
                key={preset.label || "freeform"}
                type="button"
                onClick={() => {
                  setCropRatio(preset.value);
                  if (preset.value && cropRect) {
                    setCropRect(
                      constrainRectToRatio(cropRect, preset.value, canvasWidth, canvasHeight),
                    );
                  }
                }}
                className={`rounded-md px-2 py-1 font-medium transition-colors ${
                  selected
                    ? "bg-[var(--color-accent-blue)] font-semibold text-[var(--color-text-on-accent)]"
                    : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
                }`}
              >
                {preset.value === null ? t("canvas.freeform") : preset.label}
              </button>
            );
          })}
        </div>
      )}

      {/* DOM overlays that must share the stage's screen coordinate space */}
      {overlay}

      {/* Non-interactive AI processing shimmer overlay bounded to artboard */}
      {isAiProcessing && (
        <output
          data-testid="canvas-ai-shimmer"
          aria-label={t("canvas.aiProcessing")}
          className="ai-shimmer-overlay pointer-events-none absolute z-30 block overflow-hidden rounded-[2px]"
          style={{
            left: safePanX,
            top: safePanY,
            width: artboardWidth,
            height: artboardHeight,
          }}
        >
          <div className="ai-shimmer-beam absolute inset-y-0 left-0 w-1/2" />
        </output>
      )}

      {/* Viewport-clamped non-interactive AI status HUD & transient Hold-to-Compare badge */}
      {((isAiProcessing && aiProcessingMeta) || isComparingBeforeTurn) && (
        <div
          className="pointer-events-none absolute left-0 top-0 z-30 flex max-w-[calc(100%-24px)] flex-col items-center gap-2"
          style={{
            transform: `translate3d(${hudLeft}px, ${hudTop}px, 0) translateX(-50%)`,
            willChange: "transform",
          }}
        >
          {isAiProcessing && aiProcessingMeta && (
            <output
              data-testid="canvas-ai-status-hud"
              aria-live="polite"
              aria-atomic="true"
              className="ai-status-hud pointer-events-none flex items-center gap-2 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-3 py-1.5 text-xs font-medium text-[var(--color-text-primary)] shadow-2xl backdrop-blur-md"
            >
              <Loader2
                className="ai-hud-spinner h-3.5 w-3.5 shrink-0 motion-safe:animate-spin text-[var(--color-accent-blue)]"
                aria-hidden="true"
              />
              <span className="max-w-[180px] truncate">
                {resolveHudToolLabel(aiProcessingMeta.toolName, t)}
              </span>
              <span className="font-mono text-[11px] font-semibold text-[var(--color-accent-blue)]">
                {hudProgressLabel}
              </span>
              {aiProcessingMeta.scope && (
                <span
                  data-testid="canvas-ai-hud-scope"
                  className="rounded-[var(--radius-pill)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-muted)] px-1.5 py-0.5 text-[10px] text-[var(--color-text-secondary)]"
                >
                  {t(`canvas.aiHud.scope.${aiProcessingMeta.scope}`)}
                </span>
              )}
            </output>
          )}

          {isComparingBeforeTurn && (
            <output
              data-testid="canvas-comparing-before-turn-badge"
              aria-live="polite"
              aria-atomic="true"
              className="pointer-events-none flex items-center gap-1.5 rounded-[var(--radius-pill)] border border-[var(--color-warning-border)] bg-[var(--color-glass-elevated)] px-3 py-1 text-xs font-semibold text-[var(--color-warning-text)] shadow-xl backdrop-blur-md"
            >
              <span>{t("canvas.aiHud.comparingBeforeTurn")}</span>
            </output>
          )}
        </div>
      )}

      {/* Zoom-scaled non-interactive brush cursor ring (DOM ref + translate3d, zero React re-renders) */}
      {activeTool === "brush" && !isSpacePressed && (
        <div
          ref={brushCursorRef}
          data-testid="brush-cursor-ring"
          className={`pointer-events-none absolute left-0 top-0 z-30 rounded-full ${
            brushMode === "erase"
              ? "border-2 border-dashed border-[var(--color-danger-text)] bg-[var(--color-danger-surface)]"
              : "border-2 border-[var(--color-accent-blue)] bg-[var(--color-accent-blue)]/10"
          }`}
          style={{
            width: brushDiameterPx,
            height: brushDiameterPx,
            opacity: 0,
            transform: "translate3d(-9999px, -9999px, 0) translate(-50%, -50%)",
            willChange: "transform",
          }}
        />
      )}

      {/* SAM point-click pending segmentation feedback */}
      {pendingSegmentPoint && (
        <output
          data-testid="segment-point-pending"
          style={{
            left:
              (Number.isFinite(pan.x) ? pan.x : 0) +
              pendingSegmentPoint.x * (Number.isFinite(zoom) ? zoom : 1),
            top:
              (Number.isFinite(pan.y) ? pan.y : 0) +
              pendingSegmentPoint.y * (Number.isFinite(zoom) ? zoom : 1),
          }}
          className="pointer-events-none absolute z-30 flex -translate-x-1/2 -translate-y-1/2 items-center gap-1.5 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-primary)] shadow-lg backdrop-blur-xl"
        >
          <Loader2 className="h-3 w-3 animate-spin text-[var(--color-accent-blue)]" />
          <span>{t("selection.segmenting")}</span>
        </output>
      )}

      {/* Canvas image drop feedback */}
      {isDragOver && (
        <div
          data-testid="canvas-drop-overlay"
          className="pointer-events-none absolute inset-4 z-30 flex items-center justify-center rounded-2xl border-2 border-dashed border-[var(--color-accent-blue)] bg-[var(--color-accent-blue)]/10 backdrop-blur-[2px]"
        >
          <span className="rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-4 py-2 text-xs font-semibold text-[var(--color-text-primary)] shadow-lg">
            {t("editor.dropImageHint")}
          </span>
        </div>
      )}

      {/* Crop confirmation bar */}
      {cropBarElement &&
        (cropBarContainer ? createPortal(cropBarElement, cropBarContainer) : cropBarElement)}

      {/* Color sampler swatch */}
      {activeTool === "eyedropper" && sample && (
        <div
          className="absolute z-50"
          style={{
            left: Math.min(sample.x + 12, Math.max(0, containerSize.width - 220)),
            top: Math.min(sample.y + 12, Math.max(0, containerSize.height - 48)),
          }}
        >
          <button
            type="button"
            onClick={copySample}
            className="flex items-center gap-2 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-2.5 py-1.5 text-xs text-[var(--color-text-primary)] shadow-2xl backdrop-blur-2xl"
            title={t("canvas.copyHexColor")}
          >
            <span
              className="h-4 w-4 rounded border border-[var(--color-border)]"
              style={{ backgroundColor: sample.hex }}
            />
            <span className="font-mono font-medium">{sample.hex}</span>
            <span className="font-mono text-[var(--color-text-tertiary)]">
              {sample.r}, {sample.g}, {sample.b}
            </span>
            <span className="text-[10px] font-semibold text-[var(--color-accent-blue)]">
              {isCopied ? t("canvas.copied") : t("canvas.copy")}
            </span>
          </button>
        </div>
      )}
    </div>
  );
}

export default CanvasStage;
