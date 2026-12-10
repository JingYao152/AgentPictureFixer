import {
  AtSign,
  ChevronDown,
  ChevronUp,
  Columns2,
  Eye,
  Loader2,
  RotateCcw,
  Sparkles,
  Square,
  X,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import type React from "react";
import { useEffect, useLayoutEffect, useMemo, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import type {
  AgentMessageResponse,
  AgentTurnResponse,
  CreateAgentTurnRequest,
  PlanResponse,
  RevisionSummary,
} from "../../api/generated/types.gen";
import { APPLE_SPRING, GlassIsland } from "../../components/ui/GlassIsland";
import {
  indexRevisionsById,
  resolveTurnRevisionRange,
} from "../../pages/editor/helpers/turnRevisionHelpers";
import { PlanReviewCard } from "./PlanReviewCard";
import { type AgentStopReason, type ReactTraceItem, ReactTraceList } from "./ReactTraceList";
import type { ToolRunEvent } from "./useSSE";

export type AgentExecutionMode = NonNullable<CreateAgentTurnRequest["mode"]>;
export type ResolvedAgentMode = NonNullable<AgentTurnResponse["resolved_mode"]>;

export interface AgentLayerOption {
  id: string;
  name: string;
}

/** Return `false` (or resolve to `false` / reject) to preserve the composer draft. */
export type AgentSubmitHandler = (prompt: string, includeSelection: boolean) => unknown;

export interface AgentBarProps {
  activeTask?: ToolRunEvent | null;
  onGenerate?: (prompt: string, includeSelection?: boolean) => unknown;
  onSubmit?: AgentSubmitHandler;
  onCancelTurn?: () => void;
  onCancelTask?: () => void;
  messages?: AgentMessageResponse[];
  isSubmitting?: boolean;
  isExpanded?: boolean;
  onExpandedChange?: (open: boolean) => void;
  focusRequestSeq?: number;
  hasSelection?: boolean;
  includeSelection?: boolean;
  onToggleIncludeSelection?: () => void;
  mode?: AgentExecutionMode;
  onModeChange?: (mode: AgentExecutionMode) => void;
  liveReactSteps?: ReactTraceItem[];
  activePlan?: PlanResponse | null;
  sessionId?: string;
  onConfirmPlan?: (planId: string) => void;
  onCancelPlan?: (planId: string) => void;
  onRetryPlan?: (planId: string) => void;
  onDismissPlan?: () => void;
  onCompareRevision?: (revisionId: string) => void;
  onRevertRevision?: (revisionId: string) => void;
  revisions?: RevisionSummary[];
  currentRevisionId?: string | null;
  isSplitView?: boolean;
  isReverting?: boolean;
  comparePreviewRevisionId?: string | null;
  onHoldCompareStart?: (revisionId: string) => void;
  onHoldCompareEnd?: () => void;
  onPrefetchRevision?: (revisionId: string) => void;
  layers?: AgentLayerOption[];
  isBlankCanvas?: boolean;
  docked?: boolean;
  hasFloatingOverlay?: boolean;
  className?: string;
}

const MAX_REFERENCE_MENTIONS = 4;

/** Resolve up to 4 unique `@layer` mentions from a prompt in order of appearance. */
export function extractMentionedLayers(
  promptText: string,
  layers: AgentLayerOption[],
): AgentLayerOption[] {
  if (!promptText || layers.length === 0) return [];
  const folded = promptText.toLowerCase();
  const candidates: Array<{ index: number; length: number; layer: AgentLayerOption }> = [];

  for (const layer of layers) {
    const trimmed = layer.name.trim().toLowerCase();
    if (!trimmed) continue;
    const token = `@${trimmed}`;
    const index = folded.indexOf(token);
    if (index >= 0) {
      candidates.push({ index, length: token.length, layer });
    }
  }

  candidates.sort((a, b) => a.index - b.index || b.length - a.length);

  const selected: AgentLayerOption[] = [];
  let coveredUntil = 0;
  for (const item of candidates) {
    if (item.index < coveredUntil) continue;
    selected.push(item.layer);
    coveredUntil = item.index + item.length;
    if (selected.length >= MAX_REFERENCE_MENTIONS) break;
  }
  return selected;
}

function escapeRegExp(value: string): string {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function removeMentionFromPrompt(promptText: string, layerName: string): string {
  const trimmed = layerName.trim();
  if (!trimmed) return promptText;
  const pattern = new RegExp(`@${escapeRegExp(trimmed)}\\s*`, "gi");
  return promptText.replace(pattern, " ").replace(/ {2,}/g, " ").trimStart();
}

function extractSuggestions(meta?: Record<string, unknown>): string[] {
  const raw = meta?.suggestions;
  if (!Array.isArray(raw)) return [];
  return raw.filter((item): item is string => typeof item === "string" && item.trim().length > 0);
}

type VerifyStatusKey = "passed" | "retried_passed" | "refined" | "needs_user_action" | "skipped";

const VERIFY_STATUS_BADGE: Record<
  VerifyStatusKey,
  {
    labelKey:
      | "agentBar.verifyStatus.passed"
      | "agentBar.verifyStatus.retriedPassed"
      | "agentBar.verifyStatus.refined"
      | "agentBar.verifyStatus.needsUserAction"
      | "agentBar.verifyStatus.skipped";
    className: string;
  }
> = {
  passed: {
    labelKey: "agentBar.verifyStatus.passed",
    className: "bg-[var(--color-success-surface)] text-[var(--color-success-text)]",
  },
  retried_passed: {
    labelKey: "agentBar.verifyStatus.retriedPassed",
    className: "bg-[var(--color-success-surface)] text-[var(--color-success-text)]",
  },
  refined: {
    labelKey: "agentBar.verifyStatus.refined",
    className: "bg-[var(--color-accent-indigo)]/15 text-[var(--color-accent-indigo)]",
  },
  needs_user_action: {
    labelKey: "agentBar.verifyStatus.needsUserAction",
    className: "bg-[var(--color-accent-amber)]/15 text-[var(--color-accent-amber)]",
  },
  skipped: {
    labelKey: "agentBar.verifyStatus.skipped",
    className: "bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)]",
  },
};

function extractVerifyStatus(meta?: Record<string, unknown>): VerifyStatusKey | null {
  const raw = meta?.verify_status;
  if (
    raw === "passed" ||
    raw === "retried_passed" ||
    raw === "refined" ||
    raw === "needs_user_action" ||
    raw === "skipped"
  ) {
    return raw;
  }
  return null;
}

function extractResolvedMode(meta?: Record<string, unknown>): ResolvedAgentMode | null {
  const raw = meta?.resolved_mode;
  if (raw === "react" || raw === "plan" || raw === "clarify") {
    return raw;
  }
  return null;
}

const VALID_STOP_REASONS = new Set<string>([
  "completed",
  "max_iterations",
  "repeated_action",
  "async_handoff",
  "validation_failed",
  "locked_layer",
  "revision_conflict",
  "tool_failed",
  "model_unavailable",
  "invalid_model_output",
  "clarification",
  "pending_confirm",
  "running",
  "failed",
  "unsupported",
]);

function extractStopReason(meta?: Record<string, unknown>): AgentStopReason | null {
  const raw = meta?.stop_reason;
  if (typeof raw === "string" && VALID_STOP_REASONS.has(raw)) {
    return raw as AgentStopReason;
  }
  return null;
}

function extractReactTrace(meta?: Record<string, unknown>): ReactTraceItem[] {
  const raw = meta?.react_trace;
  if (!Array.isArray(raw)) return [];
  const items: ReactTraceItem[] = [];
  for (const entry of raw) {
    if (!entry || typeof entry !== "object") continue;
    const record = entry as Record<string, unknown>;
    const iteration = record.iteration;
    const tool = record.tool;
    const status = record.status;
    if (
      typeof iteration !== "number" ||
      typeof tool !== "string" ||
      (status !== "succeeded" &&
        status !== "failed" &&
        status !== "blocked" &&
        status !== "handoff")
    ) {
      continue;
    }
    items.push({
      iteration,
      tool,
      status,
      params_summary:
        record.params_summary && typeof record.params_summary === "object"
          ? (record.params_summary as Record<string, unknown>)
          : undefined,
      revision_id: typeof record.revision_id === "string" ? record.revision_id : null,
      revision_number: typeof record.revision_number === "number" ? record.revision_number : null,
      observation: typeof record.observation === "string" ? record.observation : undefined,
    });
  }
  return items;
}

const MODE_OPTIONS: Array<{
  value: AgentExecutionMode;
  labelKey:
    | "agentBar.modeSelector.auto"
    | "agentBar.modeSelector.react"
    | "agentBar.modeSelector.plan";
}> = [
  { value: "auto", labelKey: "agentBar.modeSelector.auto" },
  { value: "react", labelKey: "agentBar.modeSelector.react" },
  { value: "plan", labelKey: "agentBar.modeSelector.plan" },
];

const RESOLVED_MODE_BADGE_CLASS: Record<ResolvedAgentMode, string> = {
  react: "bg-[var(--color-accent-indigo)]/15 text-[var(--color-accent-indigo)]",
  plan: "bg-[var(--color-accent-blue)]/15 text-[var(--color-accent-blue)]",
  clarify:
    "border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] text-[var(--color-warning-text)]",
};

const QUICK_PROMPT_KEYS = [
  "agentBar.quickPrompts.warmFilm",
  "agentBar.quickPrompts.removeBg",
  "agentBar.quickPrompts.addTitle",
] as const;

const BLANK_QUICK_PROMPT_KEYS = [
  "agentBar.blankQuickPrompts.sunsetPortrait",
  "agentBar.blankQuickPrompts.productStudio",
  "agentBar.blankQuickPrompts.nordicLiving",
] as const;

export function AgentBar({
  activeTask,
  onGenerate,
  onSubmit,
  onCancelTurn,
  onCancelTask,
  messages = [],
  isSubmitting = false,
  isExpanded,
  onExpandedChange,
  focusRequestSeq = 0,
  hasSelection = false,
  includeSelection,
  onToggleIncludeSelection,
  mode,
  onModeChange,
  liveReactSteps = [],
  activePlan,
  sessionId,
  onConfirmPlan,
  onCancelPlan,
  onRetryPlan,
  onDismissPlan,
  onCompareRevision,
  onRevertRevision,
  revisions,
  currentRevisionId = null,
  isSplitView = false,
  isReverting = false,
  comparePreviewRevisionId = null,
  onHoldCompareStart,
  onHoldCompareEnd,
  onPrefetchRevision,
  layers: rawLayers,
  isBlankCanvas: isBlankCanvasProp,
  docked = false,
  hasFloatingOverlay = false,
  className,
}: AgentBarProps) {
  const { t } = useTranslation();
  const layers = rawLayers ?? [];
  const isBlankCanvas = isBlankCanvasProp ?? (rawLayers !== undefined && rawLayers.length === 0);
  const revisionById = useMemo(() => indexRevisionsById(revisions), [revisions]);
  const prefetchTimerRef = useRef<number | null>(null);

  useEffect(() => {
    return () => {
      if (prefetchTimerRef.current !== null) {
        window.clearTimeout(prefetchTimerRef.current);
      }
    };
  }, []);

  const scheduleHoverPrefetch = (revisionId: string) => {
    if (!onPrefetchRevision) return;
    if (prefetchTimerRef.current !== null) {
      window.clearTimeout(prefetchTimerRef.current);
    }
    prefetchTimerRef.current = window.setTimeout(() => {
      prefetchTimerRef.current = null;
      onPrefetchRevision(revisionId);
    }, 80);
  };

  const [prompt, setPrompt] = useState("");
  const [internalExpanded, setInternalExpanded] = useState(false);
  const [internalIncludeSelection, setInternalIncludeSelection] = useState(true);
  const [internalMode, setInternalMode] = useState<AgentExecutionMode>("auto");
  const [mention, setMention] = useState<{
    start: number;
    end: number;
    query: string;
    viaButton?: boolean;
  } | null>(null);
  const [mentionIndex, setMentionIndex] = useState(0);

  const listRef = useRef<HTMLDivElement>(null);
  const promptInputRef = useRef<HTMLTextAreaElement>(null);
  const lastSubmittedPromptRef = useRef<string | null>(null);

  useEffect(() => {
    if (focusRequestSeq <= 0) return;
    const frame = requestAnimationFrame(() => {
      promptInputRef.current?.focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [focusRequestSeq]);

  const attachedMentions = useMemo(() => extractMentionedLayers(prompt, layers), [prompt, layers]);
  const attachedIds = useMemo(
    () => new Set(attachedMentions.map((layer) => layer.id)),
    [attachedMentions],
  );

  const mentionMatches = mention
    ? layers.filter((layer) => layer.name.toLowerCase().includes(mention.query)).slice(0, 6)
    : [];

  const isControlledMode = mode !== undefined;
  const effectiveMode = isControlledMode ? mode : internalMode;

  const isControlledExpanded = isExpanded !== undefined;
  const expanded = isControlledExpanded ? isExpanded : internalExpanded;
  const setExpanded = (next: boolean) => {
    if (!isControlledExpanded) {
      setInternalExpanded(next);
    }
    onExpandedChange?.(next);
  };

  const isControlledSelection = includeSelection !== undefined;
  const effectiveIncludeSelection = isControlledSelection
    ? includeSelection
    : internalIncludeSelection;

  const handleToggleSelection = () => {
    if (!isControlledSelection) {
      setInternalIncludeSelection((prev) => !prev);
    }
    onToggleIncludeSelection?.();
  };

  const isRunning = Boolean(
    activeTask && (activeTask.status === "running" || activeTask.status === "queued"),
  );
  const isModeDisabled = isRunning || isSubmitting;

  const handleSelectMode = (nextMode: AgentExecutionMode) => {
    if (isModeDisabled) return;
    if (!isControlledMode) {
      setInternalMode(nextMode);
    }
    onModeChange?.(nextMode);
  };

  const itemCount = messages.length + (isSubmitting ? 1 : 0);
  const showDrawerBody = expanded && itemCount > 0;
  const showToggle = itemCount > 0;
  const showQuickPrompts = messages.length === 0 && !isSubmitting && !isRunning;

  useLayoutEffect(() => {
    const el = promptInputRef.current;
    if (!el) return;
    el.style.height = "auto";
    if (prompt && el.scrollHeight > 0) {
      el.style.height = `${Math.min(el.scrollHeight, 112)}px`;
    }
  }, [prompt]);

  useEffect(() => {
    if (!showDrawerBody || itemCount === 0 || !listRef.current) return;
    listRef.current.scrollTop = listRef.current.scrollHeight;
  }, [showDrawerBody, itemCount]);

  useEffect(() => {
    if (!showDrawerBody) return;
    const handleEscape = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape" && !mention) {
        if (!isControlledExpanded) {
          setInternalExpanded(false);
        }
        onExpandedChange?.(false);
      }
    };
    window.addEventListener("keydown", handleEscape);
    return () => window.removeEventListener("keydown", handleEscape);
  }, [showDrawerBody, mention, isControlledExpanded, onExpandedChange]);

  const dispatchPrompt = (text: string, fromComposer = false) => {
    const trimmed = text.trim();
    if (!trimmed || isSubmitting) return;
    const attachSelection = hasSelection ? effectiveIncludeSelection : false;
    setExpanded(true);
    setMention(null);
    if (fromComposer) {
      lastSubmittedPromptRef.current = trimmed;
    }

    const result = onSubmit
      ? onSubmit(trimmed, attachSelection)
      : onGenerate?.(trimmed, attachSelection);

    if (result === false) {
      return;
    }

    if (result && typeof (result as Promise<unknown>).then === "function") {
      void (result as Promise<unknown>)
        .then((outcome) => {
          if (outcome !== false && fromComposer) {
            setPrompt("");
          }
        })
        .catch(() => {
          // Keep draft in composer when async submission fails.
        });
      return;
    }

    if (fromComposer) {
      setPrompt("");
    }
  };

  const handleSubmit = (e: React.SyntheticEvent<HTMLFormElement>) => {
    e.preventDefault();
    if (!prompt.trim() || isSubmitting) return;
    dispatchPrompt(prompt, true);
  };

  const handlePromptChange = (value: string, cursor: number) => {
    setPrompt(value);
    const beforeCursor = value.slice(0, cursor);
    const at = beforeCursor.lastIndexOf("@");
    const rawFragment = at >= 0 ? beforeCursor.slice(at + 1) : "";
    if (at < 0 || /[\r\n]/.test(rawFragment) || layers.length === 0) {
      setMention(null);
      return;
    }
    const query = rawFragment.toLowerCase();
    if (!layers.some((layer) => layer.name.toLowerCase().includes(query))) {
      setMention(null);
      return;
    }
    setMention({ start: at, end: cursor, query });
    setMentionIndex(0);
  };

  const selectMention = (layer: AgentLayerOption) => {
    if (!mention) return;
    const isAlreadyAttached = attachedIds.has(layer.id);
    if (isAlreadyAttached || attachedMentions.length >= MAX_REFERENCE_MENTIONS) {
      setMention(null);
      promptInputRef.current?.focus();
      return;
    }
    const before = prompt.slice(0, mention.start);
    const after = prompt.slice(mention.end);
    const needsLeadingSpace = mention.viaButton && before.length > 0 && !/\s$/.test(before);
    const inserted = `${needsLeadingSpace ? " " : ""}@${layer.name} `;
    setPrompt(`${before}${inserted}${after}`);
    setMention(null);
    promptInputRef.current?.focus();
  };

  const toggleMentionPicker = () => {
    if (layers.length === 0) return;
    if (mention?.viaButton) {
      setMention(null);
      return;
    }
    const cursor = promptInputRef.current?.selectionStart ?? prompt.length;
    setMention({ start: cursor, end: cursor, query: "", viaButton: true });
    setMentionIndex(0);
    promptInputRef.current?.focus();
  };

  const handlePromptKeyDown = (event: React.KeyboardEvent<HTMLTextAreaElement>) => {
    if (mention && mentionMatches.length > 0) {
      if (event.key === "Escape") {
        event.preventDefault();
        setMention(null);
        return;
      }
      if (event.key === "ArrowDown") {
        event.preventDefault();
        setMentionIndex((index) => (index + 1) % mentionMatches.length);
        return;
      }
      if (event.key === "ArrowUp") {
        event.preventDefault();
        setMentionIndex((index) => (index - 1 + mentionMatches.length) % mentionMatches.length);
        return;
      }
      if (event.key === "Enter") {
        event.preventDefault();
        selectMention(mentionMatches[Math.min(mentionIndex, mentionMatches.length - 1)]);
        return;
      }
    }

    if (event.key === "Enter" && !event.shiftKey && !event.nativeEvent.isComposing) {
      event.preventDefault();
      if (prompt.trim() && !isSubmitting) {
        dispatchPrompt(prompt, true);
      }
      return;
    }

    if (event.key === "ArrowUp" && prompt === "" && !mention) {
      const latestUserMessage = [...messages].reverse().find((msg) => msg.role === "user");
      const recall = latestUserMessage?.content ?? lastSubmittedPromptRef.current;
      if (recall) {
        event.preventDefault();
        setPrompt(recall);
      }
    }
  };

  const getToolDisplayName = (toolName: string): string => {
    switch (toolName) {
      case "generate_image":
        return t("agentBar.task.generateImage");
      case "remove_background":
        return t("agentBar.task.removeBackground");
      case "decompose_layers":
        return t("agentBar.task.decomposeLayers");
      case "ocr":
        return t("agentBar.task.ocr");
      case "segment":
        return t("agentBar.task.segment");
      case "inpaint":
        return t("agentBar.task.inpaint");
      case "relight":
        return t("agentBar.task.relight");
      case "upscale":
        return t("agentBar.task.upscale");
      default:
        return t("agentBar.task.default");
    }
  };

  const getPlanSummary = (status: PlanResponse["status"], fallback: string): string => {
    switch (status) {
      case "pending_confirm":
        return t("agentBar.planSummary.pendingConfirm");
      case "queued":
      case "running":
        return t("agentBar.planSummary.running");
      case "completed":
        return t("agentBar.planSummary.completed");
      case "failed":
        return t("agentBar.planSummary.failed");
      case "cancelled":
        return t("agentBar.planSummary.cancelled");
      default:
        return fallback;
    }
  };

  const quickPromptKeys = isBlankCanvas ? BLANK_QUICK_PROMPT_KEYS : QUICK_PROMPT_KEYS;

  const composerPositionClass = docked
    ? "is-docked relative z-40 w-[calc(100vw-24px)] min-[600px]:w-full min-[600px]:min-w-[480px] max-w-[600px]"
    : "fixed bottom-14 left-1/2 -translate-x-1/2 z-40 w-[calc(100vw-24px)] min-[600px]:w-auto min-[600px]:min-w-[480px] max-w-[600px]";

  const drawerDesktopHeightClass = hasFloatingOverlay
    ? "min-[900px]:max-h-[min(360px,calc(100vh-400px))]"
    : "min-[900px]:max-h-[min(420px,calc(100vh-250px))]";

  const drawerPositionClass = docked
    ? "max-[899px]:relative max-[899px]:w-full max-[899px]:max-w-[600px] min-[900px]:fixed min-[900px]:left-[76px] min-[900px]:top-[76px] min-[900px]:z-40 min-[900px]:w-[368px] min-[900px]:min-w-[340px] min-[900px]:max-w-[380px]"
    : "max-[899px]:fixed max-[899px]:bottom-[156px] max-[899px]:left-1/2 max-[899px]:-translate-x-1/2 max-[899px]:w-[min(calc(100vw-24px),600px)] min-[900px]:fixed min-[900px]:left-[76px] min-[900px]:top-[76px] min-[900px]:z-40 min-[900px]:w-[368px] min-[900px]:min-w-[340px] min-[900px]:max-w-[380px]";

  return (
    <>
      <AnimatePresence initial={false}>
        {showDrawerBody && (
          <GlassIsland
            key="conversation-drawer"
            data-testid="agent-conversation-drawer"
            surface="popover"
            elevated
            initial={{ opacity: 0, y: 12 }}
            animate={{ opacity: 1, y: 0 }}
            exit={{ opacity: 0, y: 12 }}
            transition={APPLE_SPRING}
            className={`studio-agent-drawer is-expanded pointer-events-auto p-2.5 shadow-2xl ${drawerPositionClass}`}
          >
            <div className="mb-1.5 flex items-center justify-between border-b border-[var(--color-border-subtle)] px-1 pb-1.5">
              <div className="flex items-center gap-1.5 text-xs font-semibold text-[var(--color-text-primary)]">
                <Sparkles className="h-3.5 w-3.5 text-[var(--color-accent-blue)]" />
                <span>{t("app.name")}</span>
              </div>
            </div>

            <div
              ref={listRef}
              className={`flex max-h-[min(320px,40vh)] ${drawerDesktopHeightClass} flex-col gap-2.5 overflow-y-auto px-1 py-1 custom-scrollbar`}
            >
              {messages.map((msg) => {
                if (msg.role === "user") {
                  return (
                    <div
                      key={msg.id}
                      className="ml-auto max-w-[85%] select-text rounded-2xl rounded-br-sm bg-[var(--color-accent-blue)] px-3 py-2 text-xs leading-relaxed text-[var(--color-text-on-accent)] shadow-sm"
                    >
                      {msg.content}
                    </div>
                  );
                }

                const isVerify = msg.role === "verify";
                const linkedPlan =
                  msg.role === "assistant"
                    ? activePlan &&
                      (msg.plan_id === activePlan.id || msg.plan?.id === activePlan.id)
                      ? activePlan
                      : (msg.plan ?? null)
                    : null;
                const suggestions = extractSuggestions(msg.meta).slice(0, 3);
                const verifyStatus = isVerify ? extractVerifyStatus(msg.meta) : null;
                const verifyBadge = verifyStatus ? VERIFY_STATUS_BADGE[verifyStatus] : null;
                const resolvedMode =
                  msg.role === "assistant" ? extractResolvedMode(msg.meta) : null;
                const stopReason = msg.role === "assistant" ? extractStopReason(msg.meta) : null;
                const reactTrace =
                  msg.role === "assistant" && resolvedMode === "react"
                    ? extractReactTrace(msg.meta)
                    : [];
                const isPlanSummary =
                  msg.role === "assistant" && msg.meta?.mode === "plan" && Boolean(linkedPlan);
                const bubbleText =
                  isPlanSummary && linkedPlan
                    ? getPlanSummary(linkedPlan.status, msg.content)
                    : msg.content;
                const turnRevisionRange =
                  msg.role === "assistant" &&
                  stopReason !== "running" &&
                  stopReason !== "pending_confirm" &&
                  stopReason !== "clarification"
                    ? resolveTurnRevisionRange(msg, linkedPlan, revisionById)
                    : null;
                const isHoldingTurnCompare = Boolean(
                  turnRevisionRange &&
                    comparePreviewRevisionId === turnRevisionRange.beforeRevisionId,
                );
                const isTurnRevertDisabled = Boolean(
                  isRunning ||
                    isSubmitting ||
                    isReverting ||
                    (turnRevisionRange && currentRevisionId === turnRevisionRange.beforeRevisionId),
                );

                return (
                  <div
                    key={msg.id}
                    className={`mr-auto flex flex-col gap-2 ${
                      linkedPlan || reactTrace.length > 0 ? "w-full" : "max-w-[90%]"
                    }`}
                  >
                    {(bubbleText || isVerify || resolvedMode) && (
                      <div
                        className={`select-text rounded-2xl rounded-bl-sm px-3 py-2 text-xs leading-relaxed ${
                          isVerify
                            ? "border border-[var(--color-accent-indigo)]/30 bg-[var(--color-surface-subtle)] text-[var(--color-text-primary)]"
                            : "border border-[var(--color-border-subtle)] bg-[var(--color-surface-muted)] text-[var(--color-text-primary)]"
                        }`}
                      >
                        {isVerify && (
                          <div className="mb-1 flex items-center justify-between gap-2">
                            <span className="text-[10px] font-semibold text-[var(--color-accent-indigo)]">
                              {t("agentBar.verifyLabel")}
                            </span>
                            {verifyBadge && (
                              <output
                                className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${verifyBadge.className}`}
                              >
                                {t(verifyBadge.labelKey)}
                              </output>
                            )}
                          </div>
                        )}
                        {!isVerify && resolvedMode && (
                          <div className="mb-1 flex flex-wrap items-center gap-1.5">
                            <span
                              data-testid="resolved-mode-badge"
                              className={`rounded-full px-2 py-0.5 text-[10px] font-medium ${RESOLVED_MODE_BADGE_CLASS[resolvedMode]}`}
                            >
                              {t(`agentBar.resolvedMode.${resolvedMode}`)}
                            </span>
                            {stopReason === "async_handoff" && (
                              <span className="rounded-full bg-[var(--color-accent-blue)]/15 px-2 py-0.5 text-[10px] font-medium text-[var(--color-accent-blue)]">
                                {t("agentBar.asyncHandoffBadge")}
                              </span>
                            )}
                          </div>
                        )}
                        {bubbleText && <p className="whitespace-pre-wrap">{bubbleText}</p>}
                      </div>
                    )}

                    {reactTrace.length > 0 && (
                      <ReactTraceList
                        steps={reactTrace}
                        stopReason={stopReason}
                        onCompareRevision={onCompareRevision}
                        onRevertRevision={onRevertRevision}
                      />
                    )}

                    {linkedPlan && (
                      <PlanReviewCard
                        inline
                        plan={linkedPlan}
                        sessionId={sessionId}
                        onConfirm={() => onConfirmPlan?.(linkedPlan.id)}
                        onCancel={() => onCancelPlan?.(linkedPlan.id)}
                        onRetry={onRetryPlan ? () => onRetryPlan(linkedPlan.id) : undefined}
                        onDismiss={onDismissPlan}
                        onSelectRevision={onCompareRevision}
                      />
                    )}

                    {turnRevisionRange &&
                      (onHoldCompareStart || onCompareRevision || onRevertRevision) && (
                        <div
                          data-testid="turn-result-actions"
                          className="flex flex-wrap items-center gap-1.5 pt-0.5"
                        >
                          {onHoldCompareStart && (
                            <button
                              type="button"
                              disabled={isSplitView}
                              aria-pressed={isHoldingTurnCompare}
                              onPointerEnter={() =>
                                scheduleHoverPrefetch(turnRevisionRange.beforeRevisionId)
                              }
                              onFocus={() =>
                                onPrefetchRevision?.(turnRevisionRange.beforeRevisionId)
                              }
                              onPointerDown={(e) => {
                                if (
                                  (typeof e.button === "number" && e.button !== 0) ||
                                  (e.pointerType === "touch" && e.isPrimary === false)
                                ) {
                                  return;
                                }
                                onHoldCompareStart(turnRevisionRange.beforeRevisionId);
                              }}
                              onPointerUp={() => onHoldCompareEnd?.()}
                              onPointerLeave={() => onHoldCompareEnd?.()}
                              onPointerCancel={() => onHoldCompareEnd?.()}
                              onBlur={() => onHoldCompareEnd?.()}
                              onContextMenu={(e) => e.preventDefault()}
                              onKeyDown={(e) => {
                                if (e.repeat) return;
                                if (e.key === " " || e.key === "Enter") {
                                  e.preventDefault();
                                  onHoldCompareStart(turnRevisionRange.beforeRevisionId);
                                }
                              }}
                              onKeyUp={(e) => {
                                if (e.key === " " || e.key === "Enter") {
                                  onHoldCompareEnd?.();
                                }
                              }}
                              className={`flex min-h-[26px] items-center gap-1 rounded-[var(--radius-pill)] border px-2.5 py-1 text-[11px] font-medium transition-colors focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)] disabled:pointer-events-none disabled:opacity-40 ${
                                isHoldingTurnCompare
                                  ? "border-[var(--color-accent-amber)] bg-[var(--color-accent-amber)] text-[var(--color-text-on-amber)]"
                                  : "border-[var(--color-border)] bg-[var(--color-surface-subtle)] text-[var(--color-text-primary)] hover:bg-[var(--color-surface-hover)]"
                              }`}
                            >
                              <Eye className="h-3 w-3" aria-hidden="true" />
                              <span>{t("agentBar.turnActions.holdCompare")}</span>
                            </button>
                          )}
                          {onCompareRevision && (
                            <button
                              type="button"
                              onClick={() => onCompareRevision(turnRevisionRange.beforeRevisionId)}
                              className="flex min-h-[26px] items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-primary)] transition-colors hover:bg-[var(--color-surface-hover)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)]"
                            >
                              <Columns2 className="h-3 w-3" aria-hidden="true" />
                              <span>{t("agentBar.turnActions.splitCompare")}</span>
                            </button>
                          )}
                          {onRevertRevision && (
                            <button
                              type="button"
                              disabled={isTurnRevertDisabled}
                              onClick={() => onRevertRevision(turnRevisionRange.beforeRevisionId)}
                              className="flex min-h-[26px] items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-warning-surface)] hover:text-[var(--color-warning-text)] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-[var(--color-accent-blue)] disabled:pointer-events-none disabled:opacity-40"
                            >
                              <RotateCcw className="h-3 w-3" aria-hidden="true" />
                              <span>{t("agentBar.turnActions.revertBeforeTurn")}</span>
                            </button>
                          )}
                        </div>
                      )}

                    {suggestions.length > 0 && (
                      <div className="flex flex-wrap gap-1.5">
                        {suggestions.map((suggestion) => (
                          <button
                            key={suggestion}
                            type="button"
                            disabled={isSubmitting}
                            onClick={() => dispatchPrompt(suggestion, false)}
                            className="rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2.5 py-1 text-[11px] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] disabled:pointer-events-none disabled:opacity-40"
                          >
                            {suggestion}
                          </button>
                        ))}
                      </div>
                    )}
                  </div>
                );
              })}

              {isSubmitting && (
                <div className="mr-auto flex w-full flex-col gap-2">
                  <div className="mr-auto flex items-center gap-2 rounded-2xl rounded-bl-sm border border-[var(--color-border-subtle)] bg-[var(--color-surface-muted)] px-3 py-2 text-xs text-[var(--color-text-secondary)]">
                    <Loader2 className="h-3.5 w-3.5 animate-spin text-[var(--color-accent-blue)]" />
                    <span>{t("agentBar.thinking")}</span>
                  </div>
                  {liveReactSteps.length > 0 && (
                    <ReactTraceList
                      steps={liveReactSteps}
                      onCompareRevision={onCompareRevision}
                      onRevertRevision={onRevertRevision}
                    />
                  )}
                </div>
              )}
            </div>
          </GlassIsland>
        )}
      </AnimatePresence>

      <GlassIsland
        surface="default"
        className={`studio-prompt pointer-events-auto p-2 shadow-2xl transition-colors duration-200 ${composerPositionClass} ${className || ""}`}
      >
        {showQuickPrompts && (
          <div
            data-testid="agent-quick-prompts"
            className="mb-1.5 flex flex-wrap items-center gap-1.5 px-1"
          >
            {quickPromptKeys.map((key) => {
              const text = t(key);
              return (
                <button
                  key={key}
                  type="button"
                  onClick={() => dispatchPrompt(text, false)}
                  className="rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2.5 py-1 text-[11px] text-[var(--color-text-secondary)] transition-colors hover:border-[var(--color-accent-blue)]/50 hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
                >
                  {text}
                </button>
              );
            })}
          </div>
        )}

        {isRunning && activeTask && (
          <motion.div
            key="running"
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            className="mb-1 flex flex-col gap-2 px-2 py-1"
          >
            <div className="flex items-center justify-between gap-3 text-xs">
              <div className="flex items-center gap-2">
                <div className="w-5 h-5 rounded-full bg-[var(--color-accent-blue)]/20 flex items-center justify-center">
                  <Loader2 className="w-3.5 h-3.5 text-[var(--color-accent-blue)] animate-spin" />
                </div>
                <span className="font-semibold text-[var(--color-text-primary)]">
                  {getToolDisplayName(activeTask.tool_name)}
                </span>
              </div>

              {(showToggle || onCancelTask) && (
                <div className="flex items-center gap-1">
                  {showToggle && (
                    <button
                      type="button"
                      onClick={() => setExpanded(!expanded)}
                      aria-expanded={expanded}
                      aria-label={
                        expanded ? t("agentBar.collapseDrawer") : t("agentBar.expandDrawer")
                      }
                      title={expanded ? t("agentBar.collapseDrawer") : t("agentBar.expandDrawer")}
                      className="p-1 rounded-full hover:bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)] transition-colors"
                    >
                      {expanded ? (
                        <ChevronDown className="w-3.5 h-3.5" />
                      ) : (
                        <ChevronUp className="w-3.5 h-3.5" />
                      )}
                    </button>
                  )}
                  {onCancelTask && (
                    <button
                      type="button"
                      onClick={onCancelTask}
                      className="p-1 rounded-full hover:bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] hover:text-[var(--color-text-primary)] transition-colors"
                      title={t("agentBar.cancelTask")}
                    >
                      <X className="w-3.5 h-3.5" />
                    </button>
                  )}
                </div>
              )}
            </div>

            <div className="flex items-center gap-2">
              <div className="relative h-2 flex-1 rounded-full bg-[var(--color-surface-hover)] overflow-hidden">
                <motion.div
                  className="absolute top-0 bottom-0 left-0 bg-gradient-to-r from-[var(--color-accent-blue)] via-[var(--color-accent-indigo)] to-[var(--color-accent-blue)] rounded-full shadow-sm"
                  style={{ width: `${Math.max(5, activeTask.progress)}%` }}
                  animate={{
                    backgroundPosition: ["0% 50%", "100% 50%"],
                  }}
                  transition={{
                    repeat: Number.POSITIVE_INFINITY,
                    duration: 2,
                    ease: "linear",
                  }}
                />
              </div>
              <span className="font-mono text-[var(--color-accent-blue)] font-bold text-xs w-9 text-right">
                {activeTask.progress}%
              </span>
            </div>
          </motion.div>
        )}

        {attachedMentions.length > 0 && (
          <div
            data-testid="agent-reference-chips"
            className="mb-1.5 flex flex-wrap items-center gap-1 px-2"
          >
            {attachedMentions.map((layer) => (
              <span
                key={layer.id}
                className="inline-flex items-center gap-1 rounded-[var(--radius-pill)] border border-[var(--color-accent-blue)]/40 bg-[var(--color-accent-blue)]/15 px-2 py-0.5 text-[11px] font-medium text-[var(--color-accent-blue)]"
              >
                <span className="max-w-36 truncate">@{layer.name}</span>
                <button
                  type="button"
                  aria-label={t("agentBar.removeReference", { name: layer.name })}
                  onClick={() => {
                    setPrompt((prev) => removeMentionFromPrompt(prev, layer.name));
                    promptInputRef.current?.focus();
                  }}
                  className="rounded-full p-0.5 hover:bg-[var(--color-accent-blue)]/20"
                >
                  <X className="h-2.5 w-2.5" />
                </button>
              </span>
            ))}
          </div>
        )}

        <form onSubmit={handleSubmit} className="flex items-end gap-1.5">
          <div className="flex items-center pb-2 pl-2 text-[var(--color-accent-blue)]">
            <Sparkles className="w-4 h-4" />
          </div>

          {hasSelection && (
            <button
              type="button"
              aria-pressed={effectiveIncludeSelection}
              onClick={handleToggleSelection}
              title={
                effectiveIncludeSelection
                  ? t("agentBar.selectionIncludedHint")
                  : t("agentBar.selectionExcludedHint")
              }
              className={`mb-1 shrink-0 rounded-[var(--radius-pill)] border px-2.5 py-1 text-[11px] font-medium transition-colors ${
                effectiveIncludeSelection
                  ? "border-[var(--color-accent-blue)]/40 bg-[var(--color-accent-blue)]/20 text-[var(--color-accent-blue)]"
                  : "border-[var(--color-border)] bg-[var(--color-surface-muted)] text-[var(--color-text-tertiary)] hover:text-[var(--color-text-secondary)]"
              }`}
            >
              {t("agentBar.selectionBadge")}
            </button>
          )}

          {layers.length > 0 && (
            <button
              type="button"
              onClick={toggleMentionPicker}
              disabled={attachedMentions.length >= MAX_REFERENCE_MENTIONS && !mention?.viaButton}
              aria-label={t("agentBar.mentionLayers")}
              title={t("agentBar.mentionLayers")}
              aria-expanded={Boolean(mention?.viaButton)}
              className={`mb-1 shrink-0 rounded-full p-1.5 transition-colors disabled:opacity-35 ${
                mention?.viaButton
                  ? "bg-[var(--color-accent-blue)]/20 text-[var(--color-accent-blue)]"
                  : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
              }`}
            >
              <AtSign className="h-3.5 w-3.5" />
            </button>
          )}

          <div className="relative flex-1 min-w-0">
            {mention && mentionMatches.length > 0 && (
              <ul
                aria-label={t("agentBar.mentionLayers")}
                className="absolute bottom-full left-0 mb-2 max-h-48 w-60 overflow-y-auto rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-glass-popover)] py-1 shadow-xl backdrop-blur-2xl"
              >
                {mentionMatches.map((layer, index) => {
                  const isAttached = attachedIds.has(layer.id);
                  const atLimit = !isAttached && attachedMentions.length >= MAX_REFERENCE_MENTIONS;
                  return (
                    <li key={layer.id}>
                      <button
                        type="button"
                        disabled={isAttached || atLimit}
                        onMouseDown={(event) => {
                          event.preventDefault();
                          selectMention(layer);
                        }}
                        className={`flex w-full items-center justify-between gap-1.5 px-2.5 py-1.5 text-left text-[11px] disabled:opacity-40 ${
                          index === mentionIndex
                            ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)]"
                            : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)]"
                        }`}
                      >
                        <span className="truncate">@{layer.name}</span>
                      </button>
                    </li>
                  );
                })}
              </ul>
            )}
            <textarea
              ref={promptInputRef}
              rows={1}
              value={prompt}
              onChange={(e) =>
                handlePromptChange(e.target.value, e.target.selectionStart ?? e.target.value.length)
              }
              onKeyDown={handlePromptKeyDown}
              placeholder={t("agentBar.placeholder")}
              className="w-full max-h-[112px] resize-none overflow-y-auto bg-transparent border-none text-sm leading-5 text-[var(--color-text-primary)] placeholder-[var(--color-text-tertiary)] focus:outline-none px-2 py-1.5 custom-scrollbar"
            />
          </div>

          {showToggle && !isRunning && (
            <button
              type="button"
              onClick={() => setExpanded(!expanded)}
              aria-expanded={expanded}
              aria-label={expanded ? t("agentBar.collapseDrawer") : t("agentBar.expandDrawer")}
              title={expanded ? t("agentBar.collapseDrawer") : t("agentBar.expandDrawer")}
              className="mb-1 p-1.5 rounded-full text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] transition-colors"
            >
              {expanded ? <ChevronDown className="w-4 h-4" /> : <ChevronUp className="w-4 h-4" />}
            </button>
          )}

          {isSubmitting && onCancelTurn ? (
            <button
              type="button"
              onClick={onCancelTurn}
              aria-label={t("agentBar.stopTurn")}
              title={t("agentBar.stopTurn")}
              className="mb-0.5 px-3.5 py-1.5 rounded-[var(--radius-pill)] border border-[var(--color-danger-border)] bg-[var(--color-danger-surface)] hover:brightness-110 text-[var(--color-danger-text)] font-medium text-xs shadow-sm transition-all flex items-center gap-1.5 shrink-0"
            >
              <Square className="w-3 h-3 fill-current" />
              <span>{t("agentBar.stopTurn")}</span>
            </button>
          ) : (
            <button
              type="submit"
              disabled={!prompt.trim() || isSubmitting}
              className="mb-0.5 px-3.5 py-1.5 rounded-[var(--radius-pill)] bg-[var(--color-accent-blue)] hover:brightness-110 disabled:opacity-30 disabled:pointer-events-none text-[var(--color-text-on-accent)] font-medium text-xs shadow-sm transition-all flex items-center gap-1 shrink-0"
            >
              {isSubmitting && <Loader2 className="w-3 h-3 animate-spin" />}
              <span>{t("agentBar.generate")}</span>
            </button>
          )}
        </form>

        <div className="mt-1.5 flex items-center justify-between gap-2 border-t border-[var(--color-border-subtle)] px-1.5 pt-1.5">
          <span className="text-[10px] font-medium text-[var(--color-text-tertiary)]">
            {t("agentBar.modeSelector.label")}
          </span>
          <fieldset
            aria-label={t("agentBar.modeSelector.label")}
            className="flex items-center gap-0.5 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] p-0.5"
          >
            {MODE_OPTIONS.map((option) => {
              const isActive = effectiveMode === option.value;
              return (
                <button
                  key={option.value}
                  type="button"
                  aria-pressed={isActive}
                  disabled={isModeDisabled}
                  onClick={() => handleSelectMode(option.value)}
                  className={`rounded-[7px] px-2 py-0.5 text-[11px] font-medium transition-colors disabled:pointer-events-none disabled:opacity-40 ${
                    isActive
                      ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
                      : "text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
                  }`}
                >
                  {t(option.labelKey)}
                </button>
              );
            })}
          </fieldset>
        </div>
      </GlassIsland>
    </>
  );
}

export default AgentBar;
