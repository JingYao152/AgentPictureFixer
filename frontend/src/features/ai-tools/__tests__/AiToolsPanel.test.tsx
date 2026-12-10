import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import type { ParseKeys } from "i18next";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import type { ToolRunEvent } from "../../agent-bar/useSSE";
import { AiToolsPanel } from "../AiToolsPanel";

const sdk = vi.hoisted(() => ({
  executeTool: vi.fn(),
  generateCandidates: vi.fn(),
  getCapabilities: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  executeToolApiSessionsSessionIdExecuteToolPost: sdk.executeTool,
  generateCandidatesApiSessionsSessionIdGeneratePost: sdk.generateCandidates,
  getProviderCapabilitiesApiProvidersCapabilitiesGet: sdk.getCapabilities,
}));

const capabilities = {
  mode: "hybrid",
  tasks: [
    { task: "generate", providers: ["fal"], resolves_to_mock: false },
    { task: "remove_background", providers: [], resolves_to_mock: true },
    { task: "inpaint", providers: ["fal"], resolves_to_mock: false },
    { task: "decompose_layers", providers: ["fal"], resolves_to_mock: false },
    { task: "relight", providers: ["fal"], resolves_to_mock: false },
    { task: "upscale", providers: ["fal"], resolves_to_mock: false },
    { task: "ocr", providers: [], resolves_to_mock: true },
  ],
};

interface PanelProps {
  activeLayerId?: string | null;
  selectionMaskId?: string | null;
  activeTask?: ToolRunEvent | null;
  canvasWidth?: number;
  canvasHeight?: number;
  layers?: Array<{ id: string; name: string; visible?: boolean; role?: string }>;
  onTaskAccepted?: (task: { tool_run_id: string; tool_name: string }) => void;
}

function renderPanel(props: PanelProps = {}) {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
  });
  const element = (next: PanelProps) => (
    <QueryClientProvider client={client}>
      <AiToolsPanel
        sessionId="session-1"
        activeLayerId={next.activeLayerId ?? "layer-1"}
        selectionMaskId={next.selectionMaskId ?? null}
        activeTask={next.activeTask ?? null}
        canvasWidth={next.canvasWidth ?? 1080}
        canvasHeight={next.canvasHeight ?? 1080}
        layers={next.layers ?? []}
        onTaskAccepted={next.onTaskAccepted}
      />
    </QueryClientProvider>
  );
  const result = render(element(props));
  return { ...result, rerenderPanel: (next: PanelProps) => result.rerender(element(next)) };
}

function runButton(toolKey: ParseKeys) {
  return screen.getByRole("button", {
    name: i18n.t("aiTools.runTool", { tool: i18n.t(toolKey) }),
  }) as HTMLButtonElement;
}

describe("AiToolsPanel", () => {
  beforeEach(() => {
    sdk.getCapabilities.mockResolvedValue({ data: capabilities });
    sdk.executeTool.mockResolvedValue({ data: { tool_run_id: "run-1", status: "queued" } });
    sdk.generateCandidates.mockResolvedValue({ data: { tool_run_id: "run-2", status: "queued" } });
  });

  afterEach(() => {
    cleanup();
    sdk.executeTool.mockReset();
    sdk.generateCandidates.mockReset();
    sdk.getCapabilities.mockReset();
  });

  it("renders the direct AI tool entries", async () => {
    renderPanel();

    expect(await screen.findByText(i18n.t("aiTools.tools.generateImage.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.removeBackground.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.decomposeLayers.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.selectRegion.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.extractObject.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.eraseSelection.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.replaceSelection.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.replaceBackground.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.relight.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.upscale.name"))).toBeTruthy();
    expect(screen.getByText(i18n.t("aiTools.tools.outpaintUpscale.name"))).toBeTruthy();
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("discloses mock tasks and disables OCR extraction", async () => {
    renderPanel();

    expect(await screen.findByText(i18n.t("aiTools.status.mock"))).toBeTruthy();
    expect(
      (screen.getByLabelText(i18n.t("aiTools.fields.includeText")) as HTMLInputElement).disabled,
    ).toBe(true);
    expect(screen.getByText(i18n.t("aiTools.hints.ocrUnavailable"))).toBeTruthy();
  });

  it("requires a selection for selection tools", async () => {
    const { rerender } = renderPanel();
    await screen.findByText(i18n.t("aiTools.status.mock"));

    expect(runButton("aiTools.tools.eraseSelection.name").disabled).toBe(true);
    expect(screen.getAllByText(i18n.t("aiTools.hints.selectionRequired")).length).toBeGreaterThan(
      0,
    );

    const client = new QueryClient({
      defaultOptions: { queries: { retry: false }, mutations: { retry: false } },
    });
    rerender(
      <QueryClientProvider client={client}>
        <AiToolsPanel sessionId="session-1" activeLayerId="layer-1" selectionMaskId="mask-1" />
      </QueryClientProvider>,
    );

    await waitFor(() =>
      expect(runButton("aiTools.tools.eraseSelection.name").disabled).toBe(false),
    );
  });

  it("submits selection parameters and the prompt", async () => {
    renderPanel({ selectionMaskId: "mask-1" });
    await screen.findByText(i18n.t("aiTools.status.mock"));

    const prompt = screen.getByLabelText(
      i18n.t("aiTools.fields.promptFor", {
        tool: i18n.t("aiTools.tools.replaceSelection.name"),
      }),
    ) as HTMLInputElement;
    expect(runButton("aiTools.tools.replaceSelection.name").disabled).toBe(true);

    fireEvent.change(prompt, { target: { value: "sunset" } });
    expect(runButton("aiTools.tools.replaceSelection.name").disabled).toBe(false);
    fireEvent.click(runButton("aiTools.tools.replaceSelection.name"));

    await waitFor(() => expect(sdk.executeTool).toHaveBeenCalledTimes(1));
    expect(sdk.executeTool.mock.calls[0][0].body).toEqual({
      tool_name: "replace_selection",
      input_params: {
        layer_id: "layer-1",
        mask_asset_id: "mask-1",
        prompt: "sunset",
      },
    });
  });

  it("submits decompose and upscale parameters", async () => {
    sdk.getCapabilities.mockResolvedValue({
      data: {
        ...capabilities,
        tasks: capabilities.tasks.map((task) =>
          task.task === "ocr" ? { ...task, providers: ["fal"], resolves_to_mock: false } : task,
        ),
      },
    });
    renderPanel();
    await screen.findByText(i18n.t("aiTools.status.mock"));

    fireEvent.click(screen.getByLabelText(i18n.t("aiTools.fields.includeText")));
    fireEvent.click(runButton("aiTools.tools.decomposeLayers.name"));

    await waitFor(() => expect(sdk.executeTool).toHaveBeenCalledTimes(1));
    expect(sdk.executeTool.mock.calls[0][0].body).toEqual({
      tool_name: "decompose_layers",
      input_params: { include_text: true },
    });

    fireEvent.click(screen.getAllByRole("button", { name: "4x" })[0]);
    fireEvent.click(runButton("aiTools.tools.upscale.name"));

    await waitFor(() => expect(sdk.executeTool).toHaveBeenCalledTimes(2));
    expect(sdk.executeTool.mock.calls[1][0].body).toEqual({
      tool_name: "upscale",
      input_params: { scale: 4 },
    });
  });

  it("submits generate, selection, extraction, and outpaint entries", async () => {
    renderPanel({ selectionMaskId: "mask-1", canvasWidth: 640, canvasHeight: 480 });
    await screen.findByText(i18n.t("aiTools.status.mock"));

    const promptFor = (key: ParseKeys) =>
      screen.getByLabelText(
        i18n.t("aiTools.fields.promptFor", { tool: i18n.t(key) }),
      ) as HTMLInputElement;

    fireEvent.change(promptFor("aiTools.tools.generateImage.name"), {
      target: { value: "a red apple" },
    });
    fireEvent.click(runButton("aiTools.tools.generateImage.name"));
    await waitFor(() => expect(sdk.generateCandidates).toHaveBeenCalledTimes(1));
    expect(sdk.generateCandidates.mock.calls[0][0]).toMatchObject({
      body: { prompt: "a red apple", count: 4 },
      path: { session_id: "session-1" },
    });

    fireEvent.change(promptFor("aiTools.tools.selectRegion.name"), {
      target: { value: "blue car" },
    });
    fireEvent.click(runButton("aiTools.tools.selectRegion.name"));
    await waitFor(() => expect(sdk.executeTool).toHaveBeenCalledTimes(1));
    expect(sdk.executeTool.mock.calls[0][0].body).toEqual({
      tool_name: "select_region_by_prompt",
      input_params: { prompt: "blue car" },
    });

    fireEvent.change(promptFor("aiTools.tools.extractObject.name"), {
      target: { value: "person" },
    });
    fireEvent.click(runButton("aiTools.tools.extractObject.name"));
    await waitFor(() => expect(sdk.executeTool).toHaveBeenCalledTimes(2));
    expect(sdk.executeTool.mock.calls[1][0].body).toEqual({
      tool_name: "extract_object_to_layer",
      input_params: {
        layer_id: "layer-1",
        mask_asset_id: "mask-1",
        prompt: "person",
      },
    });

    fireEvent.click(screen.getAllByRole("button", { name: "4x" })[0]);
    fireEvent.click(runButton("aiTools.tools.outpaintUpscale.name"));
    await waitFor(() => expect(sdk.executeTool).toHaveBeenCalledTimes(3));
    expect(sdk.executeTool.mock.calls[2][0].body).toEqual({
      tool_name: "outpaint_and_upscale",
      input_params: { scale: 4, target_width: 640, target_height: 480 },
    });
  });

  it("attaches reference layers to generative and inpaint runs", async () => {
    renderPanel({
      selectionMaskId: "mask-1",
      layers: [
        { id: "ref-1", name: "ProductBag" },
        { id: "ref-2", name: "StyleRef", visible: false },
      ],
    });
    await screen.findByText(i18n.t("aiTools.status.mock"));

    const prompt = screen.getByLabelText(
      i18n.t("aiTools.fields.promptFor", {
        tool: i18n.t("aiTools.tools.replaceSelection.name"),
      }),
    ) as HTMLInputElement;
    fireEvent.change(prompt, { target: { value: "put the bag in hand" } });
    fireEvent.click(screen.getAllByRole("button", { name: "ProductBag" })[0]);
    fireEvent.click(runButton("aiTools.tools.replaceSelection.name"));

    await waitFor(() => expect(sdk.executeTool).toHaveBeenCalledTimes(1));
    expect(sdk.executeTool.mock.calls[0][0].body.input_params).toEqual({
      layer_id: "layer-1",
      mask_asset_id: "mask-1",
      prompt: "put the bag in hand",
      reference_layer_ids: ["ref-1"],
    });

    const generatePrompt = screen.getByLabelText(
      i18n.t("aiTools.fields.promptFor", {
        tool: i18n.t("aiTools.tools.generateImage.name"),
      }),
    ) as HTMLInputElement;
    fireEvent.change(generatePrompt, { target: { value: "catalog scene" } });
    fireEvent.click(screen.getAllByRole("button", { name: "StyleRef" })[0]);
    fireEvent.click(runButton("aiTools.tools.generateImage.name"));

    await waitFor(() => expect(sdk.generateCandidates).toHaveBeenCalledTimes(1));
    expect(sdk.generateCandidates.mock.calls[0][0].body).toMatchObject({
      prompt: "catalog scene",
      reference_layer_ids: ["ref-1", "ref-2"],
    });
  });

  it("caps reference selection at four layers", async () => {
    renderPanel({
      layers: ["A", "B", "C", "D", "E"].map((name, index) => ({
        id: `ref-${index}`,
        name,
      })),
    });
    await screen.findByText(i18n.t("aiTools.status.mock"));

    for (const name of ["A", "B", "C", "D"]) {
      fireEvent.click(screen.getAllByRole("button", { name })[0]);
    }

    expect((screen.getAllByRole("button", { name: "E" })[0] as HTMLButtonElement).disabled).toBe(
      true,
    );
  });

  it("seeds the queued run from the accepted 202 response", async () => {
    const onTaskAccepted = vi.fn();
    renderPanel({ onTaskAccepted });

    await screen.findByText(i18n.t("aiTools.status.mock"));
    fireEvent.click(runButton("aiTools.tools.removeBackground.name"));

    await waitFor(() =>
      expect(onTaskAccepted).toHaveBeenCalledWith({
        tool_run_id: "run-1",
        tool_name: "remove_background",
      }),
    );
  });

  it("blocks duplicate submissions while a task is active", async () => {
    const activeTask: ToolRunEvent = {
      event_type: "progress",
      session_id: "session-1",
      tool_run_id: "run-1",
      tool_name: "remove_background",
      progress: 20,
      status: "running",
    };
    renderPanel({ activeTask });

    await screen.findByText(i18n.t("aiTools.status.mock"));

    expect(runButton("aiTools.tools.removeBackground.name").disabled).toBe(true);
    expect(screen.getByText(i18n.t("aiTools.hints.busy"))).toBeTruthy();
    // Progress stays in the Agent Bar; the panel never renders a second bar.
    expect(screen.queryByRole("progressbar")).toBeNull();
  });

  it("explains a busy-session rejection and stays disabled until that run settles", async () => {
    sdk.executeTool.mockRejectedValue({
      error_code: "session.execution_in_progress",
      params: { tool_name: "remove_background", active_run_id: "run-other" },
    });
    const { rerenderPanel } = renderPanel();

    await screen.findByText(i18n.t("aiTools.status.mock"));
    fireEvent.click(runButton("aiTools.tools.removeBackground.name"));

    expect((await screen.findByRole("alert")).textContent).toContain(
      i18n.t("errors.session.execution_in_progress", {
        tool_name: i18n.t("aiTools.tools.removeBackground.name"),
      }),
    );
    expect(runButton("aiTools.tools.removeBackground.name").disabled).toBe(true);

    rerenderPanel({
      activeTask: {
        event_type: "run_queued",
        session_id: "session-1",
        tool_run_id: "run-other",
        tool_name: "remove_background",
        progress: 0,
        status: "queued",
      },
    });
    expect(runButton("aiTools.tools.removeBackground.name").disabled).toBe(true);

    rerenderPanel({ activeTask: null });
    await waitFor(() =>
      expect(runButton("aiTools.tools.removeBackground.name").disabled).toBe(false),
    );
    expect(screen.queryByRole("alert")).toBeNull();
  });

  it("shows a localized error and recovers", async () => {
    sdk.executeTool.mockRejectedValue({ error_code: "task.execution_failed" });
    renderPanel();

    await screen.findByText(i18n.t("aiTools.status.mock"));
    fireEvent.click(runButton("aiTools.tools.removeBackground.name"));

    expect((await screen.findByRole("alert")).textContent).toContain(
      i18n.t("errors.task.execution_failed"),
    );
    await waitFor(() =>
      expect(runButton("aiTools.tools.removeBackground.name").disabled).toBe(false),
    );
  });

  it("groups tools into collapsible categories and prioritizes local selection when a mask is active", async () => {
    const { container } = renderPanel({
      selectionMaskId: "mask-1",
      layers: [{ id: "ref-1", name: "Base" }],
    });

    await screen.findByText(i18n.t("aiTools.status.mock"));
    expect(screen.getAllByTestId("ai-tools-shared-references")).toHaveLength(1);

    const categories = Array.from(container.querySelectorAll("details"));
    expect(categories.map((el) => el.getAttribute("data-testid"))).toEqual([
      "ai-category-localSelection",
      "ai-category-mattingAndLayers",
      "ai-category-sceneAndEnhancement",
    ]);
    expect(categories[0]?.open).toBe(true);
  });
});
