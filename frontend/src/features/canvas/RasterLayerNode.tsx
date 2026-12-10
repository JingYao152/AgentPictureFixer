import Konva from "konva";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { Image as KonvaImage } from "react-konva";
import type { ColorAdjustments, LayerNode, Transform2D } from "../../api/generated/types.gen";
import { useViewportStore } from "../../stores/useViewportStore";
import { getBlurHashCanvas } from "./BlurHashCanvas";
import { getSharedColorPipeline } from "./WebGLColorPipeline";
import { applyMaskedCompositeCached, konvaBlendMode, useMaskCanvas } from "./layerCompositing";

export interface RasterLayerNodeProps {
  layer: LayerNode;
  imageUrl?: string | null;
  maskUrl?: string | null;
  blurhash?: string | null;
  assetWidth?: number | null;
  assetHeight?: number | null;
  interactive?: boolean;
  onSelect?: () => void;
  onDragStart?: (e: Konva.KonvaEventObject<DragEvent>) => void;
  onDragMove?: (e: Konva.KonvaEventObject<DragEvent>) => void;
  onDragEndCleanup?: () => void;
  onTransformChange?: (transform: Transform2D) => void;
}

export const RasterLayerNode = React.memo(
  React.forwardRef<Konva.Image, RasterLayerNodeProps>(
    (
      {
        layer,
        imageUrl,
        maskUrl,
        blurhash,
        assetWidth,
        assetHeight,
        interactive = true,
        onSelect,
        onDragStart,
        onDragMove,
        onDragEndCleanup,
        onTransformChange,
      },
      ref,
    ) => {
      const activeTool = useViewportStore((state) => state.activeTool);
      const isSpacePressed = useViewportStore((state) => state.isSpacePressed);

      const [imageElement, setImageElement] = useState<HTMLImageElement | null>(null);
      const maskElement = useMaskCanvas(maskUrl);
      const [isLoaded, setIsLoaded] = useState(false);
      const [webglEpoch, setWebglEpoch] = useState(0);

      const nodeRef = useRef<Konva.Image>(null);
      const setNodeRef = useCallback(
        (node: Konva.Image | null) => {
          nodeRef.current = node;
          if (typeof ref === "function") {
            ref(node);
          } else if (ref) {
            ref.current = node;
          }
        },
        [ref],
      );

      // One shared WebGL2 context serves every layer; this layer owns only its
      // output canvas, which Konva consumes directly.
      const pipeline = getSharedColorPipeline();
      const layerCanvasRef = useRef<HTMLCanvasElement | null>(null);
      if (layerCanvasRef.current === null) {
        layerCanvasRef.current = document.createElement("canvas");
      }
      const renderRevisionRef = useRef(0);
      const hasAnimatedInRef = useRef(false);

      // Re-upload and re-render when the shared WebGL2 context recovers after loss
      useEffect(() => {
        return pipeline.onRestored(() => {
          setWebglEpoch((epoch) => epoch + 1);
        });
      }, [pipeline]);

      // Evict stale texture whenever imageElement changes or node unmounts
      useEffect(() => {
        if (!imageElement) return;
        return () => {
          pipeline.evictTexture(imageElement);
        };
      }, [imageElement, pipeline]);

      // Release offscreen 2D canvas backing store on unmount
      useEffect(() => {
        return () => {
          if (layerCanvasRef.current) {
            layerCanvasRef.current.width = 0;
            layerCanvasRef.current.height = 0;
          }
        };
      }, []);

      // Load source image
      useEffect(() => {
        if (!imageUrl) {
          setImageElement(null);
          setIsLoaded(false);
          return;
        }

        let cancelled = false;
        const img = new Image();
        img.crossOrigin = "anonymous";

        img.onload = () => {
          if (cancelled) return;
          if (!hasAnimatedInRef.current) {
            nodeRef.current?.opacity(0);
          }
          setImageElement(img);
          setIsLoaded(true);
        };

        img.onerror = () => {
          if (cancelled) return;
          console.warn("Failed to load raster image at:", imageUrl);
          setIsLoaded(false);
        };

        img.src = imageUrl;
        return () => {
          cancelled = true;
        };
      }, [imageUrl]);

      // Compute BlurHash fallback placeholder if not loaded
      const blurCanvas = useMemo(() => {
        if (!isLoaded && blurhash) {
          return getBlurHashCanvas(blurhash, 64, 64);
        }
        return null;
      }, [isLoaded, blurhash]);

      // WebGL rendered canvas, optionally clipped by the layer mask
      const { canvas: renderedCanvas, revision: renderRevision } = useMemo(() => {
        void webglEpoch;
        if (!imageElement || !isLoaded) {
          return { canvas: blurCanvas, revision: renderRevisionRef.current };
        }

        const adjustments: ColorAdjustments = layer.adjustments || {};
        const target = layerCanvasRef.current;
        if (!target) return { canvas: blurCanvas, revision: renderRevisionRef.current };
        pipeline.renderInto(
          target,
          imageElement,
          adjustments,
          imageElement.naturalWidth,
          imageElement.naturalHeight,
        );
        renderRevisionRef.current += 1;
        if (!maskElement) return { canvas: target, revision: renderRevisionRef.current };
        return {
          canvas: applyMaskedCompositeCached(
            target,
            maskElement,
            layer.mask_inverted ?? false,
            renderRevisionRef.current,
          ),
          revision: renderRevisionRef.current,
        };
      }, [
        imageElement,
        isLoaded,
        blurCanvas,
        layer.adjustments,
        layer.mask_inverted,
        maskElement,
        pipeline,
        webglEpoch,
      ]);

      // Fade the full asset in over the blurhash placeholder once on initial load.
      // Subsequent image swaps (e.g., Compare/Split toggles) keep opacity intact.
      // biome-ignore lint/correctness/useExhaustiveDependencies: fade runs once per initial image load
      useLayoutEffect(() => {
        const node = nodeRef.current;
        if (!node || !isLoaded) return;
        const targetOpacity = layer.opacity ?? 1;
        if (hasAnimatedInRef.current) {
          node.opacity(targetOpacity);
          node.getLayer()?.batchDraw();
          return;
        }
        hasAnimatedInRef.current = true;
        const tween = new Konva.Tween({
          node,
          duration: 0.2,
          opacity: targetOpacity,
          easing: Konva.Easings.EaseOut,
        });
        tween.play();
        return () => {
          tween.destroy();
        };
      }, [isLoaded, imageElement]);

      // Pipeline renders into a reused offscreen canvas; nudge Konva to redraw on pixel changes.
      useLayoutEffect(() => {
        if (!renderedCanvas || renderRevision === 0) return;
        nodeRef.current?.getLayer()?.batchDraw();
      }, [renderedCanvas, renderRevision]);

      const transform = layer.transform || {};
      const x = transform.x ?? 0;
      const y = transform.y ?? 0;
      const scaleX = (transform.scale_x ?? 1) * (transform.flip_x ? -1 : 1);
      const scaleY = (transform.scale_y ?? 1) * (transform.flip_y ? -1 : 1);
      const rotation = transform.rotation ?? 0;

      const isListening = interactive && activeTool === "select" && !layer.locked;
      const isDraggable = isListening && !isSpacePressed;

      const handleDragEnd = (e: Konva.KonvaEventObject<DragEvent>) => {
        onDragEndCleanup?.();
        const nextX = Math.round(e.target.x());
        const nextY = Math.round(e.target.y());
        if (nextX === Math.round(x) && nextY === Math.round(y)) {
          return;
        }
        onTransformChange?.({
          ...transform,
          x: nextX,
          y: nextY,
        });
      };

      if (!renderedCanvas) {
        return null;
      }

      const renderWidth = imageElement?.naturalWidth ?? assetWidth ?? renderedCanvas.width;
      const renderHeight = imageElement?.naturalHeight ?? assetHeight ?? renderedCanvas.height;

      return (
        <KonvaImage
          ref={setNodeRef}
          id={layer.id}
          name={`layer-${layer.id}`}
          image={renderedCanvas}
          width={renderWidth}
          height={renderHeight}
          x={x}
          y={y}
          scaleX={scaleX}
          scaleY={scaleY}
          rotation={rotation}
          opacity={layer.opacity ?? 1.0}
          globalCompositeOperation={konvaBlendMode(layer.blend_mode)}
          visible={layer.visible ?? true}
          draggable={isDraggable}
          onClick={onSelect}
          onTap={onSelect}
          onDragStart={onDragStart}
          onDragMove={onDragMove}
          onDragEnd={handleDragEnd}
          listening={isListening}
        />
      );
    },
  ),
);

RasterLayerNode.displayName = "RasterLayerNode";
export default RasterLayerNode;
