import { useMutation, useQuery } from "@tanstack/react-query";
import type { ParseKeys } from "i18next";
import {
  AlertCircle,
  ChevronDown,
  Eraser,
  Expand,
  ImageOff,
  ImagePlus,
  Layers,
  Loader2,
  Maximize2,
  Paintbrush,
  Play,
  Scissors,
  Sparkles,
  Sun,
  Wand2,
} from "lucide-react";
import { useEffect, useRef, useState } from "react";
import { useTranslation } from "react-i18next";
import {
  executeToolApiSessionsSessionIdExecuteToolPost,
  generateCandidatesApiSessionsSessionIdGeneratePost,
  getProviderCapabilitiesApiProvidersCapabilitiesGet,
} from "../../api/generated/sdk.gen";
import type {
  ProviderCapabilitiesResponse,
  ProviderTaskCapability,
  VisionTask,
} from "../../api/generated/types.gen";
import { resolveErrorMessage } from "../../i18n/errorMessage";
import type { ToolRunEvent } from "../agent-bar/useSSE";

export type AiToolName =
  | "remove_background"
  | "decompose_layers"
  | "erase_selection"
  | "replace_selection"
  | "replace_background"
  | "relight"
  | "upscale"
  | "generate_image"
  | "select_region_by_prompt"
  | "extract_object_to_layer"
  | "outpaint_and_upscale";

type AiCategoryId = "mattingAndLayers" | "localSelection" | "sceneAndEnhancement";

type ParamKind =
  | "none"
  | "decompose"
  | "prompt"
  | "scale"
  | "generate"
  | "select"
  | "extract"
  | "outpaint";

interface AiToolDef {
  tool: AiToolName;
  category: AiCategoryId;
  task: VisionTask;
  icon: typeof Sparkles;
  labelKey: ParseKeys;
  descriptionKey: ParseKeys;
  param: ParamKind;
  requiresSelection?: boolean;
  requiresLayer?: boolean;
}

const AI_CATEGORIES: ReadonlyArray<{ id: AiCategoryId; labelKey: ParseKeys }> = [
  { id: "mattingAndLayers", labelKey: "aiTools.categories.mattingAndLayers" as ParseKeys },
  { id: "localSelection", labelKey: "aiTools.categories.localSelection" as ParseKeys },
  { id: "sceneAndEnhancement", labelKey: "aiTools.categories.sceneAndEnhancement" as ParseKeys },
];

const AI_TOOLS: AiToolDef[] = [
  {
    tool: "generate_image",
    category: "sceneAndEnhancement",
    task: "generate",
    icon: Sparkles,
    labelKey: "aiTools.tools.generateImage.name" as ParseKeys,
    descriptionKey: "aiTools.tools.generateImage.description" as ParseKeys,
    param: "generate",
  },
  {
    tool: "remove_background",
    category: "mattingAndLayers",
    task: "remove_background",
    icon: ImageOff,
    labelKey: "aiTools.tools.removeBackground.name" as ParseKeys,
    descriptionKey: "aiTools.tools.removeBackground.description" as ParseKeys,
    param: "none",
  },
  {
    tool: "decompose_layers",
    category: "mattingAndLayers",
    task: "decompose_layers",
    icon: Layers,
    labelKey: "aiTools.tools.decomposeLayers.name" as ParseKeys,
    descriptionKey: "aiTools.tools.decomposeLayers.description" as ParseKeys,
    param: "decompose",
  },
  {
    tool: "select_region_by_prompt",
    category: "localSelection",
    task: "decompose_layers",
    icon: Wand2,
    labelKey: "aiTools.tools.selectRegion.name" as ParseKeys,
    descriptionKey: "aiTools.tools.selectRegion.description" as ParseKeys,
    param: "select",
  },
  {
    tool: "extract_object_to_layer",
    category: "mattingAndLayers",
    task: "decompose_layers",
    icon: Scissors,
    labelKey: "aiTools.tools.extractObject.name" as ParseKeys,
    descriptionKey: "aiTools.tools.extractObject.description" as ParseKeys,
    param: "extract",
    requiresLayer: true,
  },
  {
    tool: "erase_selection",
    category: "localSelection",
    task: "inpaint",
    icon: Eraser,
    labelKey: "aiTools.tools.eraseSelection.name" as ParseKeys,
    descriptionKey: "aiTools.tools.eraseSelection.description" as ParseKeys,
    param: "none",
    requiresSelection: true,
    requiresLayer: true,
  },
  {
    tool: "replace_selection",
    category: "localSelection",
    task: "inpaint",
    icon: Paintbrush,
    labelKey: "aiTools.tools.replaceSelection.name" as ParseKeys,
    descriptionKey: "aiTools.tools.replaceSelection.description" as ParseKeys,
    param: "prompt",
    requiresSelection: true,
    requiresLayer: true,
  },
  {
    tool: "replace_background",
    category: "sceneAndEnhancement",
    task: "generate",
    icon: ImagePlus,
    labelKey: "aiTools.tools.replaceBackground.name" as ParseKeys,
    descriptionKey: "aiTools.tools.replaceBackground.description" as ParseKeys,
    param: "prompt",
    requiresLayer: true,
  },
  {
    tool: "relight",
    category: "sceneAndEnhancement",
    task: "relight",
    icon: Sun,
    labelKey: "aiTools.tools.relight.name" as ParseKeys,
    descriptionKey: "aiTools.tools.relight.description" as ParseKeys,
    param: "prompt",
  },
  {
    tool: "upscale",
    category: "sceneAndEnhancement",
    task: "upscale",
    icon: Maximize2,
    labelKey: "aiTools.tools.upscale.name" as ParseKeys,
    descriptionKey: "aiTools.tools.upscale.description" as ParseKeys,
    param: "scale",
  },
  {
    tool: "outpaint_and_upscale",
    category: "sceneAndEnhancement",
    task: "inpaint",
    icon: Expand,
    labelKey: "aiTools.tools.outpaintUpscale.name" as ParseKeys,
    descriptionKey: "aiTools.tools.outpaintUpscale.description" as ParseKeys,
    param: "outpaint",
  },
];

const PROMPT_KINDS: ParamKind[] = ["prompt", "generate", "select", "extract", "outpaint"];
const REFERENCE_TOOLS = new Set<AiToolName>([
  "generate_image",
  "replace_selection",
  "replace_background",
]);
const MAX_REFERENCE_LAYERS = 4;

export interface AiLayerOption {
  id: string;
  name: string;
  visible?: boolean;
  role?: string;
}

export interface FocusedAiToolTarget {
  tool: AiToolName;
  seq: number;
}

export interface AiToolsPanelProps {
  sessionId: string;
  activeLayerId?: string | null;
  selectionMaskId?: string | null;
  activeTask?: ToolRunEvent | null;
  canvasWidth?: number;
  canvasHeight?: number;
  layers?: AiLayerOption[];
  focusedTool?: FocusedAiToolTarget | null;
  /** Surface an accepted 202 submission so the run shows as queued. */
  onTaskAccepted?: (task: { tool_run_id: string; tool_name: string }) => void;
}

/** Direct entries for the editor's asynchronous AI tools. */
export function AiToolsPanel({
  sessionId,
  activeLayerId = null,
  selectionMaskId = null,
  activeTask = null,
  canvasWidth = 1080,
  canvasHeight = 1080,
  layers = [],
  focusedTool = null,
  onTaskAccepted,
}: AiToolsPanelProps) {
  const { t } = useTranslation();
  const [includeText, setIncludeText] = useState(false);
  const [scale, setScale] = useState<2 | 4>(2);
  const [prompts, setPrompts] = useState<Record<string, string>>({});
  const [outpaintWidth, setOutpaintWidth] = useState(String(canvasWidth));
  const [outpaintHeight, setOutpaintHeight] = useState(String(canvasHeight));
  const [referenceLayerIds, setReferenceLayerIds] = useState<string[]>([]);
  const [openCategories, setOpenCategories] = useState<Record<AiCategoryId, boolean>>({
    mattingAndLayers: true,
    localSelection: true,
    sceneAndEnhancement: true,
  });
  const [error, setError] = useState<string | null>(null);
  const [blockedRunId, setBlockedRunId] = useState<string | null>(null);
  const seenActiveRunRef = useRef<string | null>(null);
  const promptInputRefs = useRef<Partial<Record<AiToolName, HTMLInputElement | null>>>({});
  const runButtonRefs = useRef<Partial<Record<AiToolName, HTMLButtonElement | null>>>({});

  useEffect(() => {
    setOutpaintWidth(String(canvasWidth));
    setOutpaintHeight(String(canvasHeight));
  }, [canvasWidth, canvasHeight]);

  useEffect(() => {
    if (selectionMaskId) {
      setOpenCategories((prev) => (prev.localSelection ? prev : { ...prev, localSelection: true }));
    }
  }, [selectionMaskId]);

  useEffect(() => {
    if (!focusedTool) return;
    const def = AI_TOOLS.find((item) => item.tool === focusedTool.tool);
    if (!def) return;
    setOpenCategories((prev) => ({ ...prev, [def.category]: true }));
    const timer = window.setTimeout(() => {
      const target = PROMPT_KINDS.includes(def.param)
        ? promptInputRefs.current[focusedTool.tool]
        : runButtonRefs.current[focusedTool.tool];
      target?.focus();
      target?.scrollIntoView?.({ block: "nearest" });
    }, 0);
    return () => window.clearTimeout(timer);
  }, [focusedTool]);

  const capabilityQuery = useQuery<ProviderCapabilitiesResponse | null>({
    queryKey: ["provider-capabilities"],
    queryFn: async () => {
      const res = await getProviderCapabilitiesApiProvidersCapabilitiesGet({
        throwOnError: true as const,
      });
      return (res.data as unknown as ProviderCapabilitiesResponse) ?? null;
    },
    retry: 1,
    staleTime: 60_000,
  });

  const capabilities = capabilityQuery.data;
  const capabilityFor = (task: VisionTask): ProviderTaskCapability | undefined =>
    capabilities?.tasks.find((row) => row.task === task);
  const ocrMock = capabilityFor("ocr")?.resolves_to_mock === true;
  const busy = activeTask?.status === "queued" || activeTask?.status === "running";
  const blocked = blockedRunId !== null;

  useEffect(() => {
    if (ocrMock) setIncludeText(false);
  }, [ocrMock]);

  const localizedToolName = (toolName: string): string => {
    const def = AI_TOOLS.find((item) => item.tool === toolName);
    return def ? t(def.labelKey) : toolName;
  };

  // Keep actions disabled after a busy rejection until the run holding the
  // session is observed settling on the event stream.
  useEffect(() => {
    if (activeTask) {
      seenActiveRunRef.current = activeTask.tool_run_id;
      return;
    }
    if (blockedRunId && seenActiveRunRef.current === blockedRunId) {
      seenActiveRunRef.current = null;
      setBlockedRunId(null);
      setError(null);
    }
  }, [activeTask, blockedRunId]);

  const mutation = useMutation({
    mutationFn: async (input: {
      tool: AiToolDef;
      params: Record<string, unknown>;
    }) => {
      if (input.tool.tool === "generate_image") {
        const refs = input.params.reference_layer_ids;
        const res = await generateCandidatesApiSessionsSessionIdGeneratePost({
          path: { session_id: sessionId },
          body: {
            prompt: String(input.params.prompt ?? ""),
            count: 4,
            reference_layer_ids: Array.isArray(refs) ? (refs as string[]) : [],
          },
          throwOnError: true as const,
        });
        return res.data as { tool_run_id?: string } | undefined;
      }
      const res = await executeToolApiSessionsSessionIdExecuteToolPost({
        path: { session_id: sessionId },
        body: {
          tool_name: input.tool.tool,
          input_params: input.params,
        },
        throwOnError: true as const,
      });
      return res.data as { tool_run_id?: string } | undefined;
    },
    onSuccess: (data, input) => {
      setError(null);
      const runId = data?.tool_run_id;
      if (typeof runId === "string") {
        onTaskAccepted?.({ tool_run_id: runId, tool_name: input.tool.tool });
      }
    },
    onError: (err: unknown) => {
      const body = err as {
        error_code?: unknown;
        params?: Record<string, unknown>;
      } | null;
      if (
        body?.error_code === "session.execution_in_progress" &&
        typeof body.params?.active_run_id === "string"
      ) {
        seenActiveRunRef.current = null;
        setBlockedRunId(body.params.active_run_id);
        const toolName = body.params.tool_name;
        setError(
          resolveErrorMessage(
            {
              error_code: body.error_code,
              params: {
                ...body.params,
                tool_name: typeof toolName === "string" ? localizedToolName(toolName) : toolName,
              },
            },
            "aiTools.runFailed",
          ),
        );
        return;
      }
      setError(resolveErrorMessage(err, "aiTools.runFailed"));
    },
  });

  const promptFor = (tool: AiToolName) => prompts[tool] ?? "";

  const targetWidth = Number.parseInt(outpaintWidth, 10);
  const targetHeight = Number.parseInt(outpaintHeight, 10);

  const blockingReason = (tool: AiToolDef): string | null => {
    if (tool.requiresSelection && !selectionMaskId) {
      return t("aiTools.hints.selectionRequired");
    }
    if (tool.requiresLayer && !activeLayerId) {
      return t("aiTools.hints.layerRequired");
    }
    if (
      (tool.param === "prompt" || tool.param === "generate" || tool.param === "select") &&
      !promptFor(tool.tool).trim()
    ) {
      return t("aiTools.hints.promptRequired");
    }
    if (tool.param === "outpaint" && (targetWidth <= 0 || targetHeight <= 0)) {
      return t("aiTools.hints.dimensionsRequired");
    }
    if (tool.tool === "decompose_layers" && includeText && ocrMock) {
      return t("aiTools.hints.ocrUnavailable");
    }
    return null;
  };

  const paramsFor = (tool: AiToolDef): Record<string, unknown> => {
    const params: Record<string, unknown> = {};
    if (tool.requiresLayer && activeLayerId) {
      params.layer_id = activeLayerId;
    }
    if (tool.requiresSelection && selectionMaskId) {
      params.mask_asset_id = selectionMaskId;
    }
    if (tool.param === "extract" && selectionMaskId) {
      params.mask_asset_id = selectionMaskId;
    }
    if (tool.param === "decompose") {
      params.include_text = includeText;
    }
    if (PROMPT_KINDS.includes(tool.param) && promptFor(tool.tool).trim()) {
      params.prompt = promptFor(tool.tool).trim();
    }
    if (REFERENCE_TOOLS.has(tool.tool) && referenceLayerIds.length > 0) {
      params.reference_layer_ids = referenceLayerIds;
    }
    if (tool.param === "scale" || tool.param === "outpaint") {
      params.scale = scale;
    }
    if (tool.param === "outpaint") {
      params.target_width = targetWidth;
      params.target_height = targetHeight;
    }
    return params;
  };

  const toggleReferenceLayer = (layerId: string) => {
    setReferenceLayerIds((current) => {
      if (current.includes(layerId)) {
        return current.filter((item) => item !== layerId);
      }
      return current.length >= MAX_REFERENCE_LAYERS ? current : [...current, layerId];
    });
  };

  const run = (tool: AiToolDef) => {
    if (busy || blocked || mutation.isPending || blockingReason(tool)) return;
    setError(null);
    mutation.mutate({ tool, params: paramsFor(tool) });
  };

  const orderedCategories = selectionMaskId
    ? [AI_CATEGORIES[1], AI_CATEGORIES[0], AI_CATEGORIES[2]]
    : AI_CATEGORIES;

  return (
    <div className="flex flex-col gap-3">
      <div className="flex items-start justify-between gap-2 pb-1">
        <div>
          <p className="font-semibold text-[var(--color-text-primary)]">{t("aiTools.title")}</p>
          <p className="text-[10px] leading-snug text-[var(--color-text-tertiary)]">
            {t("aiTools.subtitle")}
          </p>
        </div>
        <Sparkles className="mt-0.5 h-4 w-4 shrink-0 text-[var(--color-accent-blue)]" />
      </div>

      {capabilityQuery.isError && (
        <p className="rounded-[var(--radius-control)] bg-[var(--color-surface-muted)] px-2 py-1.5 text-[10px] text-[var(--color-text-tertiary)]">
          {t("aiTools.hints.capabilityUnknown")}
        </p>
      )}
      {busy && (
        <p className="rounded-[var(--radius-control)] bg-[var(--color-surface-muted)] px-2 py-1.5 text-[10px] text-[var(--color-accent-blue)]">
          {t("aiTools.hints.busy")}
        </p>
      )}
      {error && (
        <p
          role="alert"
          className="flex items-start gap-1.5 rounded-[var(--radius-control)] bg-[var(--color-surface-muted)] px-2 py-1.5 text-[10px] text-[var(--color-accent-amber)]"
        >
          <AlertCircle className="mt-0.5 h-3 w-3 shrink-0" />
          <span>{error}</span>
        </p>
      )}

      {layers.length > 0 && (
        <fieldset
          data-testid="ai-tools-shared-references"
          className="flex flex-col gap-1.5 rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-subtle)] p-2"
        >
          <legend className="px-1 text-[10px] font-medium text-[var(--color-text-tertiary)]">
            {t("aiTools.fields.referenceLayers")}
          </legend>
          <div className="flex flex-wrap gap-1">
            {layers.map((layer) => {
              const order = referenceLayerIds.indexOf(layer.id);
              const selected = order >= 0;
              const atLimit = !selected && referenceLayerIds.length >= MAX_REFERENCE_LAYERS;
              return (
                <button
                  key={layer.id}
                  type="button"
                  aria-pressed={selected}
                  aria-label={layer.name}
                  disabled={atLimit}
                  onClick={() => toggleReferenceLayer(layer.id)}
                  className={`flex items-center gap-1 rounded-[var(--radius-pill)] border px-2 py-0.5 text-[10px] transition-colors disabled:opacity-40 ${
                    selected
                      ? "border-[var(--color-accent-blue)] bg-[var(--color-accent-blue)]/15 text-[var(--color-accent-blue)]"
                      : "border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)]"
                  }`}
                >
                  {selected && <span className="font-mono text-[9px] opacity-80">{order + 1}</span>}
                  <span className="max-w-28 truncate">{layer.name}</span>
                  {layer.visible === false && (
                    <span className="text-[9px] opacity-60">{t("aiTools.status.hidden")}</span>
                  )}
                </button>
              );
            })}
          </div>
        </fieldset>
      )}

      {orderedCategories.map((category) => {
        const categoryTools = AI_TOOLS.filter((tool) => tool.category === category.id);
        const isOpen = openCategories[category.id];
        return (
          <details
            key={category.id}
            data-testid={`ai-category-${category.id}`}
            open={isOpen}
            onToggle={(event) => {
              const nextOpen = (event.currentTarget as HTMLDetailsElement).open;
              setOpenCategories((prev) => ({ ...prev, [category.id]: nextOpen }));
            }}
            className="group flex flex-col gap-2"
          >
            <summary className="flex cursor-pointer list-none items-center justify-between py-1 text-[11px] font-semibold uppercase tracking-wider text-[var(--color-text-tertiary)] transition-colors select-none hover:text-[var(--color-text-primary)] [&::-webkit-details-marker]:hidden">
              <span>{t(category.labelKey)}</span>
              <ChevronDown className="h-3.5 w-3.5 transition-transform group-open:rotate-180" />
            </summary>

            <div className="mt-1 flex flex-col gap-2">
              {categoryTools.map((tool) => {
                const Icon = tool.icon;
                const label = t(tool.labelKey);
                const capability = capabilityFor(tool.task);
                const mock = capability?.resolves_to_mock === true;
                const unknown = capability === undefined;
                const reason = blockingReason(tool);
                const pending = mutation.isPending && mutation.variables?.tool.tool === tool.tool;
                const disabled = busy || blocked || mutation.isPending || reason !== null;

                return (
                  <div
                    key={tool.tool}
                    data-testid={`ai-tool-card-${tool.tool}`}
                    className="flex flex-col gap-2 rounded-[var(--radius-control)] border border-[var(--color-border-subtle)] bg-[var(--color-surface-subtle)] p-2.5"
                  >
                    <div className="flex items-start justify-between gap-2">
                      <div className="flex min-w-0 items-start gap-2">
                        <Icon className="mt-0.5 h-3.5 w-3.5 shrink-0 text-[var(--color-accent-blue)]" />
                        <div className="min-w-0">
                          <p className="truncate text-[11px] font-medium text-[var(--color-text-primary)]">
                            {label}
                          </p>
                          <p className="text-[10px] leading-snug text-[var(--color-text-tertiary)]">
                            {t(tool.descriptionKey)}
                          </p>
                        </div>
                      </div>
                      {mock && (
                        <span className="shrink-0 rounded-full bg-[var(--color-surface-hover)] px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-[var(--color-accent-amber)]">
                          {t("aiTools.status.mock")}
                        </span>
                      )}
                      {unknown && (
                        <span className="shrink-0 rounded-full bg-[var(--color-surface-hover)] px-1.5 py-0.5 text-[9px] uppercase tracking-wide text-[var(--color-text-tertiary)]">
                          {t("aiTools.status.unknown")}
                        </span>
                      )}
                    </div>

                    {tool.param === "decompose" && (
                      <div className="flex flex-col gap-1">
                        <label className="flex items-center gap-2 text-[10px] text-[var(--color-text-secondary)]">
                          <input
                            type="checkbox"
                            aria-label={t("aiTools.fields.includeText")}
                            checked={includeText}
                            disabled={ocrMock}
                            onChange={(event) => setIncludeText(event.target.checked)}
                            className="h-3 w-3 accent-[var(--color-accent-blue)]"
                          />
                          <span>{t("aiTools.fields.includeText")}</span>
                        </label>
                        {ocrMock && (
                          <p className="text-[10px] text-[var(--color-accent-amber)]">
                            {t("aiTools.hints.ocrUnavailable")}
                          </p>
                        )}
                      </div>
                    )}

                    {PROMPT_KINDS.includes(tool.param) && (
                      <input
                        ref={(node) => {
                          promptInputRefs.current[tool.tool] = node;
                        }}
                        type="text"
                        aria-label={t("aiTools.fields.promptFor", { tool: label })}
                        placeholder={t("aiTools.fields.promptPlaceholder")}
                        value={promptFor(tool.tool)}
                        onChange={(event) =>
                          setPrompts((current) => ({
                            ...current,
                            [tool.tool]: event.target.value,
                          }))
                        }
                        className="w-full rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2 py-1.5 text-[11px] text-[var(--color-text-primary)] outline-none focus:border-[var(--color-accent-blue)]"
                      />
                    )}

                    {tool.param === "outpaint" && (
                      <div className="flex items-center gap-1.5">
                        <input
                          type="number"
                          min={1}
                          max={8192}
                          aria-label={t("aiTools.fields.targetWidth")}
                          value={outpaintWidth}
                          onChange={(event) => setOutpaintWidth(event.target.value)}
                          className="w-full rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2 py-1.5 text-[11px] text-[var(--color-text-primary)] outline-none focus:border-[var(--color-accent-blue)]"
                        />
                        <span className="text-[10px] text-[var(--color-text-tertiary)]">×</span>
                        <input
                          type="number"
                          min={1}
                          max={8192}
                          aria-label={t("aiTools.fields.targetHeight")}
                          value={outpaintHeight}
                          onChange={(event) => setOutpaintHeight(event.target.value)}
                          className="w-full rounded-[var(--radius-control)] border border-[var(--color-border)] bg-[var(--color-surface-muted)] px-2 py-1.5 text-[11px] text-[var(--color-text-primary)] outline-none focus:border-[var(--color-accent-blue)]"
                        />
                      </div>
                    )}

                    {(tool.param === "scale" || tool.param === "outpaint") && (
                      <div className="flex items-center gap-1.5">
                        {[2, 4].map((factor) => (
                          <button
                            key={factor}
                            type="button"
                            aria-pressed={scale === factor}
                            onClick={() => setScale(factor as 2 | 4)}
                            className={`flex-1 rounded-[var(--radius-control)] border px-2 py-1 text-[10px] font-medium transition-colors ${
                              scale === factor
                                ? "border-[var(--color-accent-blue)] bg-[var(--color-accent-blue)]/15 text-[var(--color-accent-blue)]"
                                : "border-[var(--color-border)] text-[var(--color-text-secondary)] hover:bg-[var(--color-surface-hover)]"
                            }`}
                          >
                            {factor}x
                          </button>
                        ))}
                      </div>
                    )}

                    {reason && (
                      <p className="text-[10px] leading-snug text-[var(--color-accent-amber)]">
                        {reason}
                      </p>
                    )}

                    <button
                      ref={(node) => {
                        runButtonRefs.current[tool.tool] = node;
                      }}
                      type="button"
                      disabled={disabled}
                      title={busy ? t("aiTools.hints.busy") : (reason ?? undefined)}
                      aria-label={t("aiTools.runTool", { tool: label })}
                      onClick={() => run(tool)}
                      className="flex items-center justify-center gap-1.5 rounded-[var(--radius-control)] bg-[var(--color-accent-blue)] px-2.5 py-1.5 text-[10px] font-medium text-[var(--color-text-on-accent)] transition-all hover:brightness-110 disabled:pointer-events-none disabled:opacity-30"
                    >
                      {pending ? (
                        <Loader2 className="h-3 w-3 animate-spin" />
                      ) : (
                        <Play className="h-3 w-3" />
                      )}
                      <span>{pending ? t("aiTools.running") : t("aiTools.run")}</span>
                    </button>
                  </div>
                );
              })}
            </div>
          </details>
        );
      })}
    </div>
  );
}

export default AiToolsPanel;
