import { useMemo } from "react";
import type { AssetMetadata, LayerDocument, LayerNode } from "../../../api/generated/types.gen";
import type { ToolRunEvent } from "../../../features/agent-bar/useSSE";
import { BrushMaskLayer } from "../../../features/canvas/BrushMaskLayer";
import { type AiProcessingMeta, CanvasStage } from "../../../features/canvas/CanvasStage";
import { CommittedSelectionOverlay } from "../../../features/canvas/CommittedSelectionOverlay";
import { LayerRenderer } from "../../../features/canvas/LayerRenderer";
import { SplitCompareOverlay } from "../../../features/canvas/SplitCompareOverlay";
import { TextEditOverlay } from "../../../features/canvas/TextEditOverlay";
import { canvasToLayerPoint } from "../../../features/canvas/selectionGeometry";
import type { useDocumentHistory } from "../../../features/canvas/useDocumentHistory";
import type { useTextEditing } from "../../../features/canvas/useTextEditing";
import type { BrushMode } from "../../../stores/useViewportStore";
import type { UseEditorDocumentActionsResult } from "../hooks/useEditorDocumentActions";
import type { UseEditorSelectionResult } from "../hooks/useEditorSelection";
import type { UseSplitCompareResult } from "../hooks/useSplitCompare";

const SELECTION_SCOPED_TOOLS = new Set([
  "erase_selection",
  "replace_selection",
  "inpaint",
  "extract_object_to_layer",
  "select_region_by_prompt",
  "segment",
]);

const LAYER_SCOPED_TOOLS = new Set(["remove_background", "relight", "decompose_layers"]);

function resolveTaskScope(
  toolName: string,
  hasAttachedSelection: boolean,
  activeLayer: LayerNode | null,
  layerCount: number,
): NonNullable<AiProcessingMeta["scope"]> {
  if (SELECTION_SCOPED_TOOLS.has(toolName) || hasAttachedSelection) {
    return "selection";
  }
  if (LAYER_SCOPED_TOOLS.has(toolName) && activeLayer && layerCount > 1) {
    return "layer";
  }
  return "canvas";
}

export interface StudioCanvasWorkspaceProps {
  doc: LayerDocument;
  displayLayers: LayerNode[];
  displayWidth: number;
  displayHeight: number;
  currentCanvasWidth: number;
  currentCanvasHeight: number;
  currentRevisionId: string | null | undefined;
  currentRevisionNumber: number | null;
  activeLayer: LayerNode | null;
  assetUrlMap: Record<string, string>;
  assetMetadataMap: Record<string, AssetMetadata>;
  activeTool: string;
  brushSize: number;
  brushMode: BrushMode;
  isComparing: boolean;
  isComparingBeforeTurn?: boolean;
  isEditingPaused: boolean;
  splitRatio: number;
  cropDockSlot: HTMLDivElement | null;
  activeTask: ToolRunEvent | null;
  splitCompare: UseSplitCompareResult;
  editorSelection: UseEditorSelectionResult;
  docActions: UseEditorDocumentActionsResult;
  textEditing: ReturnType<typeof useTextEditing>;
  onCropCommit: ReturnType<typeof useDocumentHistory>["cropCanvas"];
  onUpdateLayerTransform: ReturnType<typeof useDocumentHistory>["updateLayerTransform"];
}

export function StudioCanvasWorkspace({
  doc,
  displayLayers,
  displayWidth,
  displayHeight,
  currentCanvasWidth,
  currentCanvasHeight,
  currentRevisionId,
  currentRevisionNumber,
  activeLayer,
  assetUrlMap,
  assetMetadataMap,
  activeTool,
  brushSize,
  brushMode,
  isComparing,
  isComparingBeforeTurn = false,
  isEditingPaused,
  splitRatio,
  cropDockSlot,
  activeTask,
  splitCompare,
  editorSelection,
  docActions,
  textEditing,
  onCropCommit,
  onUpdateLayerTransform,
}: Readonly<StudioCanvasWorkspaceProps>) {
  const baseMaskUrl = editorSelection.selection?.mask_asset_id
    ? `/api/assets/${editorSelection.selection.mask_asset_id}`
    : null;
  const hideCommittedOverlay = activeTool === "brush" && Boolean(baseMaskUrl);

  const isAiProcessing = Boolean(
    activeTask && (activeTask.status === "queued" || activeTask.status === "running"),
  );
  const activeTaskToolName = activeTask?.tool_name ?? null;
  const activeTaskStatus = activeTask?.status ?? null;
  const activeTaskProgress = activeTask?.progress ?? null;
  const hasAttachedSelection = editorSelection.hasSelection && editorSelection.includeSelection;
  const layerCount = doc.layers?.length ?? 0;
  const aiProcessingMeta = useMemo<AiProcessingMeta | null>(() => {
    if (!isAiProcessing || !activeTaskToolName) return null;
    return {
      toolName: activeTaskToolName,
      status: activeTaskStatus === "queued" ? "queued" : "running",
      progress: activeTaskProgress,
      scope: resolveTaskScope(activeTaskToolName, hasAttachedSelection, activeLayer, layerCount),
    };
  }, [
    activeLayer,
    activeTaskProgress,
    activeTaskStatus,
    activeTaskToolName,
    hasAttachedSelection,
    isAiProcessing,
    layerCount,
  ]);

  return (
    <>
      <CanvasStage
        canvasWidth={
          splitCompare.showsSplit
            ? Math.max(splitCompare.parentCanvasWidth, currentCanvasWidth)
            : displayWidth
        }
        canvasHeight={
          splitCompare.showsSplit
            ? Math.max(splitCompare.parentCanvasHeight, currentCanvasHeight)
            : displayHeight
        }
        isAiProcessing={isAiProcessing}
        aiProcessingMeta={aiProcessingMeta}
        isComparingBeforeTurn={isComparingBeforeTurn}
        cropBarContainer={cropDockSlot}
        pendingSegmentPoint={editorSelection.pendingSegmentPoint}
        onDropImage={
          isEditingPaused
            ? undefined
            : (file) => void docActions.handleImportImageLayer(file, "drop")
        }
        onCropCommit={isEditingPaused ? undefined : onCropCommit}
        onStageClick={isEditingPaused ? undefined : docActions.handleStageClick}
        overlay={
          !isEditingPaused && textEditing.editingLayer ? (
            <TextEditOverlay
              key={textEditing.editingLayer.id}
              layer={textEditing.editingLayer}
              onChange={textEditing.updateDraft}
              onCommit={() => textEditing.finish(true)}
              onCancel={() => textEditing.finish(false)}
            />
          ) : null
        }
      >
        {splitCompare.showsSplit && splitCompare.splitParentDocument ? (
          <>
            <LayerRenderer
              key="split-left"
              layers={splitCompare.splitParentDocument.layers || []}
              canvasWidth={splitCompare.parentCanvasWidth}
              canvasHeight={splitCompare.parentCanvasHeight}
              assetUrlMap={splitCompare.parentAssetUrlMap}
              assetMetadataMap={splitCompare.parentAssetMetadataMap}
              clipRect={splitCompare.splitLeftClip}
              interactive={false}
            />
            <LayerRenderer
              key="split-right"
              layers={doc.layers || []}
              canvasWidth={currentCanvasWidth}
              canvasHeight={currentCanvasHeight}
              assetUrlMap={assetUrlMap}
              assetMetadataMap={assetMetadataMap}
              clipRect={splitCompare.splitRightClip}
              interactive={false}
            />
          </>
        ) : (
          <>
            <LayerRenderer
              key="main"
              layers={displayLayers}
              canvasWidth={displayWidth}
              canvasHeight={displayHeight}
              assetUrlMap={assetUrlMap}
              assetMetadataMap={assetMetadataMap}
              editingLayerId={textEditing.editingLayerId}
              interactive={!isEditingPaused && !isComparing}
              onUpdateLayerTransform={
                isComparing || isEditingPaused ? undefined : onUpdateLayerTransform
              }
              onEditTextLayer={isEditingPaused ? undefined : textEditing.startEditing}
            />
            {!isEditingPaused && !hideCommittedOverlay && (
              <CommittedSelectionOverlay
                url={baseMaskUrl}
                width={currentCanvasWidth}
                height={currentCanvasHeight}
              />
            )}
            {!isEditingPaused && (
              <BrushMaskLayer
                ref={editorSelection.brushRef}
                enabled={activeTool === "brush"}
                canvasWidth={currentCanvasWidth}
                canvasHeight={currentCanvasHeight}
                brushSize={brushSize}
                isErasing={brushMode === "erase"}
                baseMaskUrl={baseMaskUrl}
                hoverPreviewCanvas={editorSelection.samHoverPreview.previewCanvas}
                hoverPreviewRevision={editorSelection.samHoverPreview.previewRevision}
                hoverPreviewWidth={editorSelection.samHoverPreview.previewSize?.width}
                hoverPreviewHeight={editorSelection.samHoverPreview.previewSize?.height}
                hoverPreviewTransform={activeLayer?.transform}
                onHoverPoint={(pt) => {
                  if (!activeLayer) return;
                  const mapped = canvasToLayerPoint(activeLayer, pt);
                  editorSelection.samHoverPreview.predictHoverPoint(mapped.x, mapped.y);
                }}
                onHoverLeave={editorSelection.samHoverPreview.clearPreview}
                onPointClick={editorSelection.handleSelectionPointClick}
                onHistoryChange={editorSelection.handleSelectionHistoryChange}
              />
            )}
          </>
        )}
      </CanvasStage>

      <SplitCompareOverlay
        showsSplit={splitCompare.showsSplit}
        isLoading={splitCompare.isSplitLoading}
        parentRevisionNumber={splitCompare.parentRevisionNumber}
        currentRevisionNumber={currentRevisionNumber}
        originalRevisionId={splitCompare.originalRevisionId}
        currentRevisionId={currentRevisionId}
        activeSplitLeftRevisionId={splitCompare.activeSplitLeftRevisionId}
        splitOptions={splitCompare.splitOptions}
        splitRatio={splitRatio}
        onSelectRevision={splitCompare.openSplitForRevision}
        onDividerPointerDown={splitCompare.handleDividerPointerDown}
        onDividerPointerMove={splitCompare.handleDividerPointerMove}
        onDividerPointerUp={splitCompare.handleDividerPointerUp}
        onDividerKeyDown={splitCompare.handleDividerKeyDown}
      />
    </>
  );
}
