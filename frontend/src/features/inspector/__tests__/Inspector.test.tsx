import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen } from "@testing-library/react";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import type { LayerNode, StylePresetCatalogResponse } from "../../../api/generated/types.gen";
import i18n from "../../../i18n";
import { useViewportStore } from "../../../stores/useViewportStore";
import { FONT_FAMILIES, Inspector } from "../Inspector";

const sdk = vi.hoisted(() => ({
  listStylePresets: vi.fn(),
  getRevisionTree: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  listStylePresetsApiStylePresetsGet: sdk.listStylePresets,
  getSessionRevisionTreeApiSessionsSessionIdRevisionsTreeGet: sdk.getRevisionTree,
}));

const presetCatalog: StylePresetCatalogResponse = {
  presets: [
    {
      id: "japanese-fresh",
      name_en: "Japanese Fresh",
      name_zh: "日系清新",
      adjustments: {
        temperature: -0.15,
        saturation: -0.1,
        exposure: 0.1,
        highlights: 0.2,
        shadows: 0.15,
      },
    },
  ],
};

const textLayer: LayerNode = {
  id: "layer_t",
  name: "Title",
  kind: "text",
  role: "text",
  text_content: "Hello",
  font_family: "Inter",
  font_size: 32,
  font_color: "#FFFFFF",
  transform: { x: 0, y: 0, scale_x: 1, scale_y: 1, rotation: 0, flip_x: false, flip_y: false },
};

const rasterLayer: LayerNode = {
  id: "layer_r",
  name: "Base",
  kind: "raster",
  role: "base",
  transform: { x: 0, y: 0, scale_x: 1, scale_y: 1, rotation: 0, flip_x: false, flip_y: false },
};

const setup = (
  activeLayer: LayerNode | null,
  options: { selectionMaskId?: string | null } = {},
) => {
  const onUpdateLayer = vi.fn();
  const onPreviewAdjustments = vi.fn();
  const onCommitAdjustments = vi.fn();
  const onImportImageLayer = vi.fn();
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  render(
    <QueryClientProvider client={client}>
      <Inspector
        sessionId="session-1"
        layers={activeLayer ? [activeLayer] : []}
        activeLayer={activeLayer}
        selectionMaskId={options.selectionMaskId ?? null}
        canvasWidth={1080}
        canvasHeight={1080}
        onPreviewAdjustments={onPreviewAdjustments}
        onCommitAdjustments={onCommitAdjustments}
        onResetAdjustments={vi.fn()}
        onUpdateLayer={onUpdateLayer}
        onReorderLayer={vi.fn()}
        onDeleteLayer={vi.fn()}
        onImportImageLayer={onImportImageLayer}
      />
    </QueryClientProvider>,
  );
  return { onUpdateLayer, onPreviewAdjustments, onCommitAdjustments, onImportImageLayer };
};

const presetButtonName = () => (i18n.language.startsWith("zh") ? "日系清新" : "Japanese Fresh");

describe("Inspector text controls", () => {
  beforeEach(() => {
    sdk.listStylePresets.mockResolvedValue({ data: presetCatalog });
    useViewportStore.setState({ selectedLayerId: "layer_t" });
  });

  afterEach(() => {
    cleanup();
    sdk.listStylePresets.mockReset();
    useViewportStore.setState({ selectedLayerId: null });
  });

  it("text_section_visible for a text layer", () => {
    setup(textLayer);

    expect(screen.getByText(i18n.t("inspector.textSection"))).toBeTruthy();
    expect(
      (screen.getByLabelText(i18n.t("inspector.textContent")) as HTMLTextAreaElement).value,
    ).toBe("Hello");
    expect(
      screen.getByRole("combobox", { name: i18n.t("inspector.fontFamily") }).textContent,
    ).toContain("Inter");
    expect((screen.getByLabelText(i18n.t("inspector.fontSize")) as HTMLInputElement).value).toBe(
      "32",
    );
    expect((screen.getByLabelText(i18n.t("inspector.fontColor")) as HTMLInputElement).value).toBe(
      "#ffffff",
    );
  });

  it("text_section_hidden_for_raster", () => {
    setup(rasterLayer);

    expect(screen.queryByText(i18n.t("inspector.textSection"))).toBeNull();
    expect(screen.queryByLabelText(i18n.t("inspector.textContent"))).toBeNull();
  });

  it("text_controls_update_layer through the existing update path", () => {
    const { onUpdateLayer } = setup(textLayer);

    const content = screen.getByLabelText(i18n.t("inspector.textContent"));
    fireEvent.change(content, { target: { value: "New title" } });
    fireEvent.blur(content);
    expect(onUpdateLayer).toHaveBeenCalledWith("layer_t", { text_content: "New title" });

    const family = screen.getByRole("combobox", { name: i18n.t("inspector.fontFamily") });
    fireEvent.click(family);
    fireEvent.click(screen.getByRole("option", { name: "Georgia" }));
    expect(onUpdateLayer).toHaveBeenCalledWith("layer_t", { font_family: "Georgia" });

    const size = screen.getByLabelText(i18n.t("inspector.fontSize"));
    fireEvent.change(size, { target: { value: "48" } });
    fireEvent.blur(size);
    expect(onUpdateLayer).toHaveBeenCalledWith("layer_t", { font_size: 48 });

    const color = screen.getByLabelText(i18n.t("inspector.fontColor"));
    fireEvent.change(color, { target: { value: "#00ff00" } });
    expect(onUpdateLayer).toHaveBeenCalledWith("layer_t", { font_color: "#00FF00" });
  });

  it("font_list_is_curated", () => {
    setup(textLayer);

    const select = screen.getByRole("combobox", { name: i18n.t("inspector.fontFamily") });
    fireEvent.click(select);
    const options = screen.getAllByRole("option").map((option) => option.textContent?.trim() ?? "");

    expect(options).toEqual([...FONT_FAMILIES]);
  });

  it("shows a text badge and typographic thumbnail in the layer list", () => {
    setup(textLayer);

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.layersTab") }));

    expect(screen.getByText("Title")).toBeTruthy();
    expect(screen.getByText(i18n.t("inspector.textLayerBadge"))).toBeTruthy();
    expect(screen.queryByText("text")).toBeNull();
    expect(screen.getByTestId("layer-thumb-text-layer_t")).toBeTruthy();
  });
});

describe("Inspector compositing controls", () => {
  beforeEach(() => {
    sdk.listStylePresets.mockResolvedValue({ data: presetCatalog });
    useViewportStore.setState({ selectedLayerId: "layer_r" });
  });

  afterEach(() => {
    cleanup();
    sdk.listStylePresets.mockReset();
    useViewportStore.setState({ selectedLayerId: null });
  });

  it("updates the selected layer blend mode via custom glass select and renders raster thumbnail", () => {
    const rasterWithAsset: LayerNode = { ...rasterLayer, asset_id: "asset-123" };
    const { onUpdateLayer } = setup(rasterWithAsset);

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.layersTab") }));
    const thumb = screen.getByTestId("layer-thumb-raster-layer_r");
    expect(thumb.querySelector("img")?.getAttribute("src")).toBe("/api/assets/asset-123");

    const select = screen.getByRole("combobox", { name: i18n.t("inspector.blendMode") });
    expect(select.textContent).toContain(i18n.t("inspector.blendNormal"));

    fireEvent.click(select);
    fireEvent.click(screen.getByRole("option", { name: i18n.t("inspector.blendScreen") }));

    expect(onUpdateLayer).toHaveBeenCalledWith("layer_r", { blend_mode: "screen" });
  });

  it("binds the active selection and toggles mask inversion", () => {
    const { onUpdateLayer } = setup(rasterLayer, { selectionMaskId: "mask-1" });

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.layersTab") }));
    fireEvent.click(screen.getByRole("button", { name: i18n.t("inspector.useSelectionAsMask") }));

    expect(onUpdateLayer).toHaveBeenCalledWith("layer_r", {
      mask_asset_id: "mask-1",
      mask_inverted: false,
    });
  });

  it("inverts and clears an existing mask", () => {
    const masked: LayerNode = { ...rasterLayer, mask_asset_id: "mask-1" };
    const { onUpdateLayer } = setup(masked);

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.layersTab") }));
    fireEvent.click(screen.getByRole("button", { name: i18n.t("inspector.invertMask") }));
    expect(onUpdateLayer).toHaveBeenCalledWith("layer_r", {
      mask_asset_id: "mask-1",
      mask_inverted: true,
    });

    fireEvent.click(screen.getByRole("button", { name: i18n.t("inspector.clearMask") }));
    expect(onUpdateLayer).toHaveBeenCalledWith("layer_r", {
      mask_asset_id: null,
      mask_inverted: false,
    });
  });

  it("disables mask binding when no selection exists", () => {
    setup(rasterLayer);

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.layersTab") }));

    expect(
      (
        screen.getByRole("button", {
          name: i18n.t("inspector.useSelectionAsMask"),
        }) as HTMLButtonElement
      ).disabled,
    ).toBe(true);
  });

  it("forwards imported image files", () => {
    const { onImportImageLayer } = setup(rasterLayer);

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.layersTab") }));
    const input = screen.getByLabelText(i18n.t("inspector.importImageLayer")) as HTMLInputElement;
    const file = new File(["image"], "layer.png", { type: "image/png" });

    fireEvent.change(input, { target: { files: [file] } });

    expect(onImportImageLayer).toHaveBeenCalledWith(file);
  });
});

describe("Inspector style presets", () => {
  beforeEach(() => {
    sdk.listStylePresets.mockResolvedValue({ data: presetCatalog });
    useViewportStore.setState({ selectedLayerId: "layer_r" });
  });

  afterEach(() => {
    cleanup();
    sdk.listStylePresets.mockReset();
    useViewportStore.setState({ selectedLayerId: null });
  });

  it("style_preset_applies_partial_patch_and_commits_once", async () => {
    const layer: LayerNode = {
      ...rasterLayer,
      adjustments: { contrast: 0.5 },
    };
    const { onPreviewAdjustments, onCommitAdjustments } = setup(layer);

    fireEvent.click(await screen.findByRole("button", { name: presetButtonName() }));

    expect(onPreviewAdjustments).toHaveBeenCalledTimes(1);
    expect(onPreviewAdjustments).toHaveBeenCalledWith({
      temperature: -0.15,
      saturation: -0.1,
      exposure: 0.1,
      highlights: 0.2,
      shadows: 0.15,
    });
    expect(onCommitAdjustments).toHaveBeenCalledTimes(1);
  });

  it("style_preset_disabled_for_locked_raster_layer", async () => {
    const layer: LayerNode = { ...rasterLayer, locked: true };
    const { onPreviewAdjustments, onCommitAdjustments } = setup(layer);

    const button = await screen.findByRole("button", { name: presetButtonName() });
    expect((button as HTMLButtonElement).disabled).toBe(true);
    fireEvent.click(button);
    expect(onPreviewAdjustments).not.toHaveBeenCalled();
    expect(onCommitAdjustments).not.toHaveBeenCalled();
  });

  it("style_preset_hidden_for_text_layer", () => {
    setup(textLayer);

    expect(screen.queryByRole("button", { name: presetButtonName() })).toBeNull();
  });

  it("renders the 4th history tab and mounts VersionTreePanel", async () => {
    sdk.getRevisionTree.mockResolvedValue({
      data: {
        active_revision_id: "rev-0",
        active_branch: "main",
        branches: [
          {
            name: "main",
            head_revision_id: "rev-0",
            head_revision_number: 0,
            root_revision_id: "rev-0",
            revision_count: 1,
            is_active: true,
          },
        ],
        nodes: [
          {
            id: "rev-0",
            revision_number: 0,
            parent_revision_id: null,
            branch_name: "main",
            is_branch_root: false,
            action_summary: "Canvas initialized",
            created_at: "2026-11-30T10:00:00Z",
            children_ids: [],
          },
        ],
      },
    });
    setup(rasterLayer);

    fireEvent.click(screen.getByRole("tab", { name: i18n.t("inspector.historyTab") }));
    expect(await screen.findByTestId("version-tree-panel")).toBeTruthy();
  });
});
