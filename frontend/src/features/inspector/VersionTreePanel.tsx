import { useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { Check, GitBranch, GitBranchPlus, GitCommitHorizontal, Loader2, X } from "lucide-react";
import { type KeyboardEvent, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  checkoutSessionRevisionApiSessionsSessionIdRevisionsRevisionIdCheckoutPost,
  forkSessionRevisionBranchApiSessionsSessionIdRevisionsRevisionIdBranchPost,
  getSessionRevisionTreeApiSessionsSessionIdRevisionsTreeGet,
} from "../../api/generated/sdk.gen";
import type {
  RevisionTreeNode,
  RevisionTreeResponse,
  SessionDetailResponse,
} from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";

export interface BranchSwitchGuardResult {
  proceed: boolean;
  expectedRevisionId?: string | null;
}

export interface VersionTreePanelProps {
  sessionId: string;
  currentRevisionId?: string | null;
  onBeforeBranchSwitch?: () => Promise<BranchSwitchGuardResult>;
  onSessionSwitched?: (session: SessionDetailResponse) => void;
}

const LANE_COLORS = [
  "var(--color-accent-blue)",
  "var(--color-accent-green)",
  "var(--color-accent-amber)",
  "var(--color-accent-indigo)",
  "var(--color-accent-red)",
];

function laneColorForBranch(branchName: string, branchOrder: string[]): string {
  const idx = branchOrder.indexOf(branchName);
  return LANE_COLORS[(idx >= 0 ? idx : 0) % LANE_COLORS.length] ?? LANE_COLORS[0];
}

export function VersionTreePanel({
  sessionId,
  currentRevisionId = null,
  onBeforeBranchSwitch,
  onSessionSwitched,
}: Readonly<VersionTreePanelProps>) {
  const { t } = useTranslation();
  const queryClient = useQueryClient();
  const [forkingRevisionId, setForkingRevisionId] = useState<string | null>(null);
  const [branchNameDraft, setBranchNameDraft] = useState("");
  const [actionError, setActionError] = useState<string | null>(null);
  const [isSwitching, setIsSwitching] = useState(false);
  const switchingRef = useRef(false);
  const nodeButtonRefs = useRef<Array<HTMLButtonElement | null>>([]);

  const treeQuery = useQuery<RevisionTreeResponse>({
    queryKey: ["revision-tree", sessionId],
    queryFn: async () => {
      const res = await getSessionRevisionTreeApiSessionsSessionIdRevisionsTreeGet({
        path: { session_id: sessionId },
        throwOnError: true as const,
      });
      return res.data as unknown as RevisionTreeResponse;
    },
    enabled: Boolean(sessionId),
    staleTime: 10_000,
  });

  const checkoutMutation = useMutation({
    mutationFn: async ({
      revisionId,
      expectedRevisionId,
    }: {
      revisionId: string;
      expectedRevisionId?: string | null;
    }) => {
      const resolvedExpected = expectedRevisionId ?? currentRevisionId;
      const res = await checkoutSessionRevisionApiSessionsSessionIdRevisionsRevisionIdCheckoutPost({
        path: { session_id: sessionId, revision_id: revisionId },
        body: resolvedExpected ? { expected_revision_id: resolvedExpected } : undefined,
        throwOnError: true as const,
      });
      return res.data as unknown as SessionDetailResponse;
    },
    onSuccess: (updatedSession) => {
      setActionError(null);
      onSessionSwitched?.(updatedSession);
      void queryClient.invalidateQueries({ queryKey: ["revision-tree", sessionId] });
      void queryClient.invalidateQueries({ queryKey: ["revisions", sessionId] });
    },
    onError: (error: unknown) => {
      setActionError(resolveErrorMessage(error, "versionTree.checkoutFailed"));
    },
  });

  const forkMutation = useMutation({
    mutationFn: async ({
      revisionId,
      branchName,
    }: {
      revisionId: string;
      branchName: string;
    }) => {
      const res = await forkSessionRevisionBranchApiSessionsSessionIdRevisionsRevisionIdBranchPost({
        path: { session_id: sessionId, revision_id: revisionId },
        body: { branch_name: branchName },
        throwOnError: true as const,
      });
      return res.data as unknown as SessionDetailResponse;
    },
    onSuccess: (updatedSession) => {
      setActionError(null);
      setForkingRevisionId(null);
      setBranchNameDraft("");
      onSessionSwitched?.(updatedSession);
      void queryClient.invalidateQueries({ queryKey: ["revision-tree", sessionId] });
      void queryClient.invalidateQueries({ queryKey: ["revisions", sessionId] });
    },
    onError: (error: unknown) => {
      setActionError(resolveErrorMessage(error, "versionTree.forkFailed"));
    },
  });

  const tree = treeQuery.data;
  const activeRevisionId = tree?.active_revision_id ?? currentRevisionId;
  const branchOrder = useMemo(() => (tree?.branches ?? []).map((b) => b.name), [tree?.branches]);
  const displayNodes: RevisionTreeNode[] = useMemo(
    () => [...(tree?.nodes ?? [])].reverse(),
    [tree?.nodes],
  );

  const isMutating = isSwitching || checkoutMutation.isPending || forkMutation.isPending;

  const handleCheckout = async (revisionId: string) => {
    if (switchingRef.current || isMutating || revisionId === activeRevisionId) return;
    let expectedRevisionId = currentRevisionId;
    if (onBeforeBranchSwitch) {
      switchingRef.current = true;
      setIsSwitching(true);
      try {
        const guard = await onBeforeBranchSwitch();
        if (!guard.proceed) return;
        if (guard.expectedRevisionId !== undefined) {
          expectedRevisionId = guard.expectedRevisionId;
        }
      } finally {
        switchingRef.current = false;
        setIsSwitching(false);
      }
    }
    checkoutMutation.mutate({ revisionId, expectedRevisionId });
  };

  const handleStartFork = (revisionId: string) => {
    setActionError(null);
    setForkingRevisionId(revisionId);
    setBranchNameDraft("");
  };

  const handleSubmitFork = async (revisionId: string) => {
    const trimmed = branchNameDraft.trim();
    if (!trimmed) {
      setActionError(t("versionTree.branchNameRequired"));
      return;
    }
    if (switchingRef.current || isMutating) return;
    if (onBeforeBranchSwitch) {
      switchingRef.current = true;
      setIsSwitching(true);
      try {
        const guard = await onBeforeBranchSwitch();
        if (!guard.proceed) return;
      } finally {
        switchingRef.current = false;
        setIsSwitching(false);
      }
    }
    forkMutation.mutate({ revisionId, branchName: trimmed });
  };

  const handleNodeKeyDown = (
    event: KeyboardEvent<HTMLButtonElement>,
    index: number,
    revisionId: string,
  ) => {
    if (event.key === "ArrowDown") {
      event.preventDefault();
      const next = Math.min(displayNodes.length - 1, index + 1);
      nodeButtonRefs.current[next]?.focus();
    } else if (event.key === "ArrowUp") {
      event.preventDefault();
      const prev = Math.max(0, index - 1);
      nodeButtonRefs.current[prev]?.focus();
    } else if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      handleCheckout(revisionId);
    }
  };

  if (treeQuery.isLoading) {
    return (
      <div className="flex items-center justify-center gap-2 py-10 text-[var(--color-text-tertiary)]">
        <Loader2 className="h-3.5 w-3.5 animate-spin" />
        <span>{t("versionTree.loading")}</span>
      </div>
    );
  }

  if (treeQuery.isError) {
    return (
      <div className="flex flex-col items-center gap-2 py-8 text-center text-[var(--color-text-tertiary)]">
        <span>{t("versionTree.loadError")}</span>
        <button
          type="button"
          onClick={() => void treeQuery.refetch()}
          className="rounded-[var(--radius-control)] border border-[var(--color-border)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-primary)] hover:bg-[var(--color-surface-hover)]"
        >
          {t("versionTree.retry")}
        </button>
      </div>
    );
  }

  if (!tree || displayNodes.length === 0) {
    return (
      <div className="py-10 text-center text-[var(--color-text-tertiary)]">
        {t("versionTree.empty")}
      </div>
    );
  }

  return (
    <div className="flex flex-col gap-3" data-testid="version-tree-panel">
      {/* Branch summary pills */}
      <div className="flex flex-col gap-1.5">
        <div className="flex items-center justify-between text-[11px] font-semibold uppercase tracking-wider text-[var(--color-text-tertiary)]">
          <span>{t("versionTree.branches")}</span>
          <span className="font-mono text-[10px]">{tree.branches?.length ?? 0}</span>
        </div>
        <div className="flex flex-wrap gap-1">
          {(tree.branches ?? []).map((branch) => {
            const laneColor = laneColorForBranch(branch.name, branchOrder);
            return (
              <button
                key={branch.name}
                type="button"
                disabled={isMutating}
                onClick={() => handleCheckout(branch.head_revision_id)}
                className={`flex max-w-full items-center gap-1 rounded-[var(--radius-pill)] border px-2 py-0.5 text-[10px] font-medium transition-colors ${
                  branch.is_active
                    ? "border-[var(--color-accent-blue)] bg-[var(--color-accent-blue)]/15 text-[var(--color-text-primary)]"
                    : "border-[var(--color-border)] bg-[var(--color-surface-subtle)] text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)]"
                }`}
                title={branch.name}
              >
                <span
                  className="h-2 w-2 shrink-0 rounded-full"
                  style={{ backgroundColor: laneColor }}
                />
                <span className="truncate">{branch.name}</span>
                <span className="font-mono opacity-70">({branch.revision_count})</span>
              </button>
            );
          })}
        </div>
      </div>

      {actionError && (
        <div
          role="alert"
          className="rounded-[var(--radius-control)] border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] px-2.5 py-1.5 text-[11px] text-[var(--color-danger-text)]"
        >
          {actionError}
        </div>
      )}

      {/* Revision DAG list */}
      <div role="tree" aria-label={t("versionTree.title")} className="flex flex-col gap-1.5">
        {displayNodes.map((node, index) => {
          const isActive = node.id === activeRevisionId;
          const branchName = node.branch_name ?? "main";
          const laneColor = laneColorForBranch(branchName, branchOrder);
          const isForkOpen = forkingRevisionId === node.id;

          return (
            <div
              key={node.id}
              role="treeitem"
              aria-selected={isActive}
              className={`flex flex-col gap-1.5 rounded-[var(--radius-control)] border p-2 transition-colors ${
                isActive
                  ? "border-[var(--color-accent-blue)] bg-[var(--color-surface-active)]"
                  : "border-[var(--color-border-subtle)] bg-[var(--color-surface-subtle)] hover:bg-[var(--color-surface-hover)]"
              }`}
            >
              <div className="flex items-start gap-2">
                <button
                  ref={(el) => {
                    nodeButtonRefs.current[index] = el;
                  }}
                  type="button"
                  aria-current={isActive ? "true" : undefined}
                  disabled={isMutating}
                  onClick={() => handleCheckout(node.id)}
                  onKeyDown={(e) => handleNodeKeyDown(e, index, node.id)}
                  className="flex min-w-0 flex-1 items-start gap-2 text-left outline-none focus-visible:ring-1 focus-visible:ring-[var(--color-accent-blue)] rounded"
                >
                  <span
                    className="mt-0.5 flex h-4 w-4 shrink-0 items-center justify-center rounded-full"
                    style={{
                      backgroundColor: `color-mix(in srgb, ${laneColor} 14%, transparent)`,
                      color: laneColor,
                    }}
                  >
                    {node.is_branch_root ? (
                      <GitBranch className="h-2.5 w-2.5" />
                    ) : (
                      <GitCommitHorizontal className="h-2.5 w-2.5" />
                    )}
                  </span>

                  <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                    <div className="flex items-center gap-1.5">
                      <span className="font-mono text-[11px] font-semibold text-[var(--color-text-primary)]">
                        #{node.revision_number}
                      </span>
                      <span
                        className="truncate rounded px-1 py-0.5 font-mono text-[9px] font-medium"
                        style={{
                          backgroundColor: `color-mix(in srgb, ${laneColor} 14%, transparent)`,
                          color: laneColor,
                        }}
                      >
                        {branchName}
                      </span>
                      {isActive && (
                        <span className="ml-auto shrink-0 rounded bg-[var(--color-accent-blue)]/20 px-1 py-0.5 text-[9px] font-semibold text-[var(--color-accent-blue)]">
                          {t("versionTree.activeBadge")}
                        </span>
                      )}
                    </div>
                    <span className="truncate text-[11px] text-[var(--color-text-secondary)]">
                      {node.action_summary || t("layout.topNav.revisionFallback")}
                    </span>
                  </div>
                </button>

                <button
                  type="button"
                  disabled={isMutating}
                  onClick={() => handleStartFork(node.id)}
                  title={t("versionTree.forkBranch")}
                  aria-label={`${t("versionTree.forkBranch")} #${node.revision_number}`}
                  className="shrink-0 rounded p-1 text-[var(--color-text-tertiary)] transition-colors hover:bg-[var(--color-surface-muted)] hover:text-[var(--color-text-primary)] disabled:opacity-40"
                >
                  <GitBranchPlus className="h-3.5 w-3.5" />
                </button>
              </div>

              {isForkOpen && (
                <div className="flex items-center gap-1 border-t border-[var(--color-border)] pt-1.5">
                  <input
                    type="text"
                    value={branchNameDraft}
                    onChange={(e) => setBranchNameDraft(e.target.value)}
                    onKeyDown={(e) => {
                      if (e.key === "Enter") {
                        e.preventDefault();
                        handleSubmitFork(node.id);
                      } else if (e.key === "Escape") {
                        setForkingRevisionId(null);
                      }
                    }}
                    placeholder={t("versionTree.branchNamePlaceholder")}
                    aria-label={t("versionTree.branchNamePlaceholder")}
                    className="min-w-0 flex-1 rounded border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2 py-1 text-[11px] text-[var(--color-text-primary)] outline-none focus:border-[var(--color-accent-blue)]"
                  />
                  <button
                    type="button"
                    disabled={isMutating}
                    onClick={() => handleSubmitFork(node.id)}
                    aria-label={t("versionTree.confirmFork")}
                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded bg-[var(--color-accent-blue)] text-[var(--color-text-on-accent)] hover:brightness-110 disabled:opacity-40"
                  >
                    <Check className="h-3 w-3" />
                  </button>
                  <button
                    type="button"
                    disabled={isMutating}
                    onClick={() => setForkingRevisionId(null)}
                    aria-label={t("versionTree.cancelFork")}
                    className="flex h-6 w-6 shrink-0 items-center justify-center rounded border border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)]"
                  >
                    <X className="h-3 w-3" />
                  </button>
                </div>
              )}
            </div>
          );
        })}
      </div>
    </div>
  );
}

export default VersionTreePanel;
