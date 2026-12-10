import { uploadAssetApiAssetsUploadPost } from "../../api/generated/sdk.gen";
import type {
  AssetResponse,
  BatchJobDetailResponse,
  BatchJobItemResponse,
} from "../../api/generated/types.gen";

export const MAX_UPLOAD_CONCURRENCY = 3;
export const MAX_UPLOAD_FILE_BYTES = 20 * 1024 * 1024;
export const ALLOWED_UPLOAD_MIME_TYPES = new Set(["image/png", "image/jpeg", "image/webp"]);
export const BATCH_FALLBACK_THROTTLE_MS = 500;
export const EXPORT_ZIP_REVOKE_DELAY_MS = 60_000;

export const BATCH_TERMINAL_STATUSES = new Set([
  "completed",
  "partial_failed",
  "failed",
  "cancelled",
]);

export interface AssetUploadStrategy {
  upload(file: File, options: { signal?: AbortSignal }): Promise<AssetResponse>;
}

export interface PresignedUploadTarget {
  assetId: string;
  uploadUrl: string;
  headers?: Record<string, string>;
}

export const directMultipartUploadStrategy: AssetUploadStrategy = {
  async upload(file, { signal }) {
    const res = await uploadAssetApiAssetsUploadPost({
      body: { file: file as unknown as string },
      signal,
    });
    const asset = res.data as AssetResponse | undefined;
    if (res.error || !asset?.id) {
      throw res.error ?? new Error("Upload failed");
    }
    return asset;
  },
};

/**
 * Two-phase Presigned URL upload strategy skeleton for future object-storage direct uploads.
 * Phase 1 requests a presigned PUT URL; Phase 2 uploads the binary directly and confirms completion.
 */
export function createPresignedUploadStrategy(
  requestPresign: (file: File, options: { signal?: AbortSignal }) => Promise<PresignedUploadTarget>,
  completeUpload: (assetId: string, options: { signal?: AbortSignal }) => Promise<AssetResponse>,
): AssetUploadStrategy {
  return {
    async upload(file, { signal }) {
      const target = await requestPresign(file, { signal });
      const putRes = await fetch(target.uploadUrl, {
        method: "PUT",
        headers: {
          "Content-Type": file.type || "application/octet-stream",
          ...target.headers,
        },
        body: file,
        signal,
      });
      if (!putRes.ok) {
        throw new Error(`Presigned upload failed with status ${putRes.status}`);
      }
      return completeUpload(target.assetId, { signal });
    },
  };
}

export interface BatchFileValidationResult {
  valid: File[];
  oversized: File[];
  unsupported: File[];
}

export function validateBatchUploadFiles(files: File[]): BatchFileValidationResult {
  const valid: File[] = [];
  const oversized: File[] = [];
  const unsupported: File[] = [];

  for (const file of files) {
    if (!ALLOWED_UPLOAD_MIME_TYPES.has(file.type)) {
      unsupported.push(file);
      continue;
    }
    if (file.size > MAX_UPLOAD_FILE_BYTES) {
      oversized.push(file);
      continue;
    }
    valid.push(file);
  }

  return { valid, oversized, unsupported };
}

export async function runWithConcurrency<T, R>(
  items: readonly T[],
  concurrency: number,
  worker: (item: T, index: number) => Promise<R>,
): Promise<R[]> {
  if (items.length === 0) return [];
  const limit = Math.max(1, Math.min(concurrency, items.length));
  const results = new Array<R>(items.length);
  let nextIndex = 0;

  const runWorker = async () => {
    while (nextIndex < items.length) {
      const currentIndex = nextIndex;
      nextIndex += 1;
      const item = items[currentIndex];
      if (item === undefined) break;
      results[currentIndex] = await worker(item, currentIndex);
    }
  };

  await Promise.all(Array.from({ length: limit }, () => runWorker()));
  return results;
}

export interface BatchSseApplyResult {
  next: BatchJobDetailResponse | null;
  needsFallbackRefresh: boolean;
  isTerminal: boolean;
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value);
}

function recomputeCounters(
  items: BatchJobItemResponse[],
  payload: Record<string, unknown>,
): { completed_items: number; failed_items: number } {
  const completedFromPayload =
    typeof payload.completed_items === "number" ? payload.completed_items : null;
  const failedFromPayload = typeof payload.failed_items === "number" ? payload.failed_items : null;

  const completed_items =
    completedFromPayload ?? items.filter((item) => item.status === "succeeded").length;
  const failed_items = failedFromPayload ?? items.filter((item) => item.status === "failed").length;

  return { completed_items, failed_items };
}

/**
 * Pure reducer applying a single Batch Studio SSE event payload onto the active batch detail.
 * Falls back to throttled HTTP refresh only when the payload is malformed or missing required keys.
 */
export function applyBatchSseEvent(
  prev: BatchJobDetailResponse | null,
  eventName: string,
  rawData: string,
): BatchSseApplyResult {
  let parsed: unknown;
  try {
    parsed = JSON.parse(rawData);
  } catch {
    return { next: prev, needsFallbackRefresh: true, isTerminal: false };
  }

  if (!isRecord(parsed)) {
    return { next: prev, needsFallbackRefresh: true, isTerminal: false };
  }

  if (eventName === "snapshot") {
    if (
      typeof parsed.id === "string" &&
      typeof parsed.status === "string" &&
      Array.isArray(parsed.items)
    ) {
      const next = {
        ...(prev ?? {}),
        ...(parsed as unknown as BatchJobDetailResponse),
      };
      return {
        next,
        needsFallbackRefresh: false,
        isTerminal: BATCH_TERMINAL_STATUSES.has(next.status),
      };
    }
    return { next: prev, needsFallbackRefresh: true, isTerminal: false };
  }

  if (eventName === "batch_completed" || eventName === "batch_cancelled") {
    const status =
      typeof parsed.status === "string"
        ? parsed.status
        : eventName === "batch_cancelled"
          ? "cancelled"
          : "completed";
    if (!prev) {
      return { next: null, needsFallbackRefresh: false, isTerminal: true };
    }
    const { completed_items, failed_items } = recomputeCounters(prev.items ?? [], parsed);
    return {
      next: {
        ...prev,
        status: status as BatchJobDetailResponse["status"],
        completed_items,
        failed_items,
      },
      needsFallbackRefresh: false,
      isTerminal: true,
    };
  }

  if (!prev) {
    return { next: null, needsFallbackRefresh: true, isTerminal: false };
  }

  if (eventName === "batch_started") {
    return {
      next: {
        ...prev,
        status:
          typeof parsed.status === "string"
            ? (parsed.status as BatchJobDetailResponse["status"])
            : "running",
      },
      needsFallbackRefresh: false,
      isTerminal: false,
    };
  }

  if (
    eventName === "item_progress" ||
    eventName === "item_completed" ||
    eventName === "item_failed"
  ) {
    const itemId =
      typeof parsed.item_id === "string"
        ? parsed.item_id
        : typeof parsed.id === "string"
          ? parsed.id
          : null;
    if (!itemId) {
      return { next: prev, needsFallbackRefresh: true, isTerminal: false };
    }

    const prevItems = prev.items ?? [];
    const idx = prevItems.findIndex((item) => item.id === itemId);
    if (idx === -1) {
      return { next: prev, needsFallbackRefresh: true, isTerminal: false };
    }

    const existing = prevItems[idx];
    if (!existing) {
      return { next: prev, needsFallbackRefresh: true, isTerminal: false };
    }

    const defaultStatus =
      eventName === "item_completed"
        ? "succeeded"
        : eventName === "item_failed"
          ? "failed"
          : existing.status;

    const updatedItem: BatchJobItemResponse = {
      ...existing,
      status:
        typeof parsed.status === "string"
          ? (parsed.status as BatchJobItemResponse["status"])
          : defaultStatus,
      progress:
        typeof parsed.progress === "number"
          ? parsed.progress
          : eventName === "item_completed"
            ? 100
            : existing.progress,
      output_asset_id:
        typeof parsed.output_asset_id === "string" || parsed.output_asset_id === null
          ? (parsed.output_asset_id as string | null)
          : existing.output_asset_id,
      error_message:
        typeof parsed.error_message === "string" || parsed.error_message === null
          ? (parsed.error_message as string | null)
          : existing.error_message,
    };

    const nextItems = prevItems.slice();
    nextItems[idx] = updatedItem;

    const { completed_items, failed_items } = recomputeCounters(nextItems, parsed);
    const nextStatus =
      typeof parsed.batch_status === "string"
        ? (parsed.batch_status as BatchJobDetailResponse["status"])
        : prev.status === "queued"
          ? "running"
          : prev.status;

    return {
      next: {
        ...prev,
        status: nextStatus,
        completed_items,
        failed_items,
        items: nextItems,
      },
      needsFallbackRefresh: false,
      isTerminal: BATCH_TERMINAL_STATUSES.has(nextStatus),
    };
  }

  return { next: prev, needsFallbackRefresh: true, isTerminal: false };
}
