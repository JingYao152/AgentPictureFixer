import type { ParseKeys, TFunction } from "i18next";
import type { DagStep } from "../../api/generated/types.gen";

const KNOWN_TOOL_TITLES = new Set([
  "crop_canvas",
  "flip_horizontal",
  "flip_vertical",
  "rotate_layer",
  "scale_layer",
  "move_layer",
  "adjust_color",
  "reset_color",
  "set_layer_opacity",
  "toggle_layer_visibility",
  "reorder_layer",
  "delete_layer",
  "add_text_layer",
  "update_text_layer",
  "set_blend_mode",
  "apply_layer_mask",
  "revert_revision",
  "remove_background",
  "decompose_layers",
  "extract_object_to_layer",
  "select_region_by_prompt",
  "erase_selection",
  "replace_selection",
  "generate_image",
  "replace_background",
  "outpaint_and_upscale",
  "relight",
  "upscale",
]);

const COLOR_PARAM_KEYS: ReadonlyArray<readonly [string, ParseKeys]> = [
  ["exposure", "inspector.exposure"],
  ["contrast", "inspector.contrast"],
  ["highlights", "inspector.highlights"],
  ["shadows", "inspector.shadows"],
  ["temperature", "inspector.temperature"],
  ["tint", "inspector.tint"],
  ["saturation", "inspector.saturation"],
  ["vibrance", "inspector.vibrance"],
  ["sharpen", "inspector.sharpen"],
  ["clarity", "inspector.clarity"],
  ["vignette", "inspector.vignette"],
];

const BLEND_MODE_KEYS: Record<string, ParseKeys> = {
  normal: "inspector.blendNormal",
  multiply: "inspector.blendMultiply",
  screen: "inspector.blendScreen",
  overlay: "inspector.blendOverlay",
  soft_light: "inspector.blendSoftLight",
};

function formatSignedNumber(value: number): string {
  const rounded = Number(value.toFixed(2));
  return rounded > 0 ? `+${rounded}` : `${rounded}`;
}

function truncateText(value: string, maxLen = 28): string {
  const trimmed = value.trim();
  if (trimmed.length <= maxLen) return trimmed;
  return `${trimmed.slice(0, maxLen - 1)}…`;
}

/** Return a localized, human-readable action title for a tool identifier. */
export function formatToolTitle(
  toolName: string | undefined,
  fallbackDescription: string | undefined,
  t: TFunction,
): string {
  if (toolName && KNOWN_TOOL_TITLES.has(toolName)) {
    return t(`planReview.toolTitles.${toolName}` as ParseKeys);
  }
  return fallbackDescription?.trim() || t("planReview.stepFallback");
}

/** Return a concise localized summary of high-signal parameters for a tool invocation. */
export function formatToolParams(
  toolName: string | undefined,
  params: Record<string, unknown> | undefined,
  t: TFunction,
): string | null {
  if (!toolName || !params || typeof params !== "object") return null;

  switch (toolName) {
    case "adjust_color": {
      const parts: string[] = [];
      for (const [key, labelKey] of COLOR_PARAM_KEYS) {
        const val = params[key];
        if (typeof val === "number" && Math.abs(val) > 0.001) {
          parts.push(`${t(labelKey)} ${formatSignedNumber(val)}`);
        }
        if (parts.length >= 3) break;
      }
      return parts.length > 0 ? parts.join(" · ") : null;
    }
    case "rotate_layer":
      return typeof params.angle === "number" ? `${params.angle}°` : null;
    case "scale_layer":
      return typeof params.scale_x === "number" && typeof params.scale_y === "number"
        ? `${Number(params.scale_x.toFixed(2))}×, ${Number(params.scale_y.toFixed(2))}×`
        : typeof params.scale === "number"
          ? `${Number(params.scale.toFixed(2))}×`
          : null;
    case "move_layer":
      return typeof params.x === "number" && typeof params.y === "number"
        ? `${Math.round(params.x)}, ${Math.round(params.y)}`
        : null;
    case "set_layer_opacity":
      return typeof params.opacity === "number" ? `${Math.round(params.opacity * 100)}%` : null;
    case "set_blend_mode": {
      const mode =
        typeof params.blend_mode === "string" ? BLEND_MODE_KEYS[params.blend_mode] : null;
      return mode ? t(mode) : null;
    }
    case "upscale":
    case "outpaint_and_upscale":
      return typeof params.scale === "number" ? `${params.scale}×` : null;
    case "crop_canvas":
      return typeof params.width === "number" && typeof params.height === "number"
        ? `${params.width} × ${params.height}`
        : null;
    case "add_text_layer":
    case "update_text_layer":
      return typeof params.text === "string" && params.text.trim()
        ? `“${truncateText(params.text)}”`
        : null;
    case "generate_image":
    case "replace_background":
    case "replace_selection":
    case "select_region_by_prompt":
    case "relight":
      return typeof params.prompt === "string" && params.prompt.trim()
        ? truncateText(params.prompt)
        : null;
    default:
      return null;
  }
}

/** Return the localized, human-readable title for a DAG step without exposing raw tool ids. */
export function formatPlanStepTitle(step: DagStep, t: TFunction): string {
  return formatToolTitle(step.tool_name, step.description ?? undefined, t);
}

/** Return a concise localized summary of high-signal parameters for a DAG step, if any. */
export function formatPlanStepParams(step: DagStep, t: TFunction): string | null {
  return formatToolParams(
    step.tool_name,
    step.input_params as Record<string, unknown> | undefined,
    t,
  );
}
