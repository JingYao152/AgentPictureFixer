import { useTranslation } from "react-i18next";
import type { LayerNode, RevisionSummary } from "../../../api/generated/types.gen";
import { AgentBar } from "../../../features/agent-bar/AgentBar";
import { PlanReviewCard } from "../../../features/agent-bar/PlanReviewCard";
import { CandidateDrawer } from "../../../features/canvas/CandidateDrawer";
import { EditorToastBanner } from "../../../features/canvas/EditorToastBanner";
import { PostSelectionBar } from "../../../features/canvas/PostSelectionBar";
import { SelectionToolbar } from "../../../features/canvas/SelectionToolbar";
import type { TurnRevisionRange } from "../helpers/turnRevisionHelpers";
import type { UseEditorAgentSessionResult } from "../hooks/useEditorAgentSession";
import type { UseEditorDocumentActionsResult } from "../hooks/useEditorDocumentActions";
import type { UseEditorNoticesResult } from "../hooks/useEditorNotices";
import type { UseEditorSelectionResult } from "../hooks/useEditorSelection";
import { PostAiResultPill } from "./PostAiResultPill";

export interface StudioBottomDockProps {
  sessionId: string;
  activeTool: string;
  isEditingPaused: boolean;
  notices: UseEditorNoticesResult;
  docActions: UseEditorDocumentActionsResult;
  editorSelection: UseEditorSelectionResult;
  agentSession: UseEditorAgentSessionResult;
  agentFocusSeq?: number;
  onCropDockSlotRef: (el: HTMLDivElement | null) => void;
  onCompareRevision: (revisionId: string) => void;
  onRevertRevision: (revisionId: string) => void;
  revisions?: RevisionSummary[];
  currentRevisionId?: string | null;
  isSplitView?: boolean;
  isReverting?: boolean;
  comparePreviewRevisionId?: string | null;
  postAiResult?: TurnRevisionRange | null;
  onDismissPostAiResult?: () => void;
  onHoldCompareStart?: (revisionId: string) => void;
  onHoldCompareEnd?: () => void;
  onPrefetchRevision?: (revisionId: string) => void;
  layers: LayerNode[];
}

export function StudioBottomDock({
  sessionId,
  activeTool,
  isEditingPaused,
  notices,
  docActions,
  editorSelection,
  agentSession,
  agentFocusSeq = 0,
  onCropDockSlotRef,
  onCompareRevision,
  onRevertRevision,
  revisions,
  currentRevisionId = null,
  isSplitView = false,
  isReverting = false,
  comparePreviewRevisionId = null,
  postAiResult = null,
  onDismissPostAiResult,
  onHoldCompareStart,
  onHoldCompareEnd,
  onPrefetchRevision,
  layers,
}: Readonly<StudioBottomDockProps>) {
  const { t } = useTranslation();

  const isTaskRunning = Boolean(
    agentSession.activeTask &&
      (agentSession.activeTask.status === "queued" || agentSession.activeTask.status === "running"),
  );
  const showPostAiPill = Boolean(
    !isEditingPaused &&
      !agentSession.effectiveDrawerExpanded &&
      postAiResult &&
      onHoldCompareStart &&
      onHoldCompareEnd &&
      onDismissPostAiResult,
  );
  const showPostSelectionBar = Boolean(
    !isEditingPaused && editorSelection.hasSelection && activeTool !== "brush",
  );
  const hasFloatingOverlay =
    docActions.candidateList.length > 0 ||
    agentSession.showStandalonePlan ||
    showPostAiPill ||
    showPostSelectionBar ||
    activeTool === "brush";

  return (
    <div
      data-testid="studio-bottom-dock"
      className="studio-bottom-dock pointer-events-none fixed inset-x-0 bottom-14 z-40 flex flex-col items-center gap-2 px-3 min-[900px]:pr-[288px]"
    >
      {notices.notice && (
        <EditorToastBanner
          text={notices.notice.text}
          tone={notices.notice.tone}
          onDismiss={notices.dismissNotice}
        />
      )}

      {notices.recoverableAssetIds.length > 0 && (
        <div className="pointer-events-auto rounded-xl border border-[var(--color-border)] bg-[var(--color-glass-elevated)] px-3 py-2 shadow-xl backdrop-blur-2xl">
          <button
            type="button"
            onClick={notices.handleMountRecoveredAssets}
            className="rounded-lg bg-[var(--color-accent-blue)] px-3 py-1.5 text-xs font-semibold text-[var(--color-text-on-accent)] shadow-sm transition-all hover:brightness-110"
          >
            {t("editor.applyRecoveredResult")}
          </button>
        </div>
      )}

      {!isEditingPaused && (
        <CandidateDrawer
          docked
          candidates={docActions.candidateList}
          selectedId={docActions.activeCandidateId}
          onSelectCandidate={docActions.handleSelectCandidate}
          onInsertCandidate={docActions.handleInsertCandidate}
          onClose={docActions.hideCandidates}
        />
      )}

      {agentSession.showStandalonePlan && agentSession.activePlan && (
        <PlanReviewCard
          docked
          plan={agentSession.activePlan}
          sessionId={sessionId}
          onConfirm={() => agentSession.handleConfirmPlan(agentSession.activePlan?.id)}
          onCancel={() => agentSession.handleCancelPlan(agentSession.activePlan?.id)}
          onDismiss={agentSession.dismissPlan}
          onRetry={() => agentSession.handleRetryPlan(agentSession.activePlan?.id)}
          onSelectRevision={onCompareRevision}
        />
      )}

      {!isEditingPaused && activeTool === "brush" && (
        <SelectionToolbar
          docked
          canUndo={
            editorSelection.localSelectionHistory.canUndo ||
            Boolean(editorSelection.selection?.can_undo)
          }
          canRedo={
            editorSelection.localSelectionHistory.canRedo ||
            Boolean(editorSelection.selection?.can_redo)
          }
          canApply={editorSelection.localSelectionHistory.hasStrokes}
          isApplying={editorSelection.isApplyingSelection}
          isRefining={editorSelection.hasSelection}
          simulated={Boolean(editorSelection.selection?.simulated)}
          samPreviewStatus={editorSelection.samHoverPreview.status}
          samExecutionProvider={editorSelection.samHoverPreview.executionProvider}
          onClear={editorSelection.handleClearSelection}
          onInvert={editorSelection.handleInvertSelection}
          onApply={editorSelection.handleApplySelection}
          onCancel={editorSelection.handleCancelSelection}
          onUndo={editorSelection.handleUndoSelection}
          onRedo={editorSelection.handleRedoSelection}
        />
      )}

      {showPostSelectionBar && (
        <PostSelectionBar
          isClearing={editorSelection.isClearingSelection}
          onEraseSelection={() => editorSelection.handleSelectionToolHandoff("erase_selection")}
          onReplaceSelection={() => editorSelection.handleSelectionToolHandoff("replace_selection")}
          onClearSelection={() => void editorSelection.handleClearCommittedSelection()}
        />
      )}

      {showPostAiPill &&
        postAiResult &&
        onHoldCompareStart &&
        onHoldCompareEnd &&
        onDismissPostAiResult && (
          <PostAiResultPill
            beforeRevisionId={postAiResult.beforeRevisionId}
            isComparingPreview={comparePreviewRevisionId === postAiResult.beforeRevisionId}
            isSplitView={isSplitView}
            isRevertDisabled={
              isTaskRunning ||
              agentSession.isSubmittingTurn ||
              isReverting ||
              currentRevisionId === postAiResult.beforeRevisionId
            }
            onHoldCompareStart={onHoldCompareStart}
            onHoldCompareEnd={onHoldCompareEnd}
            onPrefetchRevision={onPrefetchRevision}
            onSplitCompare={onCompareRevision}
            onRevert={onRevertRevision}
            onDismiss={onDismissPostAiResult}
          />
        )}

      <div ref={onCropDockSlotRef} className="contents" />

      {!isEditingPaused && (
        <AgentBar
          docked
          hasFloatingOverlay={hasFloatingOverlay}
          activeTask={agentSession.activeTask}
          onGenerate={agentSession.handleGenerate}
          onCancelTurn={agentSession.handleCancelTurn}
          onCancelTask={agentSession.activePlan ? undefined : agentSession.handleCancelTask}
          messages={agentSession.messages}
          isSubmitting={agentSession.isSubmittingTurn}
          isExpanded={agentSession.effectiveDrawerExpanded}
          onExpandedChange={agentSession.handleDrawerExpandedChange}
          focusRequestSeq={agentFocusSeq}
          hasSelection={editorSelection.hasSelection}
          includeSelection={editorSelection.includeSelection}
          onToggleIncludeSelection={editorSelection.toggleIncludeSelection}
          mode={agentSession.agentMode}
          onModeChange={agentSession.setAgentMode}
          liveReactSteps={agentSession.liveReactSteps}
          activePlan={agentSession.activePlan}
          sessionId={sessionId}
          onConfirmPlan={agentSession.handleConfirmPlan}
          onCancelPlan={agentSession.handleCancelPlan}
          onRetryPlan={agentSession.handleRetryPlan}
          onDismissPlan={agentSession.dismissPlan}
          onCompareRevision={onCompareRevision}
          onRevertRevision={onRevertRevision}
          revisions={revisions}
          currentRevisionId={currentRevisionId}
          isSplitView={isSplitView}
          isReverting={isReverting}
          comparePreviewRevisionId={comparePreviewRevisionId}
          onHoldCompareStart={onHoldCompareStart}
          onHoldCompareEnd={onHoldCompareEnd}
          onPrefetchRevision={onPrefetchRevision}
          layers={layers.map((layer) => ({
            id: layer.id ?? "",
            name: layer.name ?? "",
          }))}
        />
      )}
    </div>
  );
}
