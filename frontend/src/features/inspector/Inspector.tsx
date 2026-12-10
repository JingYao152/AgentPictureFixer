import type { ParseKeys } from "i18next";
import {
  ChevronDown,
  ChevronUp,
  Eye,
  EyeOff,
  GitBranch,
  Image as ImageIcon,
  ImagePlus,
  Layers,
  Lock,
  RotateCcw,
  Sliders,
  Sparkles,
  Trash2,
  Type as TypeIcon,
  Unlock,
  X,
} from "lucide-react";
import { AnimatePresence, motion } from "motion/react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";

import type {
  ColorAdjustments,
  LayerNode,
  SessionDetailResponse,
  StylePreset,
} from "../../api/generated/types.gen";
import { APPLE_SPRING, GlassIsland } from "../../components/ui/GlassIsland";
import { GlassSelect } from "../../components/ui/GlassSelect";
import { ScrubberSlider } from "../../components/ui/ScrubberSlider";
import { useViewportStore } from "../../stores/useViewportStore";
import type { ToolRunEvent } from "../agent-bar/useSSE";
import { AiToolsPanel, type FocusedAiToolTarget } from "../ai-tools/AiToolsPanel";
import { useStylePresets } from "../style-presets/useStylePresets";
import { VersionTreePanel } from "./VersionTreePanel";

export type InspectorTab = "adjustments" | "layers" | "ai" | "history";

export const FONT_FAMILIES = [
  "Inter",
  "system-ui",
  "Georgia",
  "Courier New",
  "Noto Sans SC",
] as const;

const BLEND_MODE_OPTIONS = ["normal", "multiply", "screen", "overlay", "soft_light"] as const;

const BLEND_MODE_LABELS: Record<(typeof BLEND_MODE_OPTIONS)[number], string> = {
  normal: "Normal",
  multiply: "Multiply",
  screen: "Screen",
  overlay: "Overlay",
  soft_light: "SoftLight",
};

const toColorInputValue = (value: string | undefined): string => {
  if (!value) return "#FFFFFF";
  if (value.startsWith("#")) {
    return value.length >= 7 ? value.slice(0, 7) : value;
  }
  const match = value.match(/rgba?\(\s*(\d+)\s*,\s*(\d+)\s*,\s*(\d+)/i);
  if (!match) return "#FFFFFF";
  return `#${match
    .slice(1, 4)
    .map((part) => Number(part).toString(16).padStart(2, "0"))
    .join("")}`;
};

interface TextLayerControlsProps {
  layer: LayerNode;
  onUpdate: (partial: Partial<LayerNode>) => void;
}

function TextLayerControls({ layer, onUpdate }: TextLayerControlsProps) {
  const { t } = useTranslation();
  const [draftText, setDraftText] = useState(layer.text_content ?? "");
  const [draftSize, setDraftSize] = useState(String(layer.font_size ?? 32));

  useEffect(() => {
    setDraftText(layer.text_content ?? "");
    setDraftSize(String(layer.font_size ?? 32));
  }, [layer.text_content, layer.font_size]);

  const commitText = () => {
    if (draftText !== (layer.text_content ?? "")) {
      onUpdate({ text_content: draftText });
    }
  };

  const commitSize = () => {
    const parsed = Number.parseInt(draftSize, 10);
    const next = Number.isFinite(parsed) ? Math.min(1000, Math.max(1, parsed)) : 32;
    setDraftSize(String(next));
    if (next !== (layer.font_size ?? 32)) {
      onUpdate({ font_size: next });
    }
  };

  return (
    <div className="flex flex-col gap-2 pt-0.5">
      <label className="flex flex-col gap-1 text-[11px] text-[var(--color-text-tertiary)]">
        <span>{t("inspector.textContent")}</span>
        <textarea
          aria-label={t("inspector.textContent")}
          value={draftText}
          rows={2}
          onChange={(e) => setDraftText(e.target.value)}
          onBlur={commitText}
          className="resize-none rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2 py-1 text-xs text-[var(--color-text-primary)] outline-none focus:border-[var(--color-accent-blue)]"
        />
      </label>

      <div className="flex items-center justify-between gap-2 text-[11px] text-[var(--color-text-tertiary)]">
        <span>{t("inspector.fontFamily")}</span>
        <GlassSelect
          ariaLabel={t("inspector.fontFamily")}
          value={layer.font_family ?? "Inter"}
          options={FONT_FAMILIES.map((family) => ({ value: family, label: family }))}
          onChange={(family) => onUpdate({ font_family: family })}
          align="right"
          buttonClassName="w-32 px-2 py-1 text-xs"
          menuClassName="w-36"
        />
      </div>

      <label className="flex items-center justify-between gap-2 text-[11px] text-[var(--color-text-tertiary)]">
        <span>{t("inspector.fontSize")}</span>
        <input
          aria-label={t("inspector.fontSize")}
          type="number"
          min={1}
          max={1000}
          value={draftSize}
          onChange={(e) => setDraftSize(e.target.value)}
          onBlur={commitSize}
          onKeyDown={(e) => {
            if (e.key === "Enter") commitSize();
          }}
          className="w-16 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-1.5 py-1 text-right text-xs text-[var(--color-text-primary)] outline-none focus:border-[var(--color-accent-blue)]"
        />
      </label>

      <label className="flex items-center justify-between gap-2 text-[11px] text-[var(--color-text-tertiary)]">
        <span>{t("inspector.fontColor")}</span>
        <input
          aria-label={t("inspector.fontColor")}
          type="color"
          value={toColorInputValue(layer.font_color)}
          onChange={(e) => onUpdate({ font_color: e.target.value.toUpperCase() })}
          className="h-6 w-10 cursor-pointer rounded border border-[var(--color-border)] bg-transparent"
        />
      </label>
    </div>
  );
}

function LayerThumbnail({
  layer,
  assetUrlMap,
}: {
  layer: LayerNode;
  assetUrlMap?: Record<string, string>;
}) {
  const [failed, setFailed] = useState(false);

  if (layer.kind === "text") {
    const accentColor = toColorInputValue(layer.font_color);
    return (
      <span
        data-testid={`layer-thumb-text-${layer.id}`}
        className="flex h-7 w-7 shrink-0 items-center justify-center rounded-md border border-[var(--color-border)] bg-[var(--color-surface-muted)]"
      >
        <TypeIcon className="h-3.5 w-3.5" style={{ color: accentColor }} />
      </span>
    );
  }

  const assetId = layer.asset_id ?? undefined;
  const src = assetId ? (assetUrlMap?.[assetId] ?? `/api/assets/${assetId}`) : null;

  return (
    <span
      data-testid={`layer-thumb-raster-${layer.id}`}
      className="checkerboard-thumb flex h-7 w-7 shrink-0 items-center justify-center overflow-hidden rounded-md border border-[var(--color-border)]"
    >
      {src && !failed ? (
        <img
          src={src}
          alt=""
          loading="lazy"
          onError={() => setFailed(true)}
          className="h-full w-full object-cover"
        />
      ) : (
        <ImageIcon className="h-3.5 w-3.5 text-[var(--color-text-tertiary)]" />
      )}
    </span>
  );
}

export interface InspectorProps {
  sessionId: string;
  layers: LayerNode[];
  activeLayer: LayerNode | null;
  assetUrlMap?: Record<string, string>;
  activeTask?: ToolRunEvent | null;
  selectionMaskId?: string | null;
  canvasWidth: number;
  canvasHeight: number;
  onPreviewAdjustments: (adjustments: ColorAdjustments) => void;
  onCommitAdjustments: () => void;
  onResetAdjustments: () => void;
  onUpdateLayer: (layerId: string, partial: Partial<LayerNode>) => void;
  onPreviewLayerOpacity?: (layerId: string, opacity: number) => void;
  onCommitLayerPreview?: () => void;
  onReorderLayer: (layerId: string, directionOrIndex: "up" | "down" | number) => void;
  onDeleteLayer: (layerId: string) => void;
  onImportImageLayer: (file: File) => void | Promise<void>;
  onTaskAccepted?: (task: { tool_run_id: string; tool_name: string }) => void;
  currentRevisionId?: string | null;
  onBeforeBranchSwitch?: () => Promise<{ proceed: boolean; expectedRevisionId?: string | null }>;
  onRevisionTreeSwitch?: (session: SessionDetailResponse) => void;
  requestedTab?: { tab: InspectorTab; seq: number } | null;
  focusedAiTool?: FocusedAiToolTarget | null;
  isDrawerMode?: boolean;
  isDrawerOpen?: boolean;
  onCloseDrawer?: () => void;
  className?: string;
}

function getFocusableElements(container: HTMLElement): HTMLElement[] {
  const selector = [
    "button:not([disabled])",
    "[href]",
    "input:not([disabled])",
    "select:not([disabled])",
    "textarea:not([disabled])",
    '[tabindex]:not([tabindex="-1"])',
  ].join(", ");
  return Array.from(container.querySelectorAll<HTMLElement>(selector)).filter(
    (el) => el.getAttribute("aria-hidden") !== "true",
  );
}

export function Inspector(props: InspectorProps) {
  const { t } = useTranslation();
  const { isDrawerMode = false, isDrawerOpen = true, onCloseDrawer, className } = props;
  const drawerRef = useRef<HTMLDivElement>(null);

  useEffect(() => {
    if (!isDrawerMode || !isDrawerOpen) return;
    const frame = requestAnimationFrame(() => {
      const container = drawerRef.current;
      if (!container) return;
      const focusables = getFocusableElements(container);
      (focusables[0] ?? container).focus();
    });
    return () => cancelAnimationFrame(frame);
  }, [isDrawerMode, isDrawerOpen]);

  useEffect(() => {
    if (!isDrawerMode || !isDrawerOpen || !onCloseDrawer) return;
    const handleKeyDown = (event: KeyboardEvent) => {
      if (event.defaultPrevented || event.isComposing || event.keyCode === 229) return;
      if (event.key === "Escape") {
        event.preventDefault();
        event.stopImmediatePropagation();
        onCloseDrawer();
        return;
      }
      if (event.key === "Tab" && drawerRef.current) {
        const focusables = getFocusableElements(drawerRef.current);
        if (focusables.length === 0) {
          event.preventDefault();
          drawerRef.current.focus();
          return;
        }
        const first = focusables[0];
        const last = focusables[focusables.length - 1];
        const active = document.activeElement;
        if (event.shiftKey) {
          if (active === first || !drawerRef.current.contains(active)) {
            event.preventDefault();
            last.focus();
          }
        } else if (active === last || !drawerRef.current.contains(active)) {
          event.preventDefault();
          first.focus();
        }
      }
    };
    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [isDrawerMode, isDrawerOpen, onCloseDrawer]);

  if (isDrawerMode) {
    return (
      <AnimatePresence>
        {isDrawerOpen && (
          <motion.div
            key="inspector-drawer-backdrop"
            data-testid="inspector-drawer-backdrop"
            initial={{ opacity: 0 }}
            animate={{ opacity: 1 }}
            exit={{ opacity: 0 }}
            transition={{ duration: 0.16 }}
            onClick={onCloseDrawer}
            className="fixed inset-0 z-50 bg-black/20 dark:bg-black/35"
          />
        )}
        {isDrawerOpen && (
          <GlassIsland
            ref={drawerRef}
            key="inspector-drawer-panel"
            // biome-ignore lint/a11y/useSemanticElements: animated GlassIsland modal drawer exposes role="dialog" per studio-layout spec
            role="dialog"
            aria-modal="true"
            aria-label={t("inspector.drawerLabel")}
            data-allow-command-palette="true"
            tabIndex={-1}
            surface="elevated"
            initial={{ x: 48, opacity: 0 }}
            animate={{ x: 0, opacity: 1 }}
            exit={{ x: 48, opacity: 0 }}
            transition={APPLE_SPRING}
            className={`studio-inspector is-expanded fixed right-3 top-[max(0.75rem,env(safe-area-inset-top))] bottom-[max(0.75rem,env(safe-area-inset-bottom))] z-50 w-[min(320px,calc(100vw-24px))] p-0 flex flex-col overflow-hidden text-xs outline-none ${
              className || ""
            }`}
          >
            <InspectorBody {...props} />
          </GlassIsland>
        )}
      </AnimatePresence>
    );
  }

  return (
    <GlassIsland
      className={`studio-inspector fixed right-4 top-20 bottom-20 z-40 w-[288px] p-0 flex flex-col overflow-hidden text-xs ${
        className || ""
      }`}
      initial={{ x: 20, opacity: 0 }}
      animate={{ x: 0, opacity: 1 }}
    >
      <InspectorBody {...props} />
    </GlassIsland>
  );
}

function InspectorBody({
  sessionId,
  layers,
  activeLayer,
  assetUrlMap,
  activeTask = null,
  selectionMaskId = null,
  canvasWidth,
  canvasHeight,
  onPreviewAdjustments,
  onCommitAdjustments,
  onResetAdjustments,
  onUpdateLayer,
  onPreviewLayerOpacity,
  onCommitLayerPreview,
  onReorderLayer,
  onDeleteLayer,
  onImportImageLayer,
  onTaskAccepted,
  currentRevisionId = null,
  onBeforeBranchSwitch,
  onRevisionTreeSwitch,
  requestedTab = null,
  focusedAiTool = null,
  isDrawerMode = false,
  onCloseDrawer,
}: InspectorProps) {
  const { t, i18n } = useTranslation();
  const [tab, setTab] = useState<InspectorTab>("adjustments");
  const [draggedLayerId, setDraggedLayerId] = useState<string | null>(null);
  const [dragOverIndex, setDragOverIndex] = useState<number | null>(null);
  const imageInputRef = useRef<HTMLInputElement>(null);
  const selectedLayerId = useViewportStore((state) => state.selectedLayerId);
  const setSelectedLayerId = useViewportStore((state) => state.setSelectedLayerId);

  useEffect(() => {
    if (requestedTab) {
      setTab(requestedTab.tab);
    }
  }, [requestedTab]);

  const presetsQuery = useStylePresets();

  const adjustments: ColorAdjustments = activeLayer?.adjustments || {};

  const presetName = (preset: StylePreset) =>
    i18n.language.startsWith("zh") ? preset.name_zh : preset.name_en;

  const canApplyPreset = activeLayer?.kind === "raster" && activeLayer?.locked !== true;

  const handleApplyPreset = (preset: StylePreset) => {
    if (!activeLayer?.id || !canApplyPreset) return;
    onPreviewAdjustments({ ...preset.adjustments });
    onCommitAdjustments();
  };

  const handleAdjust = (field: keyof ColorAdjustments, val: number) => {
    onPreviewAdjustments({
      ...adjustments,
      [field]: val,
    });
  };

  return (
    <>
      {isDrawerMode && (
        <div className="flex items-center justify-between border-b border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-3 py-2">
          <span className="text-xs font-semibold text-[var(--color-text-primary)]">
            {t("inspector.drawerLabel")}
          </span>
          <button
            type="button"
            onClick={onCloseDrawer}
            aria-label={t("inspector.closeDrawer")}
            title={t("inspector.closeDrawer")}
            className="flex h-8 w-8 items-center justify-center rounded-[var(--radius-control)] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
          >
            <X className="h-4 w-4" />
          </button>
        </div>
      )}

      {/* Tabs Header */}
      <div
        role="tablist"
        aria-label={t("inspector.adjustTab")}
        className="studio-inspector-tabs grid grid-cols-4 border-b border-[var(--color-border)] p-1 gap-0.5 bg-[var(--color-surface-subtle)]"
      >
        <button
          type="button"
          role="tab"
          aria-selected={tab === "adjustments"}
          title={t("inspector.adjustTab")}
          onClick={() => setTab("adjustments")}
          className={`min-w-0 px-1 py-1.5 flex items-center justify-center gap-1 rounded-[var(--radius-control)] text-[11px] font-medium transition-all ${
            tab === "adjustments"
              ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
              : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
          }`}
        >
          <Sliders className="w-3 h-3 shrink-0" />
          <span className="truncate">{t("inspector.adjustTab")}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "layers"}
          title={t("inspector.layersTab")}
          onClick={() => setTab("layers")}
          className={`min-w-0 px-1 py-1.5 flex items-center justify-center gap-1 rounded-[var(--radius-control)] text-[11px] font-medium transition-all ${
            tab === "layers"
              ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
              : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
          }`}
        >
          <Layers className="w-3 h-3 shrink-0" />
          <span className="truncate">{t("inspector.layersTab")}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "ai"}
          title={t("inspector.aiTab")}
          onClick={() => setTab("ai")}
          className={`min-w-0 px-1 py-1.5 flex items-center justify-center gap-1 rounded-[var(--radius-control)] text-[11px] font-medium transition-all ${
            tab === "ai"
              ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
              : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
          }`}
        >
          <Sparkles className="w-3 h-3 shrink-0" />
          <span className="truncate">{t("inspector.aiTab")}</span>
        </button>
        <button
          type="button"
          role="tab"
          aria-selected={tab === "history"}
          title={t("inspector.historyTab")}
          onClick={() => setTab("history")}
          className={`min-w-0 px-1 py-1.5 flex items-center justify-center gap-1 rounded-[var(--radius-control)] text-[11px] font-medium transition-all ${
            tab === "history"
              ? "bg-[var(--color-surface-active)] text-[var(--color-text-primary)] shadow-sm"
              : "text-[var(--color-text-secondary)] hover:text-[var(--color-text-primary)] hover:bg-[var(--color-surface-muted)]"
          }`}
        >
          <GitBranch className="w-3 h-3 shrink-0" />
          <span className="truncate">{t("inspector.historyTab")}</span>
        </button>
      </div>

      {/* Content Container */}
      <div className="studio-inspector-content flex-1 overflow-y-auto px-4 py-3 custom-scrollbar">
        {tab === "adjustments" ? (
          activeLayer ? (
            <div className="flex flex-col gap-4">
              {/* Header with Reset */}
              <div className="flex justify-between items-center pb-2 border-b border-[var(--color-border)]">
                <span className="font-semibold text-[var(--color-text-primary)] truncate max-w-[170px]">
                  {activeLayer.name}
                </span>
                <button
                  type="button"
                  onClick={onResetAdjustments}
                  className="flex items-center gap-1 text-[10px] text-[var(--color-text-tertiary)] hover:text-[var(--color-accent-amber)] transition-colors px-1.5 py-0.5 rounded hover:bg-[var(--color-surface-muted)]"
                  title={t("inspector.resetAllAdjustments")}
                >
                  <RotateCcw className="w-3 h-3" />
                  <span>{t("inspector.reset")}</span>
                </button>
              </div>

              {activeLayer.kind === "raster" && (presetsQuery.data?.presets.length ?? 0) > 0 && (
                <div className="flex flex-col gap-1.5">
                  <span className="text-[11px] font-semibold text-[var(--color-text-tertiary)] uppercase tracking-wider">
                    {t("inspector.stylePresets")}
                  </span>
                  <fieldset
                    aria-label={t("inspector.stylePresets")}
                    className="flex flex-wrap gap-1.5"
                  >
                    {(presetsQuery.data?.presets ?? []).map((preset) => (
                      <button
                        key={preset.id}
                        type="button"
                        disabled={!canApplyPreset}
                        title={
                          canApplyPreset ? presetName(preset) : t("inspector.presetUnavailable")
                        }
                        onClick={() => handleApplyPreset(preset)}
                        className="rounded-[var(--radius-pill)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2.5 py-1 text-[11px] font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)] disabled:opacity-40 disabled:pointer-events-none"
                      >
                        {presetName(preset)}
                      </button>
                    ))}
                  </fieldset>
                </div>
              )}

              {/* Text properties */}
              {activeLayer.kind === "text" && (
                <details open className="group flex flex-col gap-1">
                  <summary className="flex items-center justify-between cursor-pointer list-none [&::-webkit-details-marker]:hidden select-none py-1 text-[11px] font-semibold text-[var(--color-text-tertiary)] uppercase tracking-wider hover:text-[var(--color-text-primary)] transition-colors">
                    <span>{t("inspector.textSection")}</span>
                    <ChevronDown className="w-3.5 h-3.5 transition-transform group-open:rotate-180" />
                  </summary>
                  <TextLayerControls
                    key={activeLayer.id}
                    layer={activeLayer}
                    onUpdate={(partial) => activeLayer.id && onUpdateLayer(activeLayer.id, partial)}
                  />
                </details>
              )}

              {/* Group 1: Light */}
              <details open className="group flex flex-col gap-1">
                <summary className="flex items-center justify-between cursor-pointer list-none [&::-webkit-details-marker]:hidden select-none py-1 text-[11px] font-semibold text-[var(--color-text-tertiary)] uppercase tracking-wider hover:text-[var(--color-text-primary)] transition-colors">
                  <span>{t("inspector.light")}</span>
                  <ChevronDown className="w-3.5 h-3.5 transition-transform group-open:rotate-180" />
                </summary>
                <div className="flex flex-col gap-1 pt-0.5">
                  <ScrubberSlider
                    label={t("inspector.exposure")}
                    value={adjustments.exposure ?? 0}
                    onChange={(v) => handleAdjust("exposure", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.contrast")}
                    value={adjustments.contrast ?? 0}
                    onChange={(v) => handleAdjust("contrast", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.highlights")}
                    value={adjustments.highlights ?? 0}
                    onChange={(v) => handleAdjust("highlights", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.shadows")}
                    value={adjustments.shadows ?? 0}
                    onChange={(v) => handleAdjust("shadows", v)}
                    onCommit={onCommitAdjustments}
                  />
                </div>
              </details>

              {/* Group 2: Color */}
              <details
                open
                className="group flex flex-col gap-1 pt-2 border-t border-[var(--color-border)]"
              >
                <summary className="flex items-center justify-between cursor-pointer list-none [&::-webkit-details-marker]:hidden select-none py-1 text-[11px] font-semibold text-[var(--color-text-tertiary)] uppercase tracking-wider hover:text-[var(--color-text-primary)] transition-colors">
                  <span>{t("inspector.color")}</span>
                  <ChevronDown className="w-3.5 h-3.5 transition-transform group-open:rotate-180" />
                </summary>
                <div className="flex flex-col gap-1 pt-0.5">
                  <ScrubberSlider
                    label={t("inspector.temperature")}
                    value={adjustments.temperature ?? 0}
                    onChange={(v) => handleAdjust("temperature", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.tint")}
                    value={adjustments.tint ?? 0}
                    onChange={(v) => handleAdjust("tint", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.saturation")}
                    value={adjustments.saturation ?? 0}
                    onChange={(v) => handleAdjust("saturation", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.vibrance")}
                    value={adjustments.vibrance ?? 0}
                    onChange={(v) => handleAdjust("vibrance", v)}
                    onCommit={onCommitAdjustments}
                  />
                </div>
              </details>

              {/* Group 3: Details */}
              <details
                open
                className="group flex flex-col gap-1 pt-2 border-t border-[var(--color-border)]"
              >
                <summary className="flex items-center justify-between cursor-pointer list-none [&::-webkit-details-marker]:hidden select-none py-1 text-[11px] font-semibold text-[var(--color-text-tertiary)] uppercase tracking-wider hover:text-[var(--color-text-primary)] transition-colors">
                  <span>{t("inspector.details")}</span>
                  <ChevronDown className="w-3.5 h-3.5 transition-transform group-open:rotate-180" />
                </summary>
                <div className="flex flex-col gap-1 pt-0.5">
                  <ScrubberSlider
                    label={t("inspector.sharpen")}
                    min={0.0}
                    max={1.0}
                    value={adjustments.sharpen ?? 0}
                    onChange={(v) => handleAdjust("sharpen", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.clarity")}
                    value={adjustments.clarity ?? 0}
                    onChange={(v) => handleAdjust("clarity", v)}
                    onCommit={onCommitAdjustments}
                  />
                  <ScrubberSlider
                    label={t("inspector.vignette")}
                    value={adjustments.vignette ?? 0}
                    onChange={(v) => handleAdjust("vignette", v)}
                    onCommit={onCommitAdjustments}
                  />
                </div>
              </details>
            </div>
          ) : (
            <div className="py-12 text-center text-[var(--color-text-tertiary)]">
              {t("inspector.noLayerSelected")}
            </div>
          )
        ) : tab === "ai" ? (
          <AiToolsPanel
            sessionId={sessionId}
            activeLayerId={activeLayer?.id ?? null}
            selectionMaskId={selectionMaskId}
            activeTask={activeTask}
            canvasWidth={canvasWidth}
            canvasHeight={canvasHeight}
            focusedTool={focusedAiTool}
            onTaskAccepted={onTaskAccepted}
            layers={layers.map((layer) => ({
              id: layer.id ?? "",
              name: layer.name ?? "",
              visible: layer.visible,
              role: layer.role,
            }))}
          />
        ) : tab === "history" ? (
          <VersionTreePanel
            sessionId={sessionId}
            currentRevisionId={currentRevisionId}
            onBeforeBranchSwitch={onBeforeBranchSwitch}
            onSessionSwitched={onRevisionTreeSwitch}
          />
        ) : (
          /* Layers Tab */
          <div className="flex flex-col gap-2">
            <div>
              <button
                type="button"
                onClick={() => imageInputRef.current?.click()}
                className="flex w-full items-center justify-center gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-subtle)] px-2.5 py-1.5 text-[11px] font-medium text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] hover:text-[var(--color-text-primary)]"
              >
                <ImagePlus className="h-3.5 w-3.5" />
                <span>{t("inspector.importImageLayer")}</span>
              </button>
              <input
                ref={imageInputRef}
                type="file"
                accept="image/jpeg,image/png,image/webp"
                className="hidden"
                aria-label={t("inspector.importImageLayer")}
                onChange={(event) => {
                  const file = event.target.files?.[0];
                  event.target.value = "";
                  if (file) void onImportImageLayer(file);
                }}
              />
            </div>
            {layers.length === 0 ? (
              <div className="py-12 text-center text-[var(--color-text-tertiary)]">
                {t("inspector.emptyDocument")}
              </div>
            ) : (
              [...layers].reverse().map((layer, reverseIndex) => {
                const isSelected = selectedLayerId === layer.id;
                const actualIndex = layers.length - 1 - reverseIndex;
                const canMoveUp = actualIndex < layers.length - 1;
                const canMoveDown = actualIndex > 0;

                return (
                  <div
                    key={layer.id}
                    draggable={!layer.locked}
                    onDragStart={(e) => {
                      if (!layer.id) return;
                      e.dataTransfer.setData("text/plain", layer.id);
                      setDraggedLayerId(layer.id);
                    }}
                    onDragEnd={() => {
                      setDraggedLayerId(null);
                      setDragOverIndex(null);
                    }}
                    onDragOver={(e) => {
                      e.preventDefault();
                      e.dataTransfer.dropEffect = "move";
                      if (dragOverIndex !== actualIndex) {
                        setDragOverIndex(actualIndex);
                      }
                    }}
                    onDragLeave={() => {
                      if (dragOverIndex === actualIndex) {
                        setDragOverIndex(null);
                      }
                    }}
                    onDrop={(e) => {
                      e.preventDefault();
                      setDraggedLayerId(null);
                      setDragOverIndex(null);
                      const sourceId = e.dataTransfer.getData("text/plain") || draggedLayerId;
                      if (!sourceId || sourceId === layer.id) return;
                      onReorderLayer(sourceId, actualIndex);
                    }}
                    className={`flex flex-col gap-2 p-2.5 rounded-[var(--radius-control)] border transition-all ${
                      draggedLayerId === layer.id ? "opacity-40" : ""
                    } ${
                      dragOverIndex === actualIndex && draggedLayerId !== layer.id
                        ? "border-[var(--color-accent-blue)] bg-[var(--color-surface-hover)]"
                        : isSelected
                          ? "bg-[var(--color-surface-active)] border-[var(--color-accent-blue)] text-[var(--color-text-primary)] shadow-sm"
                          : "bg-[var(--color-surface-subtle)] border-[var(--color-border-subtle)] text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)]"
                    }`}
                  >
                    <div className="flex items-center justify-between gap-1.5">
                      <button
                        type="button"
                        onClick={() => layer.id && setSelectedLayerId(layer.id)}
                        className="flex min-w-0 flex-1 items-center gap-2 text-left hover:text-[var(--color-text-primary)] transition-colors"
                      >
                        <LayerThumbnail layer={layer} assetUrlMap={assetUrlMap} />
                        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
                          <span className="truncate font-medium text-xs" title={layer.name}>
                            {layer.name}
                          </span>
                          {(layer.role || layer.kind === "text" || layer.simulated) && (
                            <div className="flex flex-wrap items-center gap-1">
                              {layer.role && !(layer.kind === "text" && layer.role === "text") && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-[var(--color-surface-hover)] text-[var(--color-text-tertiary)] uppercase font-mono">
                                  {layer.role}
                                </span>
                              )}
                              {layer.kind === "text" && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded bg-[var(--color-accent-blue)]/15 text-[var(--color-accent-blue)] uppercase font-mono">
                                  {t("inspector.textLayerBadge")}
                                </span>
                              )}
                              {layer.simulated && (
                                <span className="text-[10px] px-1.5 py-0.5 rounded border border-[var(--color-warning-border)] bg-[var(--color-warning-surface)] text-[var(--color-warning-text)] uppercase font-mono">
                                  {t("inspector.simulatedBadge")}
                                </span>
                              )}
                            </div>
                          )}
                        </div>
                      </button>

                      {/* Controls */}
                      <div className="flex shrink-0 items-center gap-0.5">
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            if (layer.id) {
                              onUpdateLayer(layer.id, { visible: !(layer.visible ?? true) });
                            }
                          }}
                          className="p-1 hover:text-[var(--color-text-primary)] rounded transition-colors"
                          title={t(
                            (layer.visible ?? true) ? "inspector.hideLayer" : "inspector.showLayer",
                          )}
                        >
                          {(layer.visible ?? true) ? (
                            <Eye className="w-3.5 h-3.5" />
                          ) : (
                            <EyeOff className="w-3.5 h-3.5 text-[var(--color-text-tertiary)]" />
                          )}
                        </button>
                        <button
                          type="button"
                          onClick={(e) => {
                            e.stopPropagation();
                            if (layer.id) {
                              onUpdateLayer(layer.id, { locked: !(layer.locked ?? false) });
                            }
                          }}
                          className="p-1 hover:text-[var(--color-text-primary)] rounded transition-colors"
                          title={t(layer.locked ? "inspector.unlockLayer" : "inspector.lockLayer")}
                        >
                          {layer.locked ? (
                            <Lock className="w-3.5 h-3.5 text-[var(--color-accent-amber)]" />
                          ) : (
                            <Unlock className="w-3.5 h-3.5 text-[var(--color-text-tertiary)]" />
                          )}
                        </button>
                        <button
                          type="button"
                          disabled={!canMoveUp}
                          onClick={(e) => {
                            e.stopPropagation();
                            if (layer.id) onReorderLayer(layer.id, "up");
                          }}
                          className="p-1 hover:text-[var(--color-text-primary)] disabled:opacity-20 rounded transition-colors"
                          title={t("inspector.moveUp")}
                        >
                          <ChevronUp className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={!canMoveDown}
                          onClick={(e) => {
                            e.stopPropagation();
                            if (layer.id) onReorderLayer(layer.id, "down");
                          }}
                          className="p-1 hover:text-[var(--color-text-primary)] disabled:opacity-20 rounded transition-colors"
                          title={t("inspector.moveDown")}
                        >
                          <ChevronDown className="w-3.5 h-3.5" />
                        </button>
                        <button
                          type="button"
                          disabled={layer.locked}
                          onClick={(e) => {
                            e.stopPropagation();
                            if (layer.id) onDeleteLayer(layer.id);
                          }}
                          className="p-1 hover:text-[var(--color-accent-red)] disabled:opacity-20 rounded transition-colors"
                          title={t("inspector.deleteLayer")}
                        >
                          <Trash2 className="w-3.5 h-3.5" />
                        </button>
                      </div>
                    </div>

                    {/* Opacity Scrubber when selected */}
                    {isSelected && (
                      <div
                        className="flex flex-col gap-2 pt-1.5 border-t border-[var(--color-border)]"
                        onPointerDown={(e) => e.stopPropagation()}
                      >
                        <ScrubberSlider
                          label={t("inspector.opacity")}
                          min={0.0}
                          max={1.0}
                          defaultValue={1.0}
                          unit="%"
                          value={layer.opacity ?? 1.0}
                          onChange={(val) => {
                            if (!layer.id) return;
                            if (onPreviewLayerOpacity) {
                              onPreviewLayerOpacity(layer.id, val);
                            } else {
                              onUpdateLayer(layer.id, { opacity: val });
                            }
                          }}
                          onCommit={onCommitLayerPreview}
                        />
                        <div className="flex items-center justify-between gap-2 text-[10px] text-[var(--color-text-tertiary)]">
                          <span>{t("inspector.blendMode")}</span>
                          <GlassSelect
                            ariaLabel={t("inspector.blendMode")}
                            value={layer.blend_mode ?? "normal"}
                            disabled={layer.locked}
                            options={BLEND_MODE_OPTIONS.map((mode) => ({
                              value: mode,
                              label: t(`inspector.blend${BLEND_MODE_LABELS[mode]}` as ParseKeys),
                            }))}
                            onChange={(nextMode) => {
                              if (layer.id) {
                                onUpdateLayer(layer.id, {
                                  blend_mode: nextMode as NonNullable<LayerNode["blend_mode"]>,
                                });
                              }
                            }}
                            align="right"
                            buttonClassName="w-28 px-2 py-1 text-[10px]"
                            menuClassName="w-32"
                          />
                        </div>
                        <div className="flex flex-wrap gap-1.5">
                          {layer.mask_asset_id ? (
                            <>
                              <button
                                type="button"
                                aria-pressed={layer.mask_inverted ?? false}
                                disabled={layer.locked}
                                onClick={() => {
                                  if (layer.id) {
                                    onUpdateLayer(layer.id, {
                                      mask_asset_id: layer.mask_asset_id ?? null,
                                      mask_inverted: !(layer.mask_inverted ?? false),
                                    });
                                  }
                                }}
                                className="rounded-[var(--radius-control)] border border-[var(--color-border)] px-2 py-1 text-[10px] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] disabled:opacity-30 aria-pressed:border-[var(--color-accent-blue)] aria-pressed:text-[var(--color-accent-blue)]"
                              >
                                {t("inspector.invertMask")}
                              </button>
                              <button
                                type="button"
                                disabled={layer.locked}
                                onClick={() => {
                                  if (layer.id) {
                                    onUpdateLayer(layer.id, {
                                      mask_asset_id: null,
                                      mask_inverted: false,
                                    });
                                  }
                                }}
                                className="rounded-[var(--radius-control)] border border-[var(--color-border)] px-2 py-1 text-[10px] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] disabled:opacity-30"
                              >
                                {t("inspector.clearMask")}
                              </button>
                            </>
                          ) : (
                            <button
                              type="button"
                              disabled={layer.locked || !selectionMaskId}
                              onClick={() => {
                                if (layer.id && selectionMaskId) {
                                  onUpdateLayer(layer.id, {
                                    mask_asset_id: selectionMaskId,
                                    mask_inverted: false,
                                  });
                                }
                              }}
                              className="rounded-[var(--radius-control)] border border-[var(--color-border)] px-2 py-1 text-[10px] text-[var(--color-text-secondary)] transition-colors hover:bg-[var(--color-surface-hover)] disabled:opacity-30"
                            >
                              {t("inspector.useSelectionAsMask")}
                            </button>
                          )}
                        </div>
                      </div>
                    )}
                  </div>
                );
              })
            )}
          </div>
        )}
      </div>
    </>
  );
}

export default Inspector;
