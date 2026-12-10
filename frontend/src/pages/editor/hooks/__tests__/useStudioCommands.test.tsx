import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, renderHook } from "@testing-library/react";
import type { ReactNode } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LayerNode, StylePreset } from "../../../../api/generated/types.gen";
import "../../../../i18n";
import { useStudioCommands } from "../useStudioCommands";

const mockUseStylePresets = vi.fn<() => { data?: { presets: StylePreset[] } }>();

vi.mock("../../../../features/style-presets/useStylePresets", () => ({
  useStylePresets: () => mockUseStylePresets(),
}));

const SAMPLE_PRESETS: StylePreset[] = [
  {
    id: "preset-film",
    name_en: "Kodak Warm",
    name_zh: "柯达暖调",
    adjustments: { exposure: 0.15, temperature: 12 },
  },
];

const RASTER_LAYER: LayerNode = {
  id: "layer-1",
  name: "Background",
  kind: "raster",
  visible: true,
  locked: false,
  opacity: 1,
  blend_mode: "normal",
  transform: { x: 0, y: 0, scale_x: 1, scale_y: 1, rotation: 0 },
  adjustments: { exposure: 0, contrast: 0, saturation: 0, temperature: 0 },
};

function createWrapper() {
  const queryClient = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return ({ children }: { children: ReactNode }) => (
    <QueryClientProvider client={queryClient}>{children}</QueryClientProvider>
  );
}

function makeOptions(overrides?: Partial<Parameters<typeof useStudioCommands>[0]>) {
  return {
    isEditingPaused: false,
    isAgentModeDisabled: false,
    activeLayer: RASTER_LAYER,
    canUndo: true,
    canRedo: true,
    canOpenSplit: true,
    agentMode: "auto" as const,
    onUndo: vi.fn(),
    onRedo: vi.fn(),
    onZoomToFit: vi.fn(),
    onToggleSplit: vi.fn(),
    onOpenExport: vi.fn(),
    onRequestInspectorTab: vi.fn(),
    onPreviewAdjustments: vi.fn(),
    onCommitAdjustments: vi.fn(),
    onResetAdjustments: vi.fn(),
    onSetAgentMode: vi.fn(),
    onFocusAgentBar: vi.fn(),
    ...overrides,
  };
}

describe("useStudioCommands", () => {
  afterEach(() => {
    cleanup();
    mockUseStylePresets.mockReset();
  });

  it("enforces strict isEditingPaused allowlist (only view and preferences remain enabled)", () => {
    mockUseStylePresets.mockReturnValue({ data: { presets: SAMPLE_PRESETS } });

    const { result } = renderHook(() => useStudioCommands(makeOptions({ isEditingPaused: true })), {
      wrapper: createWrapper(),
    });

    const enabledGroups = new Set(
      result.current.filter((item) => !item.disabled).map((item) => item.group),
    );
    expect(enabledGroups).toEqual(new Set(["view", "preferences"]));

    const nonAllowlisted = result.current.filter(
      (item) => item.group !== "view" && item.group !== "preferences",
    );
    expect(nonAllowlisted.length).toBeGreaterThan(0);
    expect(nonAllowlisted.every((item) => item.disabled === true)).toBe(true);
  });

  it("disables agent mode commands when isAgentModeDisabled is true", () => {
    mockUseStylePresets.mockReturnValue({ data: { presets: [] } });
    const onSetAgentMode = vi.fn();

    const { result } = renderHook(
      () => useStudioCommands(makeOptions({ isAgentModeDisabled: true, onSetAgentMode })),
      { wrapper: createWrapper() },
    );

    const modeCommands = result.current.filter((item) => item.id.startsWith("agent-mode-"));
    expect(modeCommands).toHaveLength(3);
    for (const cmd of modeCommands) {
      expect(cmd.disabled).toBe(true);
      cmd.onSelect();
    }
    expect(onSetAgentMode).not.toHaveBeenCalled();
  });

  it("omits presets group when presets list is empty or loading", () => {
    mockUseStylePresets.mockReturnValue({ data: undefined });

    const { result } = renderHook(() => useStudioCommands(makeOptions()), {
      wrapper: createWrapper(),
    });

    expect(result.current.some((item) => item.group === "presets")).toBe(false);
  });

  it("gates style presets and reset color by layer kind, lock state, and non-default adjustments", () => {
    mockUseStylePresets.mockReturnValue({ data: { presets: SAMPLE_PRESETS } });
    const onPreviewAdjustments = vi.fn();
    const onCommitAdjustments = vi.fn();

    const adjustedLayer: LayerNode = {
      ...RASTER_LAYER,
      adjustments: { exposure: 0, contrast: 0.3, saturation: 0, temperature: 0 },
    };

    const { result, rerender } = renderHook(
      ({ layer }: { layer: LayerNode | null }) =>
        useStudioCommands(
          makeOptions({
            activeLayer: layer,
            onPreviewAdjustments,
            onCommitAdjustments,
          }),
        ),
      {
        initialProps: { layer: RASTER_LAYER as LayerNode | null },
        wrapper: createWrapper(),
      },
    );

    // Zero adjustments -> Reset Color disabled, Preset enabled
    expect(result.current.find((c) => c.id === "edit-reset-color")?.disabled).toBe(true);
    const presetCmd = result.current.find((c) => c.id === "preset-preset-film");
    expect(presetCmd?.disabled).toBe(false);

    // Non-zero adjustments -> Reset Color enabled, Preset merges existing adjustments & commits
    rerender({ layer: adjustedLayer });
    expect(result.current.find((c) => c.id === "edit-reset-color")?.disabled).toBe(false);
    result.current.find((c) => c.id === "preset-preset-film")?.onSelect();
    expect(onPreviewAdjustments).toHaveBeenCalledWith({
      exposure: 0.15,
      temperature: 12,
    });
    expect(onCommitAdjustments).toHaveBeenCalledTimes(1);

    // Locked or text layer -> Preset disabled
    rerender({ layer: { ...adjustedLayer, locked: true } });
    expect(result.current.find((c) => c.id === "preset-preset-film")?.disabled).toBe(true);

    rerender({ layer: { ...adjustedLayer, kind: "text" } });
    expect(result.current.find((c) => c.id === "preset-preset-film")?.disabled).toBe(true);

    rerender({ layer: null });
    expect(result.current.find((c) => c.id === "preset-preset-film")?.disabled).toBe(true);
  });

  it("exposes help-shortcuts command in view group with ? shortcut", () => {
    mockUseStylePresets.mockReturnValue({ data: { presets: [] } });
    const onOpenShortcuts = vi.fn();

    const { result } = renderHook(() => useStudioCommands(makeOptions({ onOpenShortcuts })), {
      wrapper: createWrapper(),
    });

    const shortcutsCmd = result.current.find((c) => c.id === "help-shortcuts");
    expect(shortcutsCmd).toBeDefined();
    expect(shortcutsCmd?.group).toBe("view");
    expect(shortcutsCmd?.shortcut).toBe("?");
    shortcutsCmd?.onSelect();
    expect(onOpenShortcuts).toHaveBeenCalledTimes(1);
  });
});
