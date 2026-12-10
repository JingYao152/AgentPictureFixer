import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import type { KeyboardEvent as ReactKeyboardEvent, PointerEvent as ReactPointerEvent } from "react";
import { useTranslation } from "react-i18next";
import {
  getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet,
  listSessionRevisionsApiSessionsSessionIdRevisionsGet,
  revertSessionRevisionApiSessionsSessionIdRevisionsRevisionIdRevertPost,
} from "../../../api/generated/sdk.gen";
import type {
  AssetMetadata,
  LayerDocument,
  RevisionDetailResponse,
  RevisionSummary,
  SessionDetailResponse,
} from "../../../api/generated/types.gen";
import type { EditorToastTone } from "../../../features/canvas/EditorToastBanner";
import { resolveErrorMessage } from "../../../i18n/errorMessage";
import { useViewportStore } from "../../../stores/useViewportStore";
import {
  buildAssetMetadataMap,
  buildParentAssetUrlMap,
  buildSplitOptions,
  computeSplitClipRects,
} from "../helpers/splitCompareGeometry";

export interface SplitOption {
  value: string;
  label: string;
}

export interface UseSplitCompareOptions {
  sessionId: string;
  currentRevisionId: string | null;
  parentRevisionId: string | null;
  showNotice: (text: string, tone?: EditorToastTone) => void;
  resetHistoryForBranchSwitch?: (document: LayerDocument, revisionId: string | null) => void;
}

export interface UseSplitCompareResult {
  revisions: RevisionSummary[] | undefined;
  isRevisionsLoading: boolean;
  isRevisionsError: boolean;
  isReverting: boolean;
  originalRevisionId: string | undefined;
  canOpenSplit: boolean;
  showsSplit: boolean;
  isSplitLoading: boolean;
  activeSplitLeftRevisionId: string | null;
  parentRevisionNumber: number | null;
  splitParentDocument: LayerDocument | null;
  parentCanvasWidth: number;
  parentCanvasHeight: number;
  parentAssetUrlMap: Record<string, string>;
  parentAssetMetadataMap: Record<string, AssetMetadata>;
  splitLeftClip: { x: number; y: number; width: number; height: number };
  splitRightClip: { x: number; y: number; width: number; height: number };
  splitOptions: SplitOption[];
  openSplitForRevision: (requestedRevisionId?: string | null) => void;
  handleToggleSplit: () => void;
  handleRevertRevision: (revisionId: string) => void;
  invalidateRevisions: () => void;
  handleDividerPointerDown: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleDividerPointerMove: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleDividerPointerUp: (event: ReactPointerEvent<HTMLDivElement>) => void;
  handleDividerKeyDown: (event: ReactKeyboardEvent<HTMLElement>) => void;
}

export function useSplitCompare({
  sessionId,
  currentRevisionId,
  parentRevisionId,
  showNotice,
  resetHistoryForBranchSwitch,
}: Readonly<UseSplitCompareOptions>): UseSplitCompareResult {
  const { t } = useTranslation();
  const queryCache = useQueryClient();

  const isComparing = useViewportStore((state) => state.isComparing);
  const setIsComparing = useViewportStore((state) => state.setIsComparing);
  const isSplitView = useViewportStore((state) => state.isSplitView);
  const setIsSplitView = useViewportStore((state) => state.setIsSplitView);
  const splitRatio = useViewportStore((state) => state.splitRatio);
  const setSplitRatio = useViewportStore((state) => state.setSplitRatio);
  const splitZoom = useViewportStore((state) => (state.isSplitView ? state.zoom : 1));
  const splitPanX = useViewportStore((state) => (state.isSplitView ? state.pan.x : 0));
  const setActiveTool = useViewportStore((state) => state.setActiveTool);

  const dividerDraggingRef = useRef(false);
  const [splitBaseRevisionId, setSplitBaseRevisionId] = useState<string | null>(null);
  const [splitCompareRevisionId, setSplitCompareRevisionId] = useState<string | null>(null);

  const revisionsQuery = useQuery<RevisionSummary[]>({
    queryKey: ["revisions", sessionId],
    queryFn: async () => {
      const res = await listSessionRevisionsApiSessionsSessionIdRevisionsGet({
        path: { session_id: sessionId },
        throwOnError: true as const,
      });
      return (res.data as unknown as RevisionSummary[]) ?? [];
    },
    enabled: !!sessionId,
    retry: 1,
  });

  const revisionsList = revisionsQuery.data ?? [];
  const originalRevision = useMemo(
    () => revisionsList.find((rev) => rev.revision_number === 0) ?? null,
    [revisionsList],
  );
  const earlierRevisions = useMemo(
    () =>
      revisionsList
        .filter((rev) => rev.id !== currentRevisionId)
        .sort((a, b) => b.revision_number - a.revision_number),
    [revisionsList, currentRevisionId],
  );
  const defaultCompareRevisionId = parentRevisionId ?? earlierRevisions[0]?.id ?? null;
  const canOpenSplit = Boolean(defaultCompareRevisionId);
  const activeSplitLeftRevisionId = isSplitView
    ? (splitCompareRevisionId ?? defaultCompareRevisionId)
    : null;

  // Revision snapshots are immutable, so each comparison is fetched once.
  const splitParentQuery = useQuery<RevisionDetailResponse>({
    queryKey: ["revision", sessionId, activeSplitLeftRevisionId],
    queryFn: async () => {
      const res = await getSessionRevisionApiSessionsSessionIdRevisionsRevisionIdGet({
        path: {
          session_id: sessionId,
          revision_id: activeSplitLeftRevisionId as string,
        },
        throwOnError: true as const,
      });
      return res.data as unknown as RevisionDetailResponse;
    },
    enabled: Boolean(isSplitView && activeSplitLeftRevisionId),
    staleTime: Number.POSITIVE_INFINITY,
    retry: false,
  });

  const revertMutation = useMutation({
    mutationFn: async (revisionId: string) => {
      if (!sessionId) throw new Error(t("editor.revertFailed"));
      const res = await revertSessionRevisionApiSessionsSessionIdRevisionsRevisionIdRevertPost({
        path: { session_id: sessionId, revision_id: revisionId },
        throwOnError: true as const,
      });
      return res.data as unknown as SessionDetailResponse;
    },
    onSuccess: (updatedSession) => {
      queryCache.setQueryData(["session", sessionId], updatedSession);
      if (updatedSession.document) {
        resetHistoryForBranchSwitch?.(
          updatedSession.document,
          updatedSession.current_revision_id ?? null,
        );
      }
      void queryCache.invalidateQueries({ queryKey: ["revisions", sessionId] });
      void queryCache.invalidateQueries({ queryKey: ["revision-tree", sessionId] });
      void queryCache.invalidateQueries({ queryKey: ["selection", sessionId] });
      showNotice("");
    },
    onError: (error: unknown) => {
      showNotice(resolveErrorMessage(error, "editor.revertFailed"), "error");
    },
  });

  useEffect(() => {
    if (!isSplitView) return;
    if (splitBaseRevisionId && currentRevisionId !== splitBaseRevisionId) {
      setIsSplitView(false);
      setSplitBaseRevisionId(null);
      setSplitCompareRevisionId(null);
      showNotice(t("editor.compareRevisionAdvanced"), "status");
      return;
    }
    if (!activeSplitLeftRevisionId) {
      setIsSplitView(false);
      setSplitBaseRevisionId(null);
      setSplitCompareRevisionId(null);
      showNotice(t("editor.compareNoParent"), "status");
    }
  }, [
    activeSplitLeftRevisionId,
    currentRevisionId,
    isSplitView,
    setIsSplitView,
    showNotice,
    splitBaseRevisionId,
    t,
  ]);

  useEffect(() => {
    if (!isSplitView || !activeSplitLeftRevisionId) return;
    if (splitParentQuery.isError) {
      setIsSplitView(false);
      setSplitBaseRevisionId(null);
      setSplitCompareRevisionId(null);
      showNotice(t("editor.compareLoadFailed"), "error");
    }
  }, [
    activeSplitLeftRevisionId,
    isSplitView,
    setIsSplitView,
    showNotice,
    splitParentQuery.isError,
    t,
  ]);

  const openSplitForRevision = useCallback(
    (requestedRevisionId?: string | null) => {
      const resolvedTarget =
        requestedRevisionId && requestedRevisionId !== currentRevisionId
          ? requestedRevisionId
          : defaultCompareRevisionId;
      if (!resolvedTarget) {
        showNotice(t("editor.compareNoParent"), "status");
        return;
      }
      setIsComparing(false);
      // Hand tool keeps layers undraggable while the divider and pan stay active.
      setActiveTool("hand");
      setSplitBaseRevisionId(currentRevisionId ?? null);
      setSplitCompareRevisionId(resolvedTarget);
      setIsSplitView(true);
      showNotice("");
    },
    [
      currentRevisionId,
      defaultCompareRevisionId,
      setActiveTool,
      setIsComparing,
      setIsSplitView,
      showNotice,
      t,
    ],
  );

  const handleToggleSplit = useCallback(() => {
    if (isSplitView) {
      setIsSplitView(false);
      setSplitBaseRevisionId(null);
      setSplitCompareRevisionId(null);
      return;
    }
    if (!canOpenSplit) return;
    openSplitForRevision(defaultCompareRevisionId);
  }, [canOpenSplit, defaultCompareRevisionId, isSplitView, openSplitForRevision, setIsSplitView]);

  const handleRevertRevision = useCallback(
    (revisionId: string) => revertMutation.mutateAsync(revisionId),
    [revertMutation],
  );

  const invalidateRevisions = useCallback(() => {
    void queryCache.invalidateQueries({ queryKey: ["revisions", sessionId] });
    void queryCache.invalidateQueries({ queryKey: ["revision-tree", sessionId] });
  }, [queryCache, sessionId]);

  const updateSplitRatioFromClientX = useCallback(
    (clientX: number) => {
      setSplitRatio(clientX / (window.innerWidth || 1));
    },
    [setSplitRatio],
  );

  const handleDividerPointerDown = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      dividerDraggingRef.current = true;
      if (typeof event.currentTarget.setPointerCapture === "function") {
        event.currentTarget.setPointerCapture(event.pointerId);
      }
      updateSplitRatioFromClientX(event.clientX);
    },
    [updateSplitRatioFromClientX],
  );

  const handleDividerPointerMove = useCallback(
    (event: ReactPointerEvent<HTMLDivElement>) => {
      if (!dividerDraggingRef.current) return;
      updateSplitRatioFromClientX(event.clientX);
    },
    [updateSplitRatioFromClientX],
  );

  const handleDividerPointerUp = useCallback((event: ReactPointerEvent<HTMLDivElement>) => {
    dividerDraggingRef.current = false;
    if (typeof event.currentTarget.releasePointerCapture === "function") {
      event.currentTarget.releasePointerCapture(event.pointerId);
    }
  }, []);

  const handleDividerKeyDown = useCallback(
    (event: ReactKeyboardEvent<HTMLElement>) => {
      const step = event.shiftKey ? 0.1 : 0.02;
      let nextRatio = splitRatio;
      if (event.key === "ArrowLeft") nextRatio -= step;
      else if (event.key === "ArrowRight") nextRatio += step;
      else if (event.key === "Home") nextRatio = 0.05;
      else if (event.key === "End") nextRatio = 0.95;
      else return;
      event.preventDefault();
      setSplitRatio(nextRatio);
    },
    [setSplitRatio, splitRatio],
  );

  const splitParentDocument = splitParentQuery.data?.document ?? null;
  const showsSplit = isSplitView && !isComparing && splitParentDocument !== null;
  const parentCanvasWidth = splitParentDocument?.canvas_width || 1080;
  const parentCanvasHeight = splitParentDocument?.canvas_height || 1080;
  const { leftClip: splitLeftClip, rightClip: splitRightClip } = computeSplitClipRects(
    splitRatio,
    window.innerWidth || 1,
    splitPanX,
    splitZoom,
  );
  const parentRevisionNumber = splitParentQuery.data?.revision.revision_number ?? null;

  const parentAssetUrlMap = useMemo(
    () => buildParentAssetUrlMap(splitParentDocument?.layers, sessionId, activeSplitLeftRevisionId),
    [activeSplitLeftRevisionId, sessionId, splitParentDocument?.layers],
  );

  const parentAssetMetadataMap = useMemo(
    () => buildAssetMetadataMap(splitParentQuery.data?.asset_metadata),
    [splitParentQuery.data?.asset_metadata],
  );

  const splitOptions = useMemo(
    () => buildSplitOptions(earlierRevisions, t("layout.topNav.revisionFallback")),
    [earlierRevisions, t],
  );

  return {
    revisions: revisionsQuery.data,
    isRevisionsLoading: revisionsQuery.isLoading,
    isRevisionsError: revisionsQuery.isError,
    isReverting: revertMutation.isPending,
    originalRevisionId: originalRevision?.id,
    canOpenSplit,
    showsSplit,
    isSplitLoading: isSplitView && !isComparing && splitParentQuery.isLoading,
    activeSplitLeftRevisionId,
    parentRevisionNumber,
    splitParentDocument,
    parentCanvasWidth,
    parentCanvasHeight,
    parentAssetUrlMap,
    parentAssetMetadataMap,
    splitLeftClip,
    splitRightClip,
    splitOptions,
    openSplitForRevision,
    handleToggleSplit,
    handleRevertRevision,
    invalidateRevisions,
    handleDividerPointerDown,
    handleDividerPointerMove,
    handleDividerPointerUp,
    handleDividerKeyDown,
  };
}
