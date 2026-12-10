import { useQuery, useQueryClient } from "@tanstack/react-query";
import { AlertCircle, ArrowLeft } from "lucide-react";
import { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import { Link, useNavigate, useParams } from "react-router";
import {
  getSessionApiSessionsSessionIdGet,
  getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet,
} from "../../api/generated/sdk.gen";
import type {
  AssetMetadata,
  LayerDocument,
  RevisionDetailResponse,
  SessionDetailResponse,
} from "../../api/generated/types.gen";
import { FullScreenLoader } from "../../components/ui/FullScreenLoader";
import { ProviderCapabilityBadge } from "../../features/agent-bar/ProviderCapabilityBadge";
import { VersionConflictModal } from "../../features/canvas/VersionConflictModal";
import {
  resolveCompareDocument,
  useBeforeUnloadGuard,
  useDocumentHistory,
} from "../../features/canvas/useDocumentHistory";
import { useTextEditing } from "../../features/canvas/useTextEditing";
import { StudioCommandPalette } from "../../features/command-palette/StudioCommandPalette";

const ShortcutCheatsheetModal = lazy(
  () => import("../../features/command-palette/ShortcutCheatsheetModal"),
);
import { ExportModal } from "../../features/export/ExportModal";
import { Inspector } from "../../features/inspector/Inspector";
import { BottomBar } from "../../features/layout/BottomBar";
import { Toolbox } from "../../features/layout/Toolbox";
import { TopNav } from "../../features/layout/TopNav";
import { useMediaQuery } from "../../hooks/useMediaQuery";
import { useViewportStore } from "../../stores/useViewportStore";
import { CompareFloatingIsland } from "./components/CompareFloatingIsland";
import { StudioBottomDock } from "./components/StudioBottomDock";
import { StudioCanvasWorkspace } from "./components/StudioCanvasWorkspace";
import { buildAssetMetadataMap, buildParentAssetUrlMap } from "./helpers/splitCompareGeometry";
import {
  type TurnRevisionRange,
  resolvePlanRevisionRange,
  resolveSingleRevisionRange,
  resolveTurnRevisionRange,
} from "./helpers/turnRevisionHelpers";
import { type AiEditCompletionHint, useEditorAgentSession } from "./hooks/useEditorAgentSession";
import { useEditorDocumentActions } from "./hooks/useEditorDocumentActions";
import { useEditorNotices } from "./hooks/useEditorNotices";
import { useEditorSelection } from "./hooks/useEditorSelection";
import { useSplitCompare } from "./hooks/useSplitCompare";
import { useStudioCommands } from "./hooks/useStudioCommands";
import { useStudioShortcuts } from "./useStudioShortcuts";

/** Honest placeholder used only before the server document has loaded. */
const EMPTY_DOCUMENT: LayerDocument = {
  schema_version: "1.0",
  canvas_width: 1080,
  canvas_height: 1080,
  active_layer_id: null,
  layers: [],
};

function StudioEditor({
  session,
  sessionId,
}: {
  session: SessionDetailResponse;
  sessionId: string;
}) {
  const navigate = useNavigate();
  const queryCache = useQueryClient();
  const { t } = useTranslation();

  const selectedLayerId = useViewportStore((state) => state.selectedLayerId);
  const setSelectedLayerId = useViewportStore((state) => state.setSelectedLayerId);
  const zoomIn = useViewportStore((state) => state.zoomIn);
  const zoomOut = useViewportStore((state) => state.zoomOut);
  const zoomTo = useViewportStore((state) => state.zoomTo);
  const zoomToFit = useViewportStore((state) => state.zoomToFit);
  const isComparing = useViewportStore((state) => state.isComparing);
  const setIsComparing = useViewportStore((state) => state.setIsComparing);
  const isSplitView = useViewportStore((state) => state.isSplitView);
  const splitRatio = useViewportStore((state) => state.splitRatio);
  const activeTool = useViewportStore((state) => state.activeTool);
  const setActiveTool = useViewportStore((state) => state.setActiveTool);
  const brushSize = useViewportStore((state) => state.brushSize);
  const setBrushSize = useViewportStore((state) => state.setBrushSize);
  const brushMode = useViewportStore((state) => state.brushMode);

  const [cropDockSlot, setCropDockSlot] = useState<HTMLDivElement | null>(null);
  const [activeOverlay, setActiveOverlay] = useState<
    "none" | "commandPalette" | "shortcuts" | "inspector"
  >("none");
  const [hasOpenedShortcutsModal, setHasOpenedShortcutsModal] = useState(false);
  const [agentFocusSeq, setAgentFocusSeq] = useState(0);
  const modalReturnFocusRef = useRef<HTMLElement | null>(null);
  const isWideViewport = useMediaQuery("(min-width: 900px)", true);
  const isNarrowViewport = !isWideViewport;
  const inspectorToggleRef = useRef<HTMLButtonElement>(null);
  const restoreFocusRafRef = useRef<number | null>(null);
  const [comparePreviewRevisionId, setComparePreviewRevisionId] = useState<string | null>(null);
  const [isRevertingPending, setIsRevertingPending] = useState(false);
  const [pendingPostAi, setPendingPostAi] = useState<{
    revisionId?: string | null;
    messageId?: string | null;
    planId?: string | null;
    capturedAtRevisionId: string | null;
  } | null>(null);
  const currentRevisionIdRef = useRef<string | null>(session.current_revision_id ?? null);
  currentRevisionIdRef.current = session.current_revision_id ?? null;
  const currentSessionIdRef = useRef(sessionId);
  currentSessionIdRef.current = sessionId;
  const isRevertingRef = useRef(false);
  const wasAiBusyRef = useRef(false);
  const wasDrawerExpandedRef = useRef(false);

  const history = useDocumentHistory({
    initialDocument: session.document || EMPTY_DOCUMENT,
    sessionId,
    serverRevisionId: session.current_revision_id ?? null,
    serverDocument: session.document ?? null,
    suspended: isSplitView,
    onPersistSuccess: (updatedSession) => {
      queryCache.setQueryData(["session", sessionId], updatedSession);
      void queryCache.invalidateQueries({ queryKey: ["revisions", sessionId] });
      void queryCache.invalidateQueries({ queryKey: ["revision-tree", sessionId] });
    },
    onPersistError: () => {
      void queryCache.invalidateQueries({ queryKey: ["session", sessionId] });
    },
  });

  const { document: doc } = history;
  useBeforeUnloadGuard(history.isDirty || history.persistError !== null);

  useEffect(() => {
    if (!selectedLayerId && doc.layers && doc.layers.length > 0) {
      const firstId = doc.layers[0]?.id;
      if (firstId) setSelectedLayerId(firstId);
    }
  }, [selectedLayerId, doc.layers, setSelectedLayerId]);

  const comparePreviewQuery = useQuery<RevisionDetailResponse>({
    queryKey: ["revision", sessionId, comparePreviewRevisionId],
    queryFn: async () => {
      const res = await getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet({
        path: {
          session_id: sessionId,
          revision_id: comparePreviewRevisionId as string,
        },
        throwOnError: true as const,
      });
      return res.data as unknown as RevisionDetailResponse;
    },
    enabled: Boolean(sessionId && comparePreviewRevisionId && !isSplitView),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });

  const activeComparePreview =
    comparePreviewRevisionId && !isSplitView ? (comparePreviewQuery.data ?? null) : null;
  const isComparingBeforeTurn = Boolean(comparePreviewRevisionId && !isSplitView);

  const displayDocument = activeComparePreview?.document
    ? activeComparePreview.document
    : resolveCompareDocument(doc, session.original_document, isComparing);
  const displayLayers = useMemo(() => displayDocument.layers || [], [displayDocument.layers]);
  const displayWidth = displayDocument.canvas_width || 1080;
  const displayHeight = displayDocument.canvas_height || 1080;
  const currentCanvasWidth = doc.canvas_width || 1080;
  const currentCanvasHeight = doc.canvas_height || 1080;
  const currentRevisionSummary = session.current_revision ?? null;
  const parentRevisionId = currentRevisionSummary?.parent_revision_id ?? null;
  const currentRevisionNumber = currentRevisionSummary?.revision_number ?? null;
  const isEditingPaused = isSplitView || isComparingBeforeTurn || isRevertingPending;

  const currentDocAssetIds = useMemo(() => {
    const ids = new Set<string>();
    for (const layer of doc.layers || []) {
      if (layer.asset_id) ids.add(layer.asset_id);
      if (layer.mask_asset_id) ids.add(layer.mask_asset_id);
    }
    return ids;
  }, [doc.layers]);

  const assetUrlMap = useMemo(() => {
    const map: Record<string, string> = {};
    if (!sessionId) return map;
    for (const layer of doc.layers || []) {
      if (layer.asset_id) map[layer.asset_id] = `/api/assets/${layer.asset_id}`;
      if (layer.mask_asset_id) map[layer.mask_asset_id] = `/api/assets/${layer.mask_asset_id}`;
    }
    if (displayLayers !== doc.layers) {
      for (const layer of displayLayers) {
        if (layer.asset_id && !map[layer.asset_id]) {
          map[layer.asset_id] = `/api/assets/${layer.asset_id}`;
        }
        if (layer.mask_asset_id && !map[layer.mask_asset_id]) {
          map[layer.mask_asset_id] = `/api/assets/${layer.mask_asset_id}`;
        }
      }
    }
    return map;
  }, [doc.layers, displayLayers, sessionId]);

  const effectiveAssetUrlMap = useMemo(() => {
    if (!activeComparePreview?.document || !comparePreviewRevisionId) {
      return assetUrlMap;
    }
    const parentUrls = buildParentAssetUrlMap(
      activeComparePreview.document.layers,
      sessionId,
      comparePreviewRevisionId,
    );
    const merged: Record<string, string> = { ...assetUrlMap };
    for (const [assetId, url] of Object.entries(parentUrls)) {
      if (!currentDocAssetIds.has(assetId)) {
        merged[assetId] = url;
      }
    }
    return merged;
  }, [
    activeComparePreview?.document,
    assetUrlMap,
    comparePreviewRevisionId,
    currentDocAssetIds,
    sessionId,
  ]);
  const assetMetadataMap = useMemo(() => {
    const map: Record<string, AssetMetadata> = {};
    for (const metadata of session.asset_metadata || []) {
      map[metadata.id] = metadata;
    }
    return map;
  }, [session.asset_metadata]);
  const effectiveAssetMetadataMap = useMemo(
    () =>
      activeComparePreview
        ? {
            ...assetMetadataMap,
            ...buildAssetMetadataMap(activeComparePreview.asset_metadata),
          }
        : assetMetadataMap,
    [activeComparePreview, assetMetadataMap],
  );

  const layers = doc.layers || [];
  const activeLayer = layers.find((l) => l.id === selectedLayerId) || layers[0] || null;

  const textEditing = useTextEditing({
    document: doc,
    defaultName: t("canvas.defaultTextLayerName"),
    addTextLayer: history.addTextLayer,
    updateTextLayer: history.updateTextLayer,
    removeEmptyTextLayer: history.removeEmptyTextLayer,
    commitPreview: history.commitPreview,
    discardPreview: history.discardPreview,
  });

  const notices = useEditorNotices({ addRasterLayer: history.addRasterLayer });
  const splitCompare = useSplitCompare({
    sessionId,
    currentRevisionId: session.current_revision_id ?? null,
    parentRevisionId,
    showNotice: notices.showNotice,
    resetHistoryForBranchSwitch: history.resetHistoryForBranchSwitch,
  });
  const editorSelection = useEditorSelection({
    sessionId,
    currentRevisionId: session.current_revision_id ?? null,
    activeLayer,
    isEditingPaused,
    showNotice: notices.showNotice,
  });
  const docActions = useEditorDocumentActions({
    sessionId,
    doc,
    activeLayer,
    candidateAssetIds: session.candidate_asset_ids || [],
    isEditingPaused,
    isTextEditing: Boolean(textEditing.editingLayerId),
    hasRevisionConflict: history.revisionConflict !== null,
    history,
    startCreatingText: textEditing.startCreating,
    showNotice: notices.showNotice,
  });
  const handleAiEditCompleted = useCallback((hint: AiEditCompletionHint) => {
    if (hint.drawerExpanded) return;
    setPendingPostAi((prev) => {
      const isSameTurn =
        prev &&
        ((hint.messageId && prev.messageId === hint.messageId) ||
          (hint.planId && prev.planId === hint.planId) ||
          (!hint.messageId && !hint.planId));
      if (isSameTurn && prev) {
        return {
          messageId: hint.messageId ?? prev.messageId,
          planId: hint.planId ?? prev.planId,
          revisionId: hint.revisionId ?? prev.revisionId,
          capturedAtRevisionId: prev.capturedAtRevisionId,
        };
      }
      return {
        revisionId: hint.revisionId,
        messageId: hint.messageId,
        planId: hint.planId,
        capturedAtRevisionId: currentRevisionIdRef.current,
      };
    });
  }, []);

  const agentSession = useEditorAgentSession({
    sessionId,
    hasSelection: editorSelection.hasSelection,
    includeSelection: editorSelection.includeSelection,
    isEditingPaused,
    showNotice: notices.showNotice,
    setRecoverableAssetIds: notices.setRecoverableAssetIds,
    onCandidatesProduced: docActions.revealCandidates,
    onAiEditCompleted: handleAiEditCompleted,
    getLastSavedRevisionId: history.getLastSavedRevisionId,
  });

  const prefetchedAssetUrlsRef = useRef<Set<string>>(new Set());

  const prefetchRevision = useCallback(
    (revisionId: string) => {
      if (!sessionId || !revisionId) return;
      void queryCache
        .prefetchQuery({
          queryKey: ["revision", sessionId, revisionId],
          queryFn: async () => {
            const res = await getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet({
              path: { session_id: sessionId, revision_id: revisionId },
              throwOnError: true as const,
            });
            return res.data as unknown as RevisionDetailResponse;
          },
          staleTime: Number.POSITIVE_INFINITY,
        })
        .then(() => {
          const cached = queryCache.getQueryData<RevisionDetailResponse>([
            "revision",
            sessionId,
            revisionId,
          ]);
          const parentLayers = cached?.document?.layers;
          if (!parentLayers?.length || typeof Image === "undefined") return;
          const parentUrls = buildParentAssetUrlMap(parentLayers, sessionId, revisionId);
          for (const [assetId, url] of Object.entries(parentUrls)) {
            if (currentDocAssetIds.has(assetId)) continue;
            if (prefetchedAssetUrlsRef.current.has(url)) continue;
            prefetchedAssetUrlsRef.current.add(url);
            const img = new Image();
            img.src = url;
            void img.decode?.().catch(() => {});
          }
        })
        .catch(() => {});
    },
    [currentDocAssetIds, queryCache, sessionId],
  );

  const handleHoldCompareStart = useCallback(
    (revisionId: string) => {
      if (isSplitView || isRevertingRef.current || !revisionId) return;
      setComparePreviewRevisionId(revisionId);
    },
    [isSplitView],
  );

  const handleHoldCompareEnd = useCallback(() => {
    setComparePreviewRevisionId(null);
  }, []);

  useEffect(() => {
    if (isSplitView && comparePreviewRevisionId) {
      setComparePreviewRevisionId(null);
    }
  }, [isSplitView, comparePreviewRevisionId]);

  useEffect(() => {
    if (!comparePreviewRevisionId) return;
    const clearPreview = () => setComparePreviewRevisionId(null);
    const handleVisibilityChange = () => {
      if (document.hidden) clearPreview();
    };
    window.addEventListener("pointerup", clearPreview);
    window.addEventListener("pointercancel", clearPreview);
    window.addEventListener("blur", clearPreview);
    document.addEventListener("visibilitychange", handleVisibilityChange);
    return () => {
      window.removeEventListener("pointerup", clearPreview);
      window.removeEventListener("pointercancel", clearPreview);
      window.removeEventListener("blur", clearPreview);
      document.removeEventListener("visibilitychange", handleVisibilityChange);
    };
  }, [comparePreviewRevisionId]);

  useEffect(() => {
    void sessionId;
    prefetchedAssetUrlsRef.current.clear();
    setComparePreviewRevisionId(null);
    setPendingPostAi(null);
  }, [sessionId]);

  const postAiResult = useMemo<TurnRevisionRange | null>(() => {
    if (!pendingPostAi) return null;
    if (pendingPostAi.messageId) {
      const matchedMsg = agentSession.messages.find((m) => m.id === pendingPostAi.messageId);
      if (matchedMsg) {
        const linkedPlan =
          agentSession.activePlan &&
          (matchedMsg.plan_id === agentSession.activePlan.id ||
            matchedMsg.plan?.id === agentSession.activePlan.id)
            ? agentSession.activePlan
            : (matchedMsg.plan ?? null);
        const range = resolveTurnRevisionRange(matchedMsg, linkedPlan, splitCompare.revisions);
        if (range) return range;
      }
    }
    if (pendingPostAi.planId) {
      const matchedPlan =
        agentSession.activePlan?.id === pendingPostAi.planId
          ? agentSession.activePlan
          : (agentSession.messages.find(
              (m) => m.plan_id === pendingPostAi.planId || m.plan?.id === pendingPostAi.planId,
            )?.plan ?? null);
      const range = resolvePlanRevisionRange(matchedPlan, splitCompare.revisions);
      if (range) return range;
    }
    if (pendingPostAi.revisionId) {
      const range = resolveSingleRevisionRange(pendingPostAi.revisionId, splitCompare.revisions);
      if (range) return range;
    }
    const currentRevId = session.current_revision_id ?? null;
    if (currentRevId && currentRevId !== pendingPostAi.capturedAtRevisionId) {
      return resolveSingleRevisionRange(currentRevId, splitCompare.revisions);
    }
    return null;
  }, [
    agentSession.activePlan,
    agentSession.messages,
    pendingPostAi,
    session.current_revision_id,
    splitCompare.revisions,
  ]);

  const latestTurnBeforeRevisionId = useMemo(() => {
    for (let i = agentSession.messages.length - 1; i >= 0; i -= 1) {
      const msg = agentSession.messages[i];
      if (msg.role !== "assistant") continue;
      const linkedPlan =
        agentSession.activePlan &&
        (msg.plan_id === agentSession.activePlan.id || msg.plan?.id === agentSession.activePlan.id)
          ? agentSession.activePlan
          : (msg.plan ?? null);
      const range = resolveTurnRevisionRange(msg, linkedPlan, splitCompare.revisions);
      if (range) return range.beforeRevisionId;
    }
    return null;
  }, [agentSession.activePlan, agentSession.messages, splitCompare.revisions]);

  useEffect(() => {
    if (latestTurnBeforeRevisionId) {
      prefetchRevision(latestTurnBeforeRevisionId);
    }
  }, [latestTurnBeforeRevisionId, prefetchRevision]);

  const isActiveTaskRunning = Boolean(
    agentSession.activeTask &&
      (agentSession.activeTask.status === "queued" || agentSession.activeTask.status === "running"),
  );
  const isAiBusy = agentSession.isSubmittingTurn || isActiveTaskRunning;

  useEffect(() => {
    const startedNewAiWork = !wasAiBusyRef.current && isAiBusy;
    const openedDrawer = !wasDrawerExpandedRef.current && agentSession.effectiveDrawerExpanded;
    wasAiBusyRef.current = isAiBusy;
    wasDrawerExpandedRef.current = agentSession.effectiveDrawerExpanded;

    if (!pendingPostAi || comparePreviewRevisionId !== null) return;
    if (history.isDirty || startedNewAiWork || openedDrawer) {
      setPendingPostAi(null);
    }
  }, [
    agentSession.effectiveDrawerExpanded,
    comparePreviewRevisionId,
    history.isDirty,
    isAiBusy,
    pendingPostAi,
  ]);

  const handleDismissPostAiResult = useCallback(() => {
    setComparePreviewRevisionId(null);
    setPendingPostAi(null);
  }, []);

  const handleZoomToFit = useCallback(() => {
    zoomToFit(currentCanvasWidth, currentCanvasHeight, window.innerWidth, window.innerHeight);
  }, [currentCanvasHeight, currentCanvasWidth, zoomToFit]);

  const handleBeforeBranchSwitch = useCallback(async () => {
    if (!history.isDirty && !history.isPersisting)
      return { proceed: true, expectedRevisionId: session.current_revision_id ?? null };
    const { flushed, revisionId } = await history.flushNow();
    return {
      proceed: flushed || window.confirm(t("versionTree.unsavedChangesConfirm")),
      expectedRevisionId: revisionId,
    };
  }, [history, session.current_revision_id, t]);

  const handleSafeRevertRevision = useCallback(
    async (revisionId: string) => {
      if (isRevertingRef.current || agentSession.isSubmittingTurn || isActiveTaskRunning) {
        return;
      }
      isRevertingRef.current = true;
      setIsRevertingPending(true);
      const targetSessionId = sessionId;
      try {
        const { proceed } = await handleBeforeBranchSwitch();
        if (!proceed || currentSessionIdRef.current !== targetSessionId) return;
        setComparePreviewRevisionId(null);
        await splitCompare.handleRevertRevision(revisionId);
        setPendingPostAi(null);
      } catch {
        // Error notice is handled by revertMutation.onError or flushNow
      } finally {
        isRevertingRef.current = false;
        setIsRevertingPending(false);
      }
    },
    [
      agentSession.isSubmittingTurn,
      handleBeforeBranchSwitch,
      isActiveTaskRunning,
      sessionId,
      splitCompare,
    ],
  );

  const handleRevisionTreeSwitch = useCallback(
    (updatedSession: SessionDetailResponse) => {
      setComparePreviewRevisionId(null);
      setPendingPostAi(null);
      queryCache.setQueryData(["session", sessionId], updatedSession);
      if (updatedSession.document) {
        history.resetHistoryForBranchSwitch(
          updatedSession.document,
          updatedSession.current_revision_id ?? null,
        );
      }
      void queryCache.invalidateQueries({ queryKey: ["revisions", sessionId] });
      void queryCache.invalidateQueries({ queryKey: ["revision-tree", sessionId] });
      void queryCache.invalidateQueries({ queryKey: ["selection", sessionId] });
    },
    [history, queryCache, sessionId],
  );

  const handleDrawerExpandedChange = agentSession.handleDrawerExpandedChange;
  const handleFocusAgentBar = useCallback(() => {
    if (isEditingPaused) return;
    handleDrawerExpandedChange(true);
    setAgentFocusSeq((seq) => seq + 1);
  }, [handleDrawerExpandedChange, isEditingPaused]);

  const hasBlockingModal =
    docActions.isExportModalOpen ||
    history.revisionConflict !== null ||
    Boolean(textEditing.editingLayerId);

  const isCommandPaletteOpen = !hasBlockingModal && activeOverlay === "commandPalette";
  const isShortcutsModalOpen = !hasBlockingModal && activeOverlay === "shortcuts";
  const isInspectorDrawerOpen =
    isNarrowViewport && !isEditingPaused && !hasBlockingModal && activeOverlay === "inspector";

  const captureModalReturnFocus = useCallback(() => {
    if (modalReturnFocusRef.current) return;
    const active = document.activeElement;
    if (active instanceof HTMLElement && !active.closest('dialog, [role="dialog"]')) {
      modalReturnFocusRef.current = active;
    }
  }, []);

  const cancelPendingFocusRestore = useCallback(() => {
    if (restoreFocusRafRef.current !== null) {
      cancelAnimationFrame(restoreFocusRafRef.current);
      restoreFocusRafRef.current = null;
    }
  }, []);

  useEffect(() => cancelPendingFocusRestore, [cancelPendingFocusRestore]);

  const handleToggleCommandPalette = useCallback(() => {
    if (hasBlockingModal) return;
    captureModalReturnFocus();
    cancelPendingFocusRestore();
    setActiveOverlay((cur) => (cur === "commandPalette" ? "none" : "commandPalette"));
  }, [cancelPendingFocusRestore, captureModalReturnFocus, hasBlockingModal]);

  const handleOpenCommandPalette = useCallback(() => {
    if (hasBlockingModal) return;
    captureModalReturnFocus();
    cancelPendingFocusRestore();
    setActiveOverlay("commandPalette");
  }, [cancelPendingFocusRestore, captureModalReturnFocus, hasBlockingModal]);

  const handleCloseCommandPalette = useCallback(() => {
    setActiveOverlay((cur) => (cur === "commandPalette" ? "none" : cur));
  }, []);

  const handleToggleShortcutsModal = useCallback(() => {
    if (hasBlockingModal) return;
    captureModalReturnFocus();
    cancelPendingFocusRestore();
    setHasOpenedShortcutsModal(true);
    setActiveOverlay((cur) => (cur === "shortcuts" ? "none" : "shortcuts"));
  }, [cancelPendingFocusRestore, captureModalReturnFocus, hasBlockingModal]);

  const handleOpenShortcutsModal = useCallback(() => {
    if (hasBlockingModal) return;
    captureModalReturnFocus();
    cancelPendingFocusRestore();
    setHasOpenedShortcutsModal(true);
    setActiveOverlay("shortcuts");
  }, [cancelPendingFocusRestore, captureModalReturnFocus, hasBlockingModal]);

  const handleCloseShortcutsModal = useCallback(() => {
    setActiveOverlay((cur) => (cur === "shortcuts" ? "none" : cur));
  }, []);

  const handleToggleInspector = useCallback(() => {
    if (isWideViewport || isEditingPaused || hasBlockingModal) return;
    cancelPendingFocusRestore();
    setActiveOverlay((cur) => (cur === "inspector" ? "none" : "inspector"));
  }, [cancelPendingFocusRestore, hasBlockingModal, isEditingPaused, isWideViewport]);

  const handleCloseInspectorDrawer = useCallback(() => {
    setActiveOverlay((cur) => (cur === "inspector" ? "none" : cur));
    cancelPendingFocusRestore();
    restoreFocusRafRef.current = requestAnimationFrame(() => {
      restoreFocusRafRef.current = null;
      inspectorToggleRef.current?.focus();
    });
  }, [cancelPendingFocusRestore]);

  const requestInspectorTab = editorSelection.requestInspectorTab;
  const handleRequestInspectorTab = useCallback(
    (tab: "adjustments" | "layers" | "ai" | "history") => {
      requestInspectorTab(tab);
      if (isNarrowViewport && !isEditingPaused && !hasBlockingModal) {
        cancelPendingFocusRestore();
        setActiveOverlay("inspector");
      }
    },
    [
      cancelPendingFocusRestore,
      hasBlockingModal,
      isEditingPaused,
      isNarrowViewport,
      requestInspectorTab,
    ],
  );

  useEffect(() => {
    if (hasBlockingModal) {
      cancelPendingFocusRestore();
      setActiveOverlay("none");
      return;
    }
    if (isWideViewport || isEditingPaused) {
      cancelPendingFocusRestore();
      setActiveOverlay((cur) => (cur === "inspector" ? "none" : cur));
    }
  }, [cancelPendingFocusRestore, hasBlockingModal, isEditingPaused, isWideViewport]);

  const isAgentModeDisabled =
    agentSession.isSubmittingTurn ||
    Boolean(
      agentSession.activeTask &&
        (agentSession.activeTask.status === "running" ||
          agentSession.activeTask.status === "queued"),
    );

  const studioCommands = useStudioCommands({
    isEditingPaused,
    isAgentModeDisabled,
    activeLayer,
    canUndo: history.canUndo && !isEditingPaused,
    canRedo: history.canRedo && !isEditingPaused,
    canOpenSplit: splitCompare.canOpenSplit,
    agentMode: agentSession.agentMode,
    onUndo: history.undo,
    onRedo: history.redo,
    onZoomToFit: handleZoomToFit,
    onToggleSplit: splitCompare.handleToggleSplit,
    onOpenExport: docActions.openExportModal,
    onRequestInspectorTab: handleRequestInspectorTab,
    onPreviewAdjustments: docActions.handlePreviewAdjustments,
    onCommitAdjustments: docActions.handleCommitAdjustments,
    onResetAdjustments: docActions.handleResetAdjustments,
    onSetAgentMode: agentSession.setAgentMode,
    onFocusAgentBar: handleFocusAgentBar,
    onOpenShortcuts: handleOpenShortcutsModal,
  });

  useStudioShortcuts({
    disabled:
      isEditingPaused ||
      isCommandPaletteOpen ||
      isShortcutsModalOpen ||
      (isNarrowViewport && isInspectorDrawerOpen) ||
      Boolean(textEditing.editingLayerId) ||
      docActions.isExportModalOpen ||
      history.revisionConflict !== null,
    commandPaletteDisabled:
      isCommandPaletteOpen ||
      isShortcutsModalOpen ||
      Boolean(textEditing.editingLayerId) ||
      docActions.isExportModalOpen ||
      history.revisionConflict !== null,
    shortcutsModalDisabled:
      isCommandPaletteOpen ||
      isShortcutsModalOpen ||
      Boolean(textEditing.editingLayerId) ||
      docActions.isExportModalOpen ||
      history.revisionConflict !== null,
    activeTool,
    activeLayer,
    brushSize,
    setActiveTool,
    setBrushSize,
    setIsComparing,
    zoomIn,
    zoomOut,
    zoomTo,
    onZoomToFit: handleZoomToFit,
    onDeleteLayer: history.deleteLayer,
    onUpdateLayerTransform: history.updateLayerTransform,
    onToggleCommandPalette: handleToggleCommandPalette,
    onToggleShortcutsModal: handleToggleShortcutsModal,
  });

  const saveStatus = history.persistError
    ? "failed"
    : history.isPersisting
      ? "saving"
      : history.isDirty
        ? null
        : "saved";

  return (
    <div className="relative w-screen h-screen overflow-hidden select-none bg-[var(--color-canvas-bg)]">
      <TopNav
        title={session.title || t("editor.studioSession")}
        saveStatus={saveStatus}
        onRetrySave={history.retryPersist}
        canUndo={history.canUndo && !isEditingPaused}
        canRedo={history.canRedo && !isEditingPaused}
        isConnected={agentSession.isConnected}
        connectionState={agentSession.connectionState}
        onRetryConnection={agentSession.retryConnection}
        revisions={splitCompare.revisions}
        currentRevisionId={session.current_revision_id ?? null}
        isRevisionsLoading={splitCompare.isRevisionsLoading}
        isRevisionsError={splitCompare.isRevisionsError}
        isReverting={splitCompare.isReverting || isRevertingPending}
        onBack={() => navigate("/workspace")}
        onUndo={history.undo}
        onRedo={history.redo}
        onOpenHistory={splitCompare.invalidateRevisions}
        onRevertRevision={
          isEditingPaused
            ? undefined
            : (revisionId) => {
                void handleSafeRevertRevision(revisionId);
              }
        }
        onCompareRevision={(revisionId) => splitCompare.openSplitForRevision(revisionId)}
        onRenameTitle={isEditingPaused ? undefined : docActions.handleRenameTitle}
        onExport={docActions.openExportModal}
        onOpenCommandPalette={handleOpenCommandPalette}
        isNarrowViewport={isNarrowViewport}
        isInspectorOpen={isInspectorDrawerOpen}
        onToggleInspector={isEditingPaused ? undefined : handleToggleInspector}
        inspectorToggleRef={inspectorToggleRef}
        providerBadge={<ProviderCapabilityBadge />}
      />

      {!isEditingPaused && <Toolbox />}

      <StudioCanvasWorkspace
        doc={doc}
        displayLayers={displayLayers}
        displayWidth={displayWidth}
        displayHeight={displayHeight}
        currentCanvasWidth={currentCanvasWidth}
        currentCanvasHeight={currentCanvasHeight}
        currentRevisionId={session.current_revision_id}
        currentRevisionNumber={currentRevisionNumber}
        activeLayer={activeLayer}
        assetUrlMap={effectiveAssetUrlMap}
        assetMetadataMap={effectiveAssetMetadataMap}
        activeTool={activeTool}
        brushSize={brushSize}
        brushMode={brushMode}
        isComparing={isComparing || isComparingBeforeTurn}
        isComparingBeforeTurn={isComparingBeforeTurn}
        isEditingPaused={isEditingPaused}
        splitRatio={splitRatio}
        cropDockSlot={cropDockSlot}
        activeTask={agentSession.activeTask}
        splitCompare={splitCompare}
        editorSelection={editorSelection}
        docActions={docActions}
        textEditing={textEditing}
        onCropCommit={history.cropCanvas}
        onUpdateLayerTransform={history.updateLayerTransform}
      />

      {!isEditingPaused && (
        <Inspector
          sessionId={sessionId}
          layers={layers}
          activeLayer={activeLayer}
          assetUrlMap={assetUrlMap}
          activeTask={agentSession.activeTask}
          selectionMaskId={editorSelection.selection?.mask_asset_id ?? null}
          canvasWidth={currentCanvasWidth}
          canvasHeight={currentCanvasHeight}
          currentRevisionId={session.current_revision_id ?? null}
          onBeforeBranchSwitch={handleBeforeBranchSwitch}
          onRevisionTreeSwitch={handleRevisionTreeSwitch}
          requestedTab={editorSelection.inspectorTabRequest}
          focusedAiTool={editorSelection.focusedAiTool}
          isDrawerMode={isNarrowViewport}
          isDrawerOpen={isInspectorDrawerOpen}
          onCloseDrawer={handleCloseInspectorDrawer}
          onPreviewAdjustments={docActions.handlePreviewAdjustments}
          onCommitAdjustments={docActions.handleCommitAdjustments}
          onResetAdjustments={docActions.handleResetAdjustments}
          onUpdateLayer={docActions.handleUpdateLayer}
          onPreviewLayerOpacity={docActions.handlePreviewLayerOpacity}
          onCommitLayerPreview={docActions.handleCommitLayerPreview}
          onReorderLayer={history.reorderLayer}
          onDeleteLayer={history.deleteLayer}
          onImportImageLayer={(file) => docActions.handleImportImageLayer(file, "picker")}
          onTaskAccepted={agentSession.seedActiveTask}
        />
      )}

      <StudioBottomDock
        sessionId={sessionId}
        activeTool={activeTool}
        isEditingPaused={isEditingPaused}
        notices={notices}
        docActions={docActions}
        editorSelection={editorSelection}
        agentSession={agentSession}
        agentFocusSeq={agentFocusSeq}
        onCropDockSlotRef={setCropDockSlot}
        onCompareRevision={(revisionId) => splitCompare.openSplitForRevision(revisionId)}
        onRevertRevision={(revisionId) => {
          void handleSafeRevertRevision(revisionId);
        }}
        revisions={splitCompare.revisions}
        currentRevisionId={session.current_revision_id ?? null}
        isSplitView={isSplitView}
        isReverting={splitCompare.isReverting || isRevertingPending}
        comparePreviewRevisionId={comparePreviewRevisionId}
        postAiResult={postAiResult}
        onDismissPostAiResult={handleDismissPostAiResult}
        onHoldCompareStart={handleHoldCompareStart}
        onHoldCompareEnd={handleHoldCompareEnd}
        onPrefetchRevision={prefetchRevision}
        layers={layers}
      />

      <BottomBar onZoomToFit={handleZoomToFit} onOpenShortcuts={handleOpenShortcutsModal} />

      <CompareFloatingIsland
        isComparing={isComparing}
        isSplitView={isSplitView}
        canOpenSplit={splitCompare.canOpenSplit}
        onSetComparing={setIsComparing}
        onToggleSplit={splitCompare.handleToggleSplit}
      />

      <VersionConflictModal
        isOpen={Boolean(history.revisionConflict)}
        onKeepChanges={() => history.resolveRevisionConflict("overwrite")}
        onLoadLatest={() => history.resolveRevisionConflict("load")}
      />

      <ExportModal
        isOpen={docActions.isExportModalOpen}
        candidateCount={docActions.candidateList.length}
        onClose={docActions.closeExportModal}
        onExportSingle={docActions.handleExportSingle}
        onExportBatchZip={docActions.handleExportBatchZip}
      />

      <StudioCommandPalette
        isOpen={isCommandPaletteOpen}
        commands={studioCommands}
        onClose={handleCloseCommandPalette}
        returnFocusRef={modalReturnFocusRef}
      />

      {hasOpenedShortcutsModal && (
        <Suspense fallback={null}>
          <ShortcutCheatsheetModal
            isOpen={isShortcutsModalOpen}
            onClose={handleCloseShortcutsModal}
            onOpenCommandPalette={handleOpenCommandPalette}
            returnFocusRef={modalReturnFocusRef}
          />
        </Suspense>
      )}
    </div>
  );
}

export function StudioEditorPage() {
  const { sessionId } = useParams<{ sessionId: string }>();
  const { t } = useTranslation();

  const sessionQuery = useQuery<SessionDetailResponse | null>({
    queryKey: ["session", sessionId],
    queryFn: async () => {
      if (!sessionId) throw new Error("No session ID provided");
      const res = await getSessionApiSessionsSessionIdGet({
        path: { session_id: sessionId },
        throwOnError: true as const,
      });
      return (res.data as unknown as SessionDetailResponse) ?? null;
    },
    enabled: !!sessionId,
    retry: 1,
  });

  if (sessionQuery.isLoading) {
    return <FullScreenLoader label={t("editor.loadingSession")} />;
  }

  if (sessionQuery.isError || !sessionQuery.data || !sessionId) {
    return (
      <div className="flex h-screen w-screen flex-col items-center justify-center bg-[var(--color-canvas-bg)] p-6 text-center text-[var(--color-text-primary)]">
        <div className="flex h-12 w-12 items-center justify-center rounded-2xl bg-[var(--color-danger-surface)] text-[var(--color-danger-text)]">
          <AlertCircle className="h-6 w-6" />
        </div>
        <h2 className="mt-4 text-xl font-semibold">{t("editor.sessionNotFound")}</h2>
        <p className="mt-1 max-w-sm text-sm text-[var(--color-text-secondary)]">
          {t("editor.sessionNotFoundDescription")}
        </p>
        <Link
          to="/workspace"
          className="mt-6 flex items-center gap-2 rounded-xl bg-[var(--color-accent-blue)] px-5 py-2.5 text-sm font-semibold text-[var(--color-text-on-accent)] shadow-lg transition-all hover:brightness-110"
        >
          <ArrowLeft className="h-4 w-4" />
          <span>{t("editor.returnToWorkspace")}</span>
        </Link>
      </div>
    );
  }

  return <StudioEditor session={sessionQuery.data} sessionId={sessionId} />;
}

export default StudioEditorPage;
