import type { BatchExportRequest, SingleExportRequest } from "../../../api/generated/types.gen";
import type { ExportSingleOptions } from "../../../features/export/ExportModal";

export function isInputFocused(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (
    target instanceof HTMLInputElement ||
    target instanceof HTMLTextAreaElement ||
    target instanceof HTMLSelectElement
  ) {
    return true;
  }
  return target.isContentEditable || Boolean(target.closest('[contenteditable="true"]'));
}

export function extractClipboardImageFile(event: ClipboardEvent): File | null {
  const items = event.clipboardData?.items;
  if (items) {
    for (const item of Array.from(items)) {
      if (item.kind === "file" && item.type.startsWith("image/")) {
        return item.getAsFile();
      }
    }
  }
  if (event.clipboardData?.files?.length) {
    const candidate = event.clipboardData.files[0];
    if (candidate?.type.startsWith("image/")) {
      return candidate;
    }
  }
  return null;
}

export function buildSingleExportRequest(options: ExportSingleOptions): SingleExportRequest {
  const {
    format,
    scale,
    quality,
    presetId,
    targetWidth,
    targetHeight,
    fitMode,
    backgroundColor,
    aiUpscale = "none",
  } = options;
  const body: SingleExportRequest = {
    format,
    scale,
    quality,
    ai_upscale: aiUpscale,
  };
  if (presetId) body.preset_id = presetId;
  if (targetWidth !== undefined) body.target_width = targetWidth;
  if (targetHeight !== undefined) body.target_height = targetHeight;
  if (fitMode !== undefined) body.fit_mode = fitMode;
  if (backgroundColor !== undefined) body.background_color = backgroundColor;
  return body;
}

export function buildBatchExportRequest(assetIds: string[]): BatchExportRequest {
  return { asset_ids: assetIds };
}

export function triggerBlobDownload(blob: Blob, filename: string): void {
  const url = window.URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  window.URL.revokeObjectURL(url);
}

export async function executeSingleExport(
  sessionId: string,
  options: ExportSingleOptions,
  fallbackError: string,
): Promise<void> {
  const body = buildSingleExportRequest(options);
  const response = await fetch(`/api/sessions/${sessionId}/export`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw await response.json().catch(() => new Error(fallbackError));
  }
  const blob = await response.blob();
  const suffix = options.presetId ? `-${options.presetId}` : `@${options.scale}x`;
  const ext = options.format === "jpeg" ? "jpg" : options.format;
  triggerBlobDownload(blob, `studio-master-${Date.now()}${suffix}.${ext}`);
}

export async function executeBatchExportZip(
  sessionId: string,
  candidateAssetIds: string[],
  fallbackError: string,
): Promise<number> {
  const body = buildBatchExportRequest(candidateAssetIds);
  const response = await fetch(`/api/sessions/${sessionId}/export-batch`, {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify(body),
  });
  if (!response.ok) {
    throw await response.json().catch(() => new Error(fallbackError));
  }
  const failedRaw = response.headers.get("X-Batch-Failed-Count");
  const failedCount = failedRaw ? Number.parseInt(failedRaw, 10) : 0;
  const blob = await response.blob();
  triggerBlobDownload(blob, `studio-candidates-${Date.now()}.zip`);
  return Number.isFinite(failedCount) ? failedCount : 0;
}
