import Konva from "konva";
import React, { useCallback, useEffect, useLayoutEffect, useMemo, useRef } from "react";
import { useTranslation } from "react-i18next";
import { Image as KonvaImage, Text as KonvaText } from "react-konva";
import type { LayerNode, Transform2D } from "../../api/generated/types.gen";
import { useViewportStore } from "../../stores/useViewportStore";
import { applyAlphaMask, konvaBlendMode, useMaskCanvas } from "./layerCompositing";
import { useThemeColors } from "./useThemeColors";

export interface TextLayerNodeProps {
  layer: LayerNode;
  maskUrl?: string | null;
  hidden?: boolean;
  interactive?: boolean;
  onSelect?: () => void;
  onEdit?: () => void;
  onDragStart?: (e: Konva.KonvaEventObject<DragEvent>) => void;
  onDragMove?: (e: Konva.KonvaEventObject<DragEvent>) => void;
  onDragEndCleanup?: () => void;
  onTransformChange?: (transform: Transform2D) => void;
}

export const TextLayerNode = React.memo(
  React.forwardRef<Konva.Node, TextLayerNodeProps>(
    (
      {
        layer,
        maskUrl,
        hidden = false,
        interactive = true,
        onSelect,
        onEdit,
        onDragStart,
        onDragMove,
        onDragEndCleanup,
        onTransformChange,
      },
      ref,
    ) => {
      const { t } = useTranslation();
      const activeTool = useViewportStore((state) => state.activeTool);
      const isSpacePressed = useViewportStore((state) => state.isSpacePressed);
      const themeColors = useThemeColors();
      const nodeRef = useRef<Konva.Node | null>(null);
      const maskCanvas = useMaskCanvas(maskUrl);

      const transform = layer.transform || {};
      const x = transform.x ?? 0;
      const y = transform.y ?? 0;
      const scaleX = (transform.scale_x ?? 1) * (transform.flip_x ? -1 : 1);
      const scaleY = (transform.scale_y ?? 1) * (transform.flip_y ? -1 : 1);
      const rotation = transform.rotation ?? 0;
      const text = layer.text_content || t("canvas.textLayerFallback");
      const fill = layer.font_color || themeColors.text;
      const fontFamily = layer.font_family || "Inter";
      const fontSize = layer.font_size || 36;

      const isListening = interactive && activeTool === "select" && !layer.locked;
      const isDraggable = isListening && !isSpacePressed;

      // A masked text layer rasterizes once per mask/font change so the mask can
      // clip glyphs without touching the document.
      const maskedCanvas = useMemo(() => {
        if (!maskCanvas) return null;
        const node = new Konva.Text({
          text,
          fontFamily,
          fontSize,
          fill,
        });
        const canvas = node.toCanvas({ pixelRatio: 1 });
        node.destroy();
        return applyAlphaMask(canvas, maskCanvas, layer.mask_inverted ?? false);
      }, [maskCanvas, layer.mask_inverted, text, fontFamily, fontSize, fill]);

      // react-konva updates the hit canvas on the next draw. Redraw it now so the
      // first pointer event after the tool switches back to Select can hit the text.
      useLayoutEffect(() => {
        if (!isListening) return;
        nodeRef.current?.getLayer()?.drawHit();
      }, [isListening]);

      // Clear any active Smart Guides if an async mask swap remounts between KonvaText and KonvaImage.
      const hasMaskedCanvas = Boolean(maskedCanvas);
      useEffect(() => {
        if (!hasMaskedCanvas) return;
        return () => {
          onDragEndCleanup?.();
        };
      }, [hasMaskedCanvas, onDragEndCleanup]);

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

      const setNodeRef = useCallback(
        (node: Konva.Node | null) => {
          nodeRef.current = node;
          if (typeof ref === "function") {
            ref(node);
          } else if (ref) {
            ref.current = node;
          }
        },
        [ref],
      );

      const sharedProps = {
        id: layer.id,
        name: `layer-${layer.id}`,
        x,
        y,
        scaleX,
        scaleY,
        rotation,
        opacity: layer.opacity ?? 1.0,
        globalCompositeOperation: konvaBlendMode(layer.blend_mode),
        visible: (layer.visible ?? true) && !hidden,
        draggable: isDraggable,
        onClick: onSelect,
        onTap: onSelect,
        onDblClick: onEdit,
        onDblTap: onEdit,
        onDragStart,
        onDragMove,
        onDragEnd: handleDragEnd,
        listening: isListening,
      };

      if (maskedCanvas) {
        return (
          <KonvaImage
            {...sharedProps}
            ref={setNodeRef}
            image={maskedCanvas}
            width={maskedCanvas.width}
            height={maskedCanvas.height}
          />
        );
      }

      return (
        <KonvaText
          {...sharedProps}
          ref={setNodeRef}
          text={text}
          fontFamily={fontFamily}
          fontSize={fontSize}
          fill={fill}
        />
      );
    },
  ),
);

TextLayerNode.displayName = "TextLayerNode";
export default TextLayerNode;
