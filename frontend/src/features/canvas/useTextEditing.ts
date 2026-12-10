import { useCallback, useState } from "react";
import type { LayerDocument } from "../../api/generated/types.gen";
import { useViewportStore } from "../../stores/useViewportStore";
import type { TextLayerInput, TextLayerPatch } from "./useDocumentHistory";

export interface UseTextEditingOptions {
  document: LayerDocument;
  defaultName: string;
  addTextLayer: (input: TextLayerInput) => string;
  updateTextLayer: (layerId: string, patch: TextLayerPatch, preview?: boolean) => void;
  removeEmptyTextLayer: (layerId: string) => boolean;
  commitPreview: () => void;
  discardPreview: () => void;
}

export function useTextEditing({
  document,
  defaultName,
  addTextLayer,
  updateTextLayer,
  removeEmptyTextLayer,
  commitPreview,
  discardPreview,
}: UseTextEditingOptions) {
  const [editingLayerId, setEditingLayerId] = useState<string | null>(null);
  const [isNewLayer, setIsNewLayer] = useState(false);
  const setSelectedLayerId = useViewportStore((state) => state.setSelectedLayerId);
  const setActiveTool = useViewportStore((state) => state.setActiveTool);

  const editingLayer = (document.layers || []).find((layer) => layer.id === editingLayerId) ?? null;

  const startCreating = useCallback(
    (point: { x: number; y: number }, width: number, height: number) => {
      const newId = addTextLayer({
        x: Math.max(0, Math.min(width, Math.round(point.x))),
        y: Math.max(0, Math.min(height, Math.round(point.y))),
        name: defaultName,
      });
      setIsNewLayer(true);
      setEditingLayerId(newId);
      setSelectedLayerId(newId);
    },
    [addTextLayer, defaultName, setSelectedLayerId],
  );

  const startEditing = useCallback(
    (layerId: string) => {
      const layer = (document.layers || []).find((item) => item.id === layerId);
      if (!layer || layer.kind !== "text") return;
      setIsNewLayer(false);
      setEditingLayerId(layerId);
      setSelectedLayerId(layerId);
    },
    [document.layers, setSelectedLayerId],
  );

  const updateDraft = useCallback(
    (text: string) => {
      if (!editingLayerId) return;
      updateTextLayer(editingLayerId, { text_content: text }, true);
    },
    [editingLayerId, updateTextLayer],
  );

  const finish = useCallback(
    (commit: boolean) => {
      const layerId = editingLayerId;
      if (!layerId) return;
      const layer = (document.layers || []).find((item) => item.id === layerId);
      const hasText = (layer?.text_content ?? "").trim().length > 0;

      if (!commit) {
        discardPreview();
        if (isNewLayer) setSelectedLayerId(null);
      } else if (!hasText) {
        if (isNewLayer) {
          discardPreview();
          setSelectedLayerId(null);
        } else if (removeEmptyTextLayer(layerId)) {
          commitPreview();
          setSelectedLayerId(null);
        } else {
          discardPreview();
        }
      } else {
        commitPreview();
      }

      setEditingLayerId(null);
      setIsNewLayer(false);
      if (commit) setActiveTool("select");
    },
    [
      commitPreview,
      discardPreview,
      document.layers,
      editingLayerId,
      isNewLayer,
      removeEmptyTextLayer,
      setActiveTool,
      setSelectedLayerId,
    ],
  );

  return { editingLayerId, editingLayer, startCreating, startEditing, updateDraft, finish };
}

export default useTextEditing;
