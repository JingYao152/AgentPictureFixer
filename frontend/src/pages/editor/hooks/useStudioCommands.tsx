import {
  Bot,
  Brush,
  Columns2,
  Crop,
  Download,
  GitBranch,
  Hand,
  Keyboard,
  Languages,
  Layers,
  Maximize,
  Moon,
  MousePointer2,
  Palette,
  Pipette,
  Redo2,
  RotateCcw,
  Sliders,
  Sparkles,
  Sun,
  Type,
  Undo2,
  ZoomIn,
  ZoomOut,
} from "lucide-react";
import { useMemo } from "react";
import { useTranslation } from "react-i18next";
import type { ColorAdjustments, LayerNode, StylePreset } from "../../../api/generated/types.gen";
import type { AgentExecutionMode } from "../../../features/agent-bar/AgentBar";
import {
  type StudioCommandItem,
  hasNonDefaultAdjustments,
} from "../../../features/command-palette/commandTypes";
import type { InspectorTab } from "../../../features/inspector/Inspector";
import { useStylePresets } from "../../../features/style-presets/useStylePresets";
import { usePreferencesStore, useResolvedTheme } from "../../../stores/usePreferencesStore";
import { type CanvasTool, useViewportStore } from "../../../stores/useViewportStore";

const EMPTY_PRESETS: readonly StylePreset[] = [];

export interface UseStudioCommandsOptions {
  isEditingPaused: boolean;
  isAgentModeDisabled?: boolean;
  activeLayer: LayerNode | null;
  canUndo: boolean;
  canRedo: boolean;
  canOpenSplit: boolean;
  agentMode: AgentExecutionMode;
  onUndo: () => void;
  onRedo: () => void;
  onZoomToFit: () => void;
  onToggleSplit: () => void;
  onOpenExport: () => void;
  onRequestInspectorTab: (tab: InspectorTab) => void;
  onPreviewAdjustments: (adjustments: ColorAdjustments) => void;
  onCommitAdjustments: () => void;
  onResetAdjustments: () => void;
  onSetAgentMode: (mode: AgentExecutionMode) => void;
  onFocusAgentBar: () => void;
  onOpenShortcuts?: () => void;
}

export function useStudioCommands({
  isEditingPaused,
  isAgentModeDisabled = false,
  activeLayer,
  canUndo,
  canRedo,
  canOpenSplit,
  agentMode,
  onUndo,
  onRedo,
  onZoomToFit,
  onToggleSplit,
  onOpenExport,
  onRequestInspectorTab,
  onPreviewAdjustments,
  onCommitAdjustments,
  onResetAdjustments,
  onSetAgentMode,
  onFocusAgentBar,
  onOpenShortcuts,
}: Readonly<UseStudioCommandsOptions>): StudioCommandItem[] {
  const { t, i18n } = useTranslation();
  const activeTool = useViewportStore((state) => state.activeTool);
  const setActiveTool = useViewportStore((state) => state.setActiveTool);
  const isSplitView = useViewportStore((state) => state.isSplitView);
  const zoomIn = useViewportStore((state) => state.zoomIn);
  const zoomOut = useViewportStore((state) => state.zoomOut);
  const zoomTo = useViewportStore((state) => state.zoomTo);

  const resolvedTheme = useResolvedTheme();
  const setTheme = usePreferencesStore((state) => state.setTheme);
  const language = usePreferencesStore((state) => state.language);
  const setLanguage = usePreferencesStore((state) => state.setLanguage);

  const presetsQuery = useStylePresets();
  const presets = presetsQuery.data?.presets ?? EMPTY_PRESETS;

  return useMemo<StudioCommandItem[]>(() => {
    const toolsGroup = t("commandPalette.groups.tools");
    const viewGroup = t("commandPalette.groups.view");
    const editGroup = t("commandPalette.groups.edit");
    const presetsGroup = t("commandPalette.groups.presets");
    const agentGroup = t("commandPalette.groups.agent");
    const prefsGroup = t("commandPalette.groups.preferences");

    const canApplyRasterAdjustments =
      !isEditingPaused &&
      Boolean(activeLayer?.id) &&
      activeLayer?.kind === "raster" &&
      activeLayer?.locked !== true;
    const canResetColor =
      canApplyRasterAdjustments && hasNonDefaultAdjustments(activeLayer?.adjustments);

    const selectTool = (tool: CanvasTool) => {
      if (isEditingPaused) return;
      setActiveTool(tool);
    };

    const items: StudioCommandItem[] = [
      // Tools
      {
        id: "tool-select",
        group: "tools",
        groupLabel: toolsGroup,
        label: t("commandPalette.commands.toolSelect"),
        keywords: ["select", "move", "transform", "选择", "移动", "变换", "tool"],
        shortcut: "V",
        icon: <MousePointer2 className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        active: !isEditingPaused && activeTool === "select",
        onSelect: () => selectTool("select"),
      },
      {
        id: "tool-hand",
        group: "tools",
        groupLabel: toolsGroup,
        label: t("commandPalette.commands.toolHand"),
        keywords: ["hand", "pan", "grab", "抓手", "平移", "画布"],
        shortcut: "H",
        icon: <Hand className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        active: !isEditingPaused && activeTool === "hand",
        onSelect: () => selectTool("hand"),
      },
      {
        id: "tool-crop",
        group: "tools",
        groupLabel: toolsGroup,
        label: t("commandPalette.commands.toolCrop"),
        keywords: ["crop", "trim", "cut", "裁剪", "裁切"],
        shortcut: "C",
        icon: <Crop className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        active: !isEditingPaused && activeTool === "crop",
        onSelect: () => selectTool("crop"),
      },
      {
        id: "tool-text",
        group: "tools",
        groupLabel: toolsGroup,
        label: t("commandPalette.commands.toolText"),
        keywords: ["text", "type", "font", "文字", "文本", "标题"],
        shortcut: "T",
        icon: <Type className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        active: !isEditingPaused && activeTool === "text",
        onSelect: () => selectTool("text"),
      },
      {
        id: "tool-eyedropper",
        group: "tools",
        groupLabel: toolsGroup,
        label: t("commandPalette.commands.toolEyedropper"),
        keywords: ["eyedropper", "color", "sampler", "pick", "吸管", "取色器"],
        shortcut: "I",
        icon: <Pipette className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        active: !isEditingPaused && activeTool === "eyedropper",
        onSelect: () => selectTool("eyedropper"),
      },
      {
        id: "tool-brush",
        group: "tools",
        groupLabel: toolsGroup,
        label: t("commandPalette.commands.toolBrush"),
        keywords: ["brush", "mask", "selection", "paint", "sam2", "画笔", "选区", "蒙版"],
        shortcut: "B",
        icon: <Brush className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        active: !isEditingPaused && activeTool === "brush",
        onSelect: () => selectTool("brush"),
      },

      // View & Compare (always available, including Split Compare)
      {
        id: "view-zoom-fit",
        group: "view",
        groupLabel: viewGroup,
        label: t("commandPalette.commands.zoomFit"),
        keywords: ["zoom", "fit", "canvas", "reset view", "适应", "缩放", "画布"],
        shortcut: "⌘0",
        icon: <Maximize className="h-3.5 w-3.5" />,
        onSelect: onZoomToFit,
      },
      {
        id: "view-zoom-100",
        group: "view",
        groupLabel: viewGroup,
        label: t("commandPalette.commands.zoom100"),
        keywords: ["zoom", "100%", "actual size", "原始尺寸", "实际大小", "缩放"],
        shortcut: "⌘1",
        icon: <Maximize className="h-3.5 w-3.5" />,
        onSelect: () => zoomTo(1),
      },
      {
        id: "view-zoom-in",
        group: "view",
        groupLabel: viewGroup,
        label: t("commandPalette.commands.zoomIn"),
        keywords: ["zoom in", "magnify", "放大", "缩放"],
        shortcut: "⌘+",
        icon: <ZoomIn className="h-3.5 w-3.5" />,
        onSelect: zoomIn,
      },
      {
        id: "view-zoom-out",
        group: "view",
        groupLabel: viewGroup,
        label: t("commandPalette.commands.zoomOut"),
        keywords: ["zoom out", "shrink", "缩小", "缩放"],
        shortcut: "⌘-",
        icon: <ZoomOut className="h-3.5 w-3.5" />,
        onSelect: zoomOut,
      },
      {
        id: "view-toggle-split",
        group: "view",
        groupLabel: viewGroup,
        label: isSplitView
          ? t("commandPalette.commands.exitSplitCompare")
          : t("commandPalette.commands.toggleSplitCompare"),
        keywords: ["split", "compare", "before", "after", "diff", "分屏", "对比", "退出分屏"],
        icon: <Columns2 className="h-3.5 w-3.5" />,
        disabled: !isSplitView && !canOpenSplit,
        active: isSplitView,
        onSelect: onToggleSplit,
      },
      {
        id: "help-shortcuts",
        group: "view",
        groupLabel: viewGroup,
        label: t("commandPalette.commands.keyboardShortcuts"),
        keywords: [
          "shortcuts",
          "keyboard",
          "hotkeys",
          "help",
          "cheatsheet",
          "?",
          "快捷键",
          "热键",
          "帮助",
        ],
        shortcut: "?",
        icon: <Keyboard className="h-3.5 w-3.5" />,
        onSelect: () => onOpenShortcuts?.(),
      },

      // Edit & Panels
      {
        id: "edit-undo",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.undo"),
        keywords: ["undo", "revert", "back", "撤销"],
        shortcut: "⌘Z",
        icon: <Undo2 className="h-3.5 w-3.5" />,
        disabled: isEditingPaused || !canUndo,
        onSelect: onUndo,
      },
      {
        id: "edit-redo",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.redo"),
        keywords: ["redo", "forward", "重做"],
        shortcut: "⇧⌘Z",
        icon: <Redo2 className="h-3.5 w-3.5" />,
        disabled: isEditingPaused || !canRedo,
        onSelect: onRedo,
      },
      {
        id: "edit-export",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.openExport"),
        keywords: ["export", "download", "save", "png", "jpg", "psd", "zip", "导出", "下载"],
        icon: <Download className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        onSelect: onOpenExport,
      },
      {
        id: "panel-adjustments",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.tabAdjustments"),
        keywords: ["adjust", "color", "exposure", "inspector", "调色", "调整", "面板"],
        icon: <Sliders className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        onSelect: () => onRequestInspectorTab("adjustments"),
      },
      {
        id: "panel-layers",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.tabLayers"),
        keywords: ["layers", "stack", "inspector", "图层", "面板"],
        icon: <Layers className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        onSelect: () => onRequestInspectorTab("layers"),
      },
      {
        id: "panel-ai-tools",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.tabAiTools"),
        keywords: ["ai", "tools", "remove background", "upscale", "inpaint", "AI工具", "智能工具"],
        icon: <Sparkles className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        onSelect: () => onRequestInspectorTab("ai"),
      },
      {
        id: "panel-history",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.tabHistory"),
        keywords: ["history", "version", "branch", "tree", "历史", "版本树", "分支"],
        icon: <GitBranch className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        onSelect: () => onRequestInspectorTab("history"),
      },
      {
        id: "edit-reset-color",
        group: "edit",
        groupLabel: editGroup,
        label: t("commandPalette.commands.resetColor"),
        keywords: ["reset", "color", "adjustments", "clear", "重置", "恢复默认", "调色"],
        icon: <RotateCcw className="h-3.5 w-3.5" />,
        disabled: !canResetColor,
        onSelect: () => {
          if (!canResetColor) return;
          onResetAdjustments();
        },
      },
    ];

    // Style Presets (omit group completely if presets array is empty/loading)
    for (const preset of presets) {
      const displayName = i18n.language.startsWith("zh") ? preset.name_zh : preset.name_en;
      items.push({
        id: `preset-${preset.id}`,
        group: "presets",
        groupLabel: presetsGroup,
        label: t("commandPalette.commands.applyPreset", { name: displayName }),
        keywords: [
          "preset",
          "style",
          "filter",
          "color",
          "预设",
          "风格",
          preset.name_en,
          preset.name_zh,
          preset.id,
        ],
        icon: <Palette className="h-3.5 w-3.5" />,
        disabled: !canApplyRasterAdjustments,
        onSelect: () => {
          if (!canApplyRasterAdjustments) return;
          onPreviewAdjustments({ ...preset.adjustments });
          onCommitAdjustments();
        },
      });
    }

    // AI Agent
    items.push(
      {
        id: "agent-focus",
        group: "agent",
        groupLabel: agentGroup,
        label: t("commandPalette.commands.focusAgent"),
        keywords: ["agent", "ai", "chat", "prompt", "assistant", "智能体", "对话", "助手"],
        icon: <Sparkles className="h-3.5 w-3.5" />,
        disabled: isEditingPaused,
        onSelect: onFocusAgentBar,
      },
      {
        id: "agent-mode-auto",
        group: "agent",
        groupLabel: agentGroup,
        label: t("commandPalette.commands.agentModeAuto"),
        keywords: ["agent", "mode", "auto", "自动模式", "智能体"],
        icon: <Bot className="h-3.5 w-3.5" />,
        disabled: isEditingPaused || isAgentModeDisabled,
        active: !isEditingPaused && agentMode === "auto",
        onSelect: () => {
          if (!isEditingPaused && !isAgentModeDisabled) onSetAgentMode("auto");
        },
      },
      {
        id: "agent-mode-react",
        group: "agent",
        groupLabel: agentGroup,
        label: t("commandPalette.commands.agentModeReact"),
        keywords: ["agent", "mode", "react", "iterative", "迭代模式", "智能体"],
        icon: <Bot className="h-3.5 w-3.5" />,
        disabled: isEditingPaused || isAgentModeDisabled,
        active: !isEditingPaused && agentMode === "react",
        onSelect: () => {
          if (!isEditingPaused && !isAgentModeDisabled) onSetAgentMode("react");
        },
      },
      {
        id: "agent-mode-plan",
        group: "agent",
        groupLabel: agentGroup,
        label: t("commandPalette.commands.agentModePlan"),
        keywords: ["agent", "mode", "plan", "dag", "计划模式", "智能体"],
        icon: <Bot className="h-3.5 w-3.5" />,
        disabled: isEditingPaused || isAgentModeDisabled,
        active: !isEditingPaused && agentMode === "plan",
        onSelect: () => {
          if (!isEditingPaused && !isAgentModeDisabled) onSetAgentMode("plan");
        },
      },
    );

    // Preferences (always available, including Split Compare)
    const nextTheme = resolvedTheme === "dark" ? "light" : "dark";
    const nextLanguage = language === "zh-CN" ? "en" : "zh-CN";
    items.push(
      {
        id: "pref-toggle-theme",
        group: "preferences",
        groupLabel: prefsGroup,
        label:
          nextTheme === "light"
            ? t("commandPalette.commands.switchToLight")
            : t("commandPalette.commands.switchToDark"),
        keywords: ["theme", "dark", "light", "appearance", "主题", "深色", "浅色", "外观"],
        icon:
          nextTheme === "light" ? (
            <Sun className="h-3.5 w-3.5" />
          ) : (
            <Moon className="h-3.5 w-3.5" />
          ),
        onSelect: () => setTheme(nextTheme),
      },
      {
        id: "pref-toggle-language",
        group: "preferences",
        groupLabel: prefsGroup,
        label:
          nextLanguage === "zh-CN"
            ? t("commandPalette.commands.switchToZh")
            : t("commandPalette.commands.switchToEn"),
        keywords: ["language", "locale", "chinese", "english", "语言", "中文", "英文"],
        icon: <Languages className="h-3.5 w-3.5" />,
        onSelect: () => setLanguage(nextLanguage),
      },
    );

    return items;
  }, [
    activeLayer,
    activeTool,
    agentMode,
    canOpenSplit,
    canRedo,
    canUndo,
    i18n.language,
    isAgentModeDisabled,
    isEditingPaused,
    isSplitView,
    language,
    onCommitAdjustments,
    onFocusAgentBar,
    onOpenExport,
    onOpenShortcuts,
    onPreviewAdjustments,
    onRedo,
    onRequestInspectorTab,
    onResetAdjustments,
    onSetAgentMode,
    onToggleSplit,
    onUndo,
    onZoomToFit,
    presets,
    resolvedTheme,
    setActiveTool,
    setLanguage,
    setTheme,
    t,
    zoomIn,
    zoomOut,
    zoomTo,
  ]);
}
