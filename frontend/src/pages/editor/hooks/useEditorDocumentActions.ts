import { useQueryClient } from "@tanstack/react-query";
import type Konva from "konva";
import { useCallback, useEffect, useMemo, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  selectCandidateApiSessionsSessionIdSelectCandidatePost,
  updateSessionApiSessionsSessionIdPatch,
  uploadAssetApiAssetsUploadPost,
} from "../../../api/generated/sdk.gen";
import type {
  AssetResponse,
  ColorAdjustments,
  LayerDocument,
  LayerNode,
  SessionDetailResponse,
  Transform2D,
} from "../../../api/generated/types.gen";
import type { CandidateItem } from "../../../features/canvas/CandidateDrawer";
import type { EditorToastTone } from "../../../features/canvas/EditorToastBanner";
import type { useDocumentHistory } from "../../../features/canvas/useDocumentHistory";
import type { ExportSingleOptions } from "../../../features/export/ExportModal";
import { resolveErrorMessage } from "../../../i18n/errorMessage";
import { useViewportStore } from "../../../stores/useViewportStore";
import {
  executeBatchExportZip,
  executeSingleExport,
  extractClipboardImageFile,
  isInputFocused,
} from "../helpers/exportDownload";

const SUPPORTED_IMAGE_MIME_TYPES = new Set(["image/jpeg", "image/png", "image/webp"]);
const MAX_IMAGE_IMPORT_BYTES = 20 * 1024 * 1024;

export interface UseEditorDocumentActionsOptions {
  sessionId: string;
  doc: LayerDocument;
  activeLayer: LayerNode | null;
  candidateAssetIds: string[];
  isEditingPaused: boolean;
  isTextEditing: boolean;
  hasRevisionConflict: boolean;
  history: Pick<
    ReturnType<typeof useDocumentHistory>,
    | "pushDocument"
    | "previewColor"
    | "commitPreview"
    | "resetColor"
    | "updateLayerTransform"
    | "setLayerOpacity"
    | "toggleLayerVisibility"
    | "setLayerLocked"
    | "setLayerBlendMode"
    | "setLayerMask"
    | "addRasterLayer"
    | "updateTextLayer"
  > &
    Partial<
      Pick<ReturnType<typeof useDocumentHistory>, "previewLayerOpacity" | "previewLayerTransform">
    >;
  startCreatingText: (point: { x: number; y: number }, w: number, h: number) => void;
  showNotice: (text: string, tone?: EditorToastTone) => void;
}

export interface UseEditorDocumentActionsResult {
  candidateList: CandidateItem[];
  activeCandidateId: string | null;
  revealCandidates: () => void;
  hideCandidates: () => void;
  isExportModalOpen: boolean;
  openExportModal: () => void;
  closeExportModal: () => void;
  handleImportImageLayer: (file: File, source?: "picker" | "drop" | "paste") => Promise<void>;
  handlePreviewAdjustments: (adj: ColorAdjustments) => void;
  handleCommitAdjustments: () => void;
  handleResetAdjustments: () => void;
  handlePreviewLayerOpacity: (layerId: string, opacity: number) => void;
  handlePreviewLayerTransform: (layerId: string, transform: Transform2D) => void;
  handleCommitLayerPreview: () => void;
  handleUpdateLayer: (layerId: string, partial: Partial<LayerNode>) => void;
  handleStageClick: (event: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => void;
  handleRenameTitle: (nextTitle: string) => Promise<void>;
  handleSelectCandidate: (cand: CandidateItem) => void;
  handleInsertCandidate: (cand: CandidateItem) => void;
  handleExportSingle: (options: ExportSingleOptions) => Promise<void>;
  handleExportBatchZip: () => Promise<number>;
}

export function useEditorDocumentActions({
  sessionId,
  doc,
  activeLayer,
  candidateAssetIds,
  isEditingPaused,
  isTextEditing,
  hasRevisionConflict,
  history,
  startCreatingText,
  showNotice,
}: Readonly<UseEditorDocumentActionsOptions>): UseEditorDocumentActionsResult {
  const { t } = useTranslation();
  const queryCache = useQueryClient();
  const activeTool = useViewportStore((state) => state.activeTool);
  const setSelectedLayerId = useViewportStore((state) => state.setSelectedLayerId);

  const [isExportModalOpen, setIsExportModalOpen] = useState(false);
  const [showCandidates, setShowCandidates] = useState(true);
  const [activeCandidateId, setActiveCandidateId] = useState<string | null>(null);

  const revealCandidates = useCallback(() => setShowCandidates(true), []);
  const hideCandidates = useCallback(() => setShowCandidates(false), []);
  const openExportModal = useCallback(() => setIsExportModalOpen(true), []);
  const closeExportModal = useCallback(() => setIsExportModalOpen(false), []);

  const candidateList = useMemo<CandidateItem[]>(
    () => (showCandidates ? candidateAssetIds.map((id) => ({ id, url: `/api/assets/${id}` })) : []),
    [candidateAssetIds, showCandidates],
  );

  const handleImportImageLayer = useCallback(
    async (file: File, source: "picker" | "drop" | "paste" = "picker") => {
      if (!sessionId) return;
      if (!SUPPORTED_IMAGE_MIME_TYPES.has(file.type)) {
        showNotice(t("errors.upload.unsupported_type"), "error");
        return;
      }
      if (file.size > MAX_IMAGE_IMPORT_BYTES) {
        showNotice(t("errors.upload.too_large", { limit_mb: 20 }), "error");
        return;
      }
      try {
        const result = await uploadAssetApiAssetsUploadPost({
          body: { file: file as unknown as string },
          throwOnError: true as const,
        });
        const asset = result.data as unknown as AssetResponse | undefined;
        if (!asset) return;
        const newLayerId = history.addRasterLayer({
          assetId: asset.id,
          name: file.name || t("inspector.importImageLayer"),
          assetWidth: asset.width,
          assetHeight: asset.height,
        });
        setSelectedLayerId(newLayerId);
        if (source === "paste") {
          showNotice(t("editor.pasteImportSuccess"), "status");
        } else {
          showNotice("");
        }
      } catch (error: unknown) {
        showNotice(resolveErrorMessage(error, "editor.taskFailed"), "error");
      }
    },
    [history, sessionId, setSelectedLayerId, showNotice, t],
  );

  useEffect(() => {
    if (isEditingPaused || isTextEditing || isExportModalOpen || hasRevisionConflict) {
      return;
    }

    const handlePaste = (event: ClipboardEvent) => {
      if (isInputFocused(event.target) || isInputFocused(document.activeElement)) return;
      const imageFile = extractClipboardImageFile(event);
      if (!imageFile) return;
      event.preventDefault();
      void handleImportImageLayer(imageFile, "paste");
    };

    window.addEventListener("paste", handlePaste);
    return () => window.removeEventListener("paste", handlePaste);
  }, [
    handleImportImageLayer,
    hasRevisionConflict,
    isEditingPaused,
    isExportModalOpen,
    isTextEditing,
  ]);

  const handlePreviewAdjustments = useCallback(
    (newAdjustments: ColorAdjustments) => {
      if (activeLayer?.id) {
        history.previewColor(activeLayer.id, newAdjustments);
      }
    },
    [activeLayer?.id, history],
  );

  const handleCommitAdjustments = useCallback(() => {
    history.commitPreview();
  }, [history]);

  const handleResetAdjustments = useCallback(() => {
    if (activeLayer?.id) {
      history.resetColor(activeLayer.id);
    }
  }, [activeLayer?.id, history]);

  const handlePreviewLayerOpacity = useCallback(
    (layerId: string, opacity: number) => {
      if (history.previewLayerOpacity) {
        history.previewLayerOpacity(layerId, opacity);
      } else {
        history.setLayerOpacity(layerId, opacity);
      }
    },
    [history],
  );

  const handlePreviewLayerTransform = useCallback(
    (layerId: string, transform: Transform2D) => {
      if (history.previewLayerTransform) {
        history.previewLayerTransform(layerId, transform);
      } else {
        history.updateLayerTransform(layerId, transform);
      }
    },
    [history],
  );

  const handleCommitLayerPreview = useCallback(() => {
    history.commitPreview();
  }, [history]);

  const handleUpdateLayer = useCallback(
    (layerId: string, partial: Partial<LayerNode>) => {
      if (partial.opacity !== undefined) history.setLayerOpacity(layerId, partial.opacity);
      if (partial.visible !== undefined) history.toggleLayerVisibility(layerId);
      if (partial.locked !== undefined) history.setLayerLocked(layerId, partial.locked);
      if (partial.transform) history.updateLayerTransform(layerId, partial.transform);
      if (partial.text_content !== undefined) {
        history.updateTextLayer(layerId, { text_content: partial.text_content });
      }
      if (partial.font_family !== undefined) {
        history.updateTextLayer(layerId, { font_family: partial.font_family });
      }
      if (partial.font_size !== undefined) {
        history.updateTextLayer(layerId, { font_size: partial.font_size });
      }
      if (partial.font_color !== undefined) {
        history.updateTextLayer(layerId, { font_color: partial.font_color });
      }
      if (partial.blend_mode !== undefined) history.setLayerBlendMode(layerId, partial.blend_mode);
      if (partial.mask_asset_id !== undefined) {
        history.setLayerMask(
          layerId,
          partial.mask_asset_id ?? null,
          partial.mask_inverted ?? false,
        );
      }
    },
    [history],
  );

  const handleStageClick = useCallback(
    (event: Konva.KonvaEventObject<MouseEvent | TouchEvent>) => {
      if (activeTool !== "text" || isTextEditing) return;
      const point = event.target.getStage()?.getRelativePointerPosition();
      if (!point) return;
      startCreatingText(point, doc.canvas_width || 1080, doc.canvas_height || 1080);
    },
    [activeTool, doc.canvas_height, doc.canvas_width, isTextEditing, startCreatingText],
  );

  const handleRenameTitle = useCallback(
    async (nextTitle: string) => {
      if (!sessionId) return;
      try {
        const res = await updateSessionApiSessionsSessionIdPatch({
          path: { session_id: sessionId },
          body: { title: nextTitle },
          throwOnError: true as const,
        });
        const updated = res.data as unknown as SessionDetailResponse | undefined;
        if (updated) {
          queryCache.setQueryData(["session", sessionId], updated);
        }
      } catch (error: unknown) {
        showNotice(resolveErrorMessage(error, "editor.renameFailed"), "error");
      }
    },
    [queryCache, sessionId, showNotice],
  );

  const applyCandidate = useCallback(
    async (cand: CandidateItem, mode: "replace" | "insert_layer") => {
      if (!sessionId) return;
      try {
        const result = await selectCandidateApiSessionsSessionIdSelectCandidatePost({
          path: { session_id: sessionId },
          body: { asset_id: cand.id, mode },
          throwOnError: true as const,
        });
        const sessionData = result.data as unknown as SessionDetailResponse | undefined;
        if (sessionData?.document) {
          history.pushDocument(sessionData.document);
          setSelectedLayerId(sessionData.document.active_layer_id || null);
        }
        setActiveCandidateId(cand.id);
        showNotice("");
        if (sessionData) {
          queryCache.setQueryData(["session", sessionId], sessionData);
          void queryCache.invalidateQueries({ queryKey: ["revisions", sessionId] });
          void queryCache.invalidateQueries({ queryKey: ["revision-tree", sessionId] });
        }
      } catch (error: unknown) {
        showNotice(resolveErrorMessage(error, "editor.candidateSelectFailed"), "error");
      }
    },
    [history, queryCache, sessionId, setSelectedLayerId, showNotice],
  );

  const handleSelectCandidate = useCallback(
    (cand: CandidateItem) => {
      void applyCandidate(cand, "replace");
    },
    [applyCandidate],
  );

  const handleInsertCandidate = useCallback(
    (cand: CandidateItem) => {
      void applyCandidate(cand, "insert_layer");
    },
    [applyCandidate],
  );

  const handleExportSingle = useCallback(
    async (options: ExportSingleOptions) => {
      if (!sessionId) throw new Error(t("editor.exportFailed"));
      await executeSingleExport(sessionId, options, t("editor.exportFailed"));
    },
    [sessionId, t],
  );

  const handleExportBatchZip = useCallback(async (): Promise<number> => {
    if (!sessionId) throw new Error(t("editor.batchExportFailed"));
    return executeBatchExportZip(sessionId, candidateAssetIds, t("editor.batchExportFailed"));
  }, [candidateAssetIds, sessionId, t]);

  return {
    candidateList,
    activeCandidateId,
    revealCandidates,
    hideCandidates,
    isExportModalOpen,
    openExportModal,
    closeExportModal,
    handleImportImageLayer,
    handlePreviewAdjustments,
    handleCommitAdjustments,
    handleResetAdjustments,
    handlePreviewLayerOpacity,
    handlePreviewLayerTransform,
    handleCommitLayerPreview,
    handleUpdateLayer,
    handleStageClick,
    handleRenameTitle,
    handleSelectCandidate,
    handleInsertCandidate,
    handleExportSingle,
    handleExportBatchZip,
  };
}
