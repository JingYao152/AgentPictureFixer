import { useQueryClient } from "@tanstack/react-query";
import { type RefObject, useCallback, useEffect, useRef, useState } from "react";
import { segmentPointApiSessionsSessionIdSegmentPointPost } from "../../../api/generated/sdk.gen";
import type { LayerNode, SelectionResponse } from "../../../api/generated/types.gen";
import type { FocusedAiToolTarget } from "../../../features/ai-tools/AiToolsPanel";
import type { BrushLocalHistory, BrushMaskHandle } from "../../../features/canvas/BrushMaskLayer";
import type { EditorToastTone } from "../../../features/canvas/EditorToastBanner";
import { canvasToLayerPoint } from "../../../features/canvas/selectionGeometry";
import { useSamHoverPreview } from "../../../features/canvas/useSamHoverPreview";
import { useSelection } from "../../../features/canvas/useSelection";
import { resolveErrorMessage } from "../../../i18n/errorMessage";
import { useViewportStore } from "../../../stores/useViewportStore";
import { isAbortError } from "./agentSessionHelpers";

export interface UseEditorSelectionOptions {
  sessionId: string;
  currentRevisionId: string | null;
  activeLayer: LayerNode | null;
  isEditingPaused: boolean;
  showNotice: (text: string, tone?: EditorToastTone) => void;
}

export interface UseEditorSelectionResult {
  brushRef: RefObject<BrushMaskHandle | null>;
  selection: SelectionResponse | null | undefined;
  hasSelection: boolean;
  includeSelection: boolean;
  toggleIncludeSelection: () => void;
  localSelectionHistory: BrushLocalHistory;
  isApplyingSelection: boolean;
  isClearingSelection: boolean;
  pendingSegmentPoint: { x: number; y: number } | null;
  samHoverPreview: ReturnType<typeof useSamHoverPreview>;
  inspectorTabRequest: {
    tab: "adjustments" | "layers" | "ai" | "history";
    seq: number;
  } | null;
  requestInspectorTab: (tab: "adjustments" | "layers" | "ai" | "history") => void;
  focusedAiTool: FocusedAiToolTarget | null;
  handleSelectionHistoryChange: (history: BrushLocalHistory) => void;
  handleClearSelection: () => void;
  handleInvertSelection: () => void;
  handleCancelSelection: () => void;
  handleApplySelection: () => Promise<void>;
  handleUndoSelection: () => Promise<void>;
  handleRedoSelection: () => Promise<void>;
  handleClearCommittedSelection: () => Promise<void>;
  handleSelectionToolHandoff: (tool: "erase_selection" | "replace_selection") => void;
  handleSelectionPointClick: (point: { x: number; y: number }) => Promise<void>;
}

export function useEditorSelection({
  sessionId,
  currentRevisionId,
  activeLayer,
  isEditingPaused,
  showNotice,
}: Readonly<UseEditorSelectionOptions>): UseEditorSelectionResult {
  const queryCache = useQueryClient();
  const activeTool = useViewportStore((state) => state.activeTool);
  const setActiveTool = useViewportStore((state) => state.setActiveTool);

  const brushRef = useRef<BrushMaskHandle | null>(null);
  const handoffSeqRef = useRef(0);
  const prevMaskIdRef = useRef<string | null>(null);
  const segmentPointAbortRef = useRef<AbortController | null>(null);

  useEffect(() => {
    void sessionId;
    return () => {
      segmentPointAbortRef.current?.abort();
      segmentPointAbortRef.current = null;
    };
  }, [sessionId]);

  const [localSelectionHistory, setLocalSelectionHistory] = useState<BrushLocalHistory>({
    hasStrokes: false,
    canUndo: false,
    canRedo: false,
  });
  const [isApplyingSelection, setIsApplyingSelection] = useState(false);
  const [pendingSegmentPoint, setPendingSegmentPoint] = useState<{ x: number; y: number } | null>(
    null,
  );
  const [includeSelection, setIncludeSelection] = useState(true);
  const [inspectorTabRequest, setInspectorTabRequest] = useState<{
    tab: "adjustments" | "layers" | "ai" | "history";
    seq: number;
  } | null>(null);
  const [focusedAiTool, setFocusedAiTool] = useState<FocusedAiToolTarget | null>(null);

  const {
    selection,
    commit: commitSelection,
    refine: refineSelection,
    undo: undoSelection,
    redo: redoSelection,
    clear: clearSelection,
  } = useSelection(sessionId, currentRevisionId);

  const hasSelection = Boolean(selection?.mask_asset_id);

  useEffect(() => {
    const nextMaskId = selection?.mask_asset_id ?? null;
    if (nextMaskId && nextMaskId !== prevMaskIdRef.current) {
      setIncludeSelection(true);
    }
    prevMaskIdRef.current = nextMaskId;
  }, [selection?.mask_asset_id]);

  const samHoverPreview = useSamHoverPreview({
    sessionId,
    layerId: activeLayer?.id ?? null,
    enabled: !isEditingPaused && activeTool === "brush",
  });

  const toggleIncludeSelection = useCallback(() => {
    setIncludeSelection((prev) => !prev);
  }, []);

  const handleSelectionHistoryChange = useCallback((history: BrushLocalHistory) => {
    setLocalSelectionHistory(history);
  }, []);

  const handleClearSelection = useCallback(() => {
    brushRef.current?.clear();
  }, []);

  const handleInvertSelection = useCallback(() => {
    brushRef.current?.invert();
  }, []);

  const handleCancelSelection = useCallback(() => {
    brushRef.current?.clear();
    setActiveTool("select");
  }, [setActiveTool]);

  const handleApplySelection = useCallback(async () => {
    const dataUrl = brushRef.current?.toDataURL();
    if (!dataUrl) return;
    setIsApplyingSelection(true);
    try {
      const blob = await (await fetch(dataUrl)).blob();
      const file = new File([blob], "selection.png", { type: "image/png" });
      if (selection?.mask_asset_id) {
        await refineSelection.mutateAsync({
          file,
          baseMaskAssetId: selection.mask_asset_id,
        });
      } else {
        await commitSelection.mutateAsync(file);
      }
      brushRef.current?.clear();
      setActiveTool("select");
    } catch (error: unknown) {
      showNotice(resolveErrorMessage(error, "editor.taskFailed"), "error");
    } finally {
      setIsApplyingSelection(false);
    }
  }, [commitSelection, refineSelection, selection?.mask_asset_id, setActiveTool, showNotice]);

  const handleUndoSelection = useCallback(async () => {
    if (brushRef.current?.undoStroke()) return;
    try {
      await undoSelection.mutateAsync();
    } catch (error: unknown) {
      showNotice(resolveErrorMessage(error, "editor.taskFailed"), "error");
    }
  }, [showNotice, undoSelection]);

  const handleRedoSelection = useCallback(async () => {
    if (brushRef.current?.redoStroke()) return;
    try {
      await redoSelection.mutateAsync();
    } catch (error: unknown) {
      showNotice(resolveErrorMessage(error, "editor.taskFailed"), "error");
    }
  }, [redoSelection, showNotice]);

  const handleClearCommittedSelection = useCallback(async () => {
    try {
      await clearSelection.mutateAsync();
    } catch (error: unknown) {
      showNotice(resolveErrorMessage(error, "editor.taskFailed"), "error");
    }
  }, [clearSelection, showNotice]);

  const requestInspectorTab = useCallback((tab: "adjustments" | "layers" | "ai" | "history") => {
    const seq = ++handoffSeqRef.current;
    setInspectorTabRequest({ tab, seq });
  }, []);

  const handleSelectionToolHandoff = useCallback(
    (tool: "erase_selection" | "replace_selection") => {
      const seq = ++handoffSeqRef.current;
      setInspectorTabRequest({ tab: "ai", seq });
      setFocusedAiTool({ tool, seq });
    },
    [],
  );

  const handleSelectionPointClick = useCallback(
    async (point: { x: number; y: number }) => {
      if (!activeLayer?.id) return;
      segmentPointAbortRef.current?.abort();
      const controller = new AbortController();
      segmentPointAbortRef.current = controller;

      const mapped = canvasToLayerPoint(activeLayer, point);
      setPendingSegmentPoint(point);
      try {
        await segmentPointApiSessionsSessionIdSegmentPointPost({
          path: { session_id: sessionId },
          body: { layer_id: activeLayer.id, x: mapped.x, y: mapped.y },
          signal: controller.signal,
          throwOnError: true as const,
        });
        if (controller.signal.aborted) return;
        await queryCache.invalidateQueries({ queryKey: ["selection", sessionId] });
      } catch (error: unknown) {
        if (controller.signal.aborted || isAbortError(error)) {
          return;
        }
        showNotice(resolveErrorMessage(error, "editor.taskFailed"), "error");
      } finally {
        if (segmentPointAbortRef.current === controller) {
          segmentPointAbortRef.current = null;
          setPendingSegmentPoint(null);
        }
      }
    },
    [activeLayer, queryCache, sessionId, showNotice],
  );

  return {
    brushRef,
    selection,
    hasSelection,
    includeSelection,
    toggleIncludeSelection,
    localSelectionHistory,
    isApplyingSelection,
    isClearingSelection: clearSelection.isPending,
    pendingSegmentPoint,
    samHoverPreview,
    inspectorTabRequest,
    requestInspectorTab,
    focusedAiTool,
    handleSelectionHistoryChange,
    handleClearSelection,
    handleInvertSelection,
    handleCancelSelection,
    handleApplySelection,
    handleUndoSelection,
    handleRedoSelection,
    handleClearCommittedSelection,
    handleSelectionToolHandoff,
    handleSelectionPointClick,
  };
}
