import type Konva from "konva";
import { useEffect, useRef } from "react";
import { Transformer } from "react-konva";
import type { Transform2D } from "../../api/generated/types.gen";
import { useViewportStore } from "../../stores/useViewportStore";
import { isSameTransform, transformFromNode } from "./transformGeometry";
import { useThemeColors } from "./useThemeColors";

export interface LayerTransformerProps {
  selectedNode: Konva.Node | null;
  onTransformCommit?: (layerId: string, transform: Transform2D) => void;
}

export function LayerTransformer({ selectedNode, onTransformCommit }: LayerTransformerProps) {
  const trRef = useRef<Konva.Transformer>(null);
  const startTransform = useRef<Transform2D | null>(null);
  const activeTool = useViewportStore((state) => state.activeTool);
  const selectedLayerId = useViewportStore((state) => state.selectedLayerId);
  const themeColors = useThemeColors();

  useEffect(() => {
    const tr = trRef.current;
    if (!tr) return;

    if (selectedNode && selectedLayerId && activeTool === "select") {
      tr.nodes([selectedNode]);
      tr.getLayer()?.batchDraw();
    } else {
      tr.nodes([]);
      tr.getLayer()?.batchDraw();
    }
  }, [selectedNode, selectedLayerId, activeTool]);

  if (!selectedLayerId || activeTool !== "select") {
    return null;
  }

  const handleTransformStart = () => {
    startTransform.current = selectedNode ? transformFromNode(selectedNode) : null;
  };

  const handleTransformEnd = () => {
    const node = selectedNode;
    const start = startTransform.current;
    startTransform.current = null;
    if (!node?.id()) return;

    const next = transformFromNode(node);
    if (start && isSameTransform(start, next)) return;
    onTransformCommit?.(node.id(), next);
  };

  return (
    <Transformer
      ref={trRef}
      onTransformStart={handleTransformStart}
      onTransformEnd={handleTransformEnd}
      boundBoxFunc={(oldBox, newBox) => {
        // Prevent accidental negative or zero scale inversion
        if (Math.abs(newBox.width) < 5 || Math.abs(newBox.height) < 5) {
          return oldBox;
        }
        return newBox;
      }}
      borderStroke={themeColors.selection}
      borderStrokeWidth={1.5}
      borderDash={[4, 3]}
      anchorFill={themeColors.selectionFill}
      anchorStroke={themeColors.selection}
      anchorStrokeWidth={1.5}
      anchorSize={8}
      anchorCornerRadius={2}
      rotateAnchorOffset={22}
      padding={2}
    />
  );
}

export default LayerTransformer;
