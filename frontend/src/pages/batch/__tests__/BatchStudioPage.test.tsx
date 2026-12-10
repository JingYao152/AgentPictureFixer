import { QueryClient, QueryClientProvider } from "@tanstack/react-query";
import { act, cleanup, fireEvent, render, screen, waitFor } from "@testing-library/react";
import { MemoryRouter } from "react-router";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { BatchStudioPage } from "../BatchStudioPage";
import {
  BATCH_FALLBACK_THROTTLE_MS,
  EXPORT_ZIP_REVOKE_DELAY_MS,
  MAX_UPLOAD_CONCURRENCY,
  MAX_UPLOAD_FILE_BYTES,
  createPresignedUploadStrategy,
  validateBatchUploadFiles,
} from "../batchResilienceHelpers";

class MockEventSource {
  static instances: MockEventSource[] = [];
  readonly url: string;
  closed = false;
  private listeners = new Map<string, Set<EventListener>>();

  constructor(url: string) {
    this.url = url;
    MockEventSource.instances.push(this);
  }

  addEventListener(type: string, listener: EventListener) {
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set();
      this.listeners.set(type, set);
    }
    set.add(listener);
  }

  removeEventListener(type: string, listener: EventListener) {
    this.listeners.get(type)?.delete(listener);
  }

  emit(type: string, data: string) {
    const event = new MessageEvent(type, { data });
    for (const listener of this.listeners.get(type) ?? []) {
      listener(event);
    }
  }

  close() {
    this.closed = true;
  }
}

const mocks = vi.hoisted(() => ({
  listBatches: vi.fn(),
  listTemplates: vi.fn(),
  createBatch: vi.fn(),
  getBatch: vi.fn(),
  cancelBatch: vi.fn(),
  uploadAsset: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  listBatchJobsApiBatchJobsGet: mocks.listBatches,
  listMarketingTemplatesApiMarketingTemplatesGet: mocks.listTemplates,
  createBatchJobApiBatchJobsPost: mocks.createBatch,
  getBatchJobApiBatchJobsBatchIdGet: mocks.getBatch,
  cancelBatchJobApiBatchJobsBatchIdCancelPost: mocks.cancelBatch,
  uploadAssetApiAssetsUploadPost: mocks.uploadAsset,
}));

function renderBatchStudio() {
  const client = new QueryClient({
    defaultOptions: { queries: { retry: false } },
  });
  return render(
    <QueryClientProvider client={client}>
      <MemoryRouter>
        <BatchStudioPage />
      </MemoryRouter>
    </QueryClientProvider>,
  );
}

describe("BatchStudioPage", () => {
  beforeEach(async () => {
    await i18n.changeLanguage("en");
    mocks.listBatches.mockReset();
    mocks.listTemplates.mockReset();
    mocks.createBatch.mockReset();
    mocks.getBatch.mockReset();
    mocks.cancelBatch.mockReset();
    mocks.uploadAsset.mockReset();

    mocks.listBatches.mockResolvedValue({ data: [] });
    mocks.listTemplates.mockResolvedValue({
      data: {
        templates: [
          {
            id: "ecommerce-hero-square",
            category: "ecommerce_hero",
            name_en: "Studio Hero Packshot",
            name_zh: "纯净棚拍主图",
            aspect_ratio: "1:1",
            batch_steps: [
              { step_type: "remove_background" },
              { step_type: "resize_aspect", aspect_ratio: "1:1" },
            ],
          },
        ],
      },
    });
    mocks.uploadAsset.mockResolvedValue({
      data: { id: "asset-1", width: 800, height: 800, mime_type: "image/png" },
    });
    const completedBatch = {
      id: "batch-1",
      title: "Spring Catalog",
      status: "completed",
      pipeline_steps: [{ step_type: "remove_background" }],
      total_items: 1,
      completed_items: 1,
      failed_items: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      items: [
        {
          id: "item-1",
          item_index: 0,
          source_asset_id: "asset-1",
          output_asset_id: "out-1",
          source_filename: "shoe.png",
          status: "succeeded",
          progress: 100,
        },
      ],
    };
    mocks.createBatch.mockResolvedValue({ data: completedBatch });
    mocks.getBatch.mockResolvedValue({ data: completedBatch });

    vi.spyOn(URL, "createObjectURL").mockReturnValue("blob:preview");
    vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    MockEventSource.instances = [];
    vi.stubGlobal("EventSource", MockEventSource);
  });

  afterEach(() => {
    cleanup();
    vi.useRealTimers();
    vi.unstubAllGlobals();
    vi.restoreAllMocks();
  });

  it("uploads an image, configures a pipeline step, and submits a batch job", async () => {
    const { container } = renderBatchStudio();

    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const sampleFile = new File(["img"], "shoe.png", { type: "image/png" });
    fireEvent.change(fileInput, { target: { files: [sampleFile] } });

    await screen.findByText("shoe.png");

    const titleInput = screen.getByPlaceholderText("Batch job title (e.g. Spring Catalog)");
    fireEvent.change(titleInput, { target: { value: "Spring Catalog" } });

    const startBtn = screen.getByRole("button", { name: "Start Batch Processing" });
    fireEvent.click(startBtn);

    await waitFor(() => {
      expect(mocks.createBatch).toHaveBeenCalledWith(
        expect.objectContaining({
          body: expect.objectContaining({
            title: "Spring Catalog",
            asset_ids: ["asset-1"],
            steps: [{ step_type: "remove_background" }],
          }),
        }),
      );
    });

    await screen.findByText("Download ZIP");
  });

  it("applies a marketing template preset to prefill title and pipeline steps", async () => {
    renderBatchStudio();

    const select = (await screen.findByTestId("batch-template-select")) as HTMLSelectElement;
    fireEvent.change(select, { target: { value: "ecommerce-hero-square" } });

    const titleInput = screen.getByPlaceholderText(
      "Batch job title (e.g. Spring Catalog)",
    ) as HTMLInputElement;
    expect(titleInput.value).toBe("Studio Hero Packshot");
    expect(screen.getByText(/2\. Crop to Aspect Ratio/)).toBeTruthy();
  });

  it("merges 100 SSE item_progress events in place without intermediate GET requests and fetches once on completion", async () => {
    const runningBatch = {
      id: "batch-run-1",
      title: "Running Batch",
      status: "running",
      pipeline_steps: [{ step_type: "remove_background" }],
      total_items: 1,
      completed_items: 0,
      failed_items: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      items: [
        {
          id: "item-1",
          item_index: 0,
          source_asset_id: "asset-1",
          output_asset_id: null,
          source_filename: "shoe.png",
          status: "running",
          progress: 0,
        },
      ],
    };
    const finalBatch = {
      ...runningBatch,
      status: "completed",
      completed_items: 1,
      items: [
        { ...runningBatch.items[0], status: "succeeded", progress: 100, output_asset_id: "out-1" },
      ],
    };

    mocks.createBatch.mockResolvedValue({ data: runningBatch });
    mocks.getBatch
      .mockResolvedValueOnce({ data: runningBatch })
      .mockResolvedValueOnce({ data: finalBatch });

    const { container } = renderBatchStudio();
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(fileInput, {
      target: { files: [new File(["img"], "shoe.png", { type: "image/png" })] },
    });
    await screen.findByText("shoe.png");

    fireEvent.click(screen.getByRole("button", { name: "Start Batch Processing" }));

    await waitFor(() => {
      expect(MockEventSource.instances.length).toBe(1);
    });
    expect(mocks.getBatch).toHaveBeenCalledTimes(1);

    const es = MockEventSource.instances[0];
    act(() => {
      for (let i = 1; i <= 100; i += 1) {
        es?.emit(
          "item_progress",
          JSON.stringify({ item_id: "item-1", progress: i, status: "running" }),
        );
      }
    });

    // Zero intermediate GET requests during 100 progress events
    expect(mocks.getBatch).toHaveBeenCalledTimes(1);

    act(() => {
      es?.emit(
        "batch_completed",
        JSON.stringify({ status: "completed", completed_items: 1, failed_items: 0 }),
      );
    });

    expect(es?.closed).toBe(true);
    await waitFor(() => {
      expect(mocks.getBatch).toHaveBeenCalledTimes(2);
    });
  });

  it("throttles fallback HTTP refresh to at most once per 500ms on malformed SSE payloads", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const runningBatch = {
      id: "batch-malformed",
      title: "Malformed SSE Batch",
      status: "running",
      pipeline_steps: [{ step_type: "remove_background" }],
      total_items: 1,
      completed_items: 0,
      failed_items: 0,
      created_at: new Date().toISOString(),
      updated_at: new Date().toISOString(),
      items: [
        {
          id: "item-1",
          item_index: 0,
          source_asset_id: "asset-1",
          output_asset_id: null,
          source_filename: "shoe.png",
          status: "running",
          progress: 0,
        },
      ],
    };

    mocks.createBatch.mockResolvedValue({ data: runningBatch });
    mocks.getBatch.mockResolvedValue({ data: runningBatch });

    const { container } = renderBatchStudio();
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(fileInput, {
      target: { files: [new File(["img"], "shoe.png", { type: "image/png" })] },
    });
    await screen.findByText("shoe.png");

    fireEvent.click(screen.getByRole("button", { name: "Start Batch Processing" }));
    await waitFor(() => {
      expect(MockEventSource.instances.length).toBe(1);
    });
    expect(mocks.getBatch).toHaveBeenCalledTimes(1);

    const es = MockEventSource.instances[0];
    act(() => {
      es?.emit("item_progress", "{broken-json");
      es?.emit("item_progress", "{broken-json-2");
      es?.emit("item_progress", "{broken-json-3");
    });

    // Leading call triggers once immediately, subsequent bursts within 500ms are coalesced
    expect(mocks.getBatch).toHaveBeenCalledTimes(2);

    await act(async () => {
      vi.advanceTimersByTime(BATCH_FALLBACK_THROTTLE_MS);
    });
    expect(mocks.getBatch).toHaveBeenCalledTimes(3);
  });

  it("rejects oversized (>20MB) and unsupported MIME files before calling upload API", async () => {
    const oversized = new File([new Uint8Array(1)], "huge.png", { type: "image/png" });
    Object.defineProperty(oversized, "size", { value: MAX_UPLOAD_FILE_BYTES + 1 });
    const unsupported = new File(["%PDF"], "doc.pdf", { type: "application/pdf" });
    const valid = new File(["ok"], "ok.webp", { type: "image/webp" });

    const validation = validateBatchUploadFiles([oversized, unsupported, valid]);
    expect(validation.valid).toEqual([valid]);
    expect(validation.oversized).toEqual([oversized]);
    expect(validation.unsupported).toEqual([unsupported]);

    const { container } = renderBatchStudio();
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(fileInput, { target: { files: [oversized, unsupported] } });

    await screen.findByText(/20MB/i);
    expect(mocks.uploadAsset).not.toHaveBeenCalled();
  });

  it("limits concurrent uploads to MAX_UPLOAD_CONCURRENCY (3) and aborts + revokes ObjectURLs on unmount", async () => {
    let inFlight = 0;
    let peakInFlight = 0;
    const signals: AbortSignal[] = [];
    const resolvers: Array<() => void> = [];

    mocks.uploadAsset.mockImplementation((opts?: { signal?: AbortSignal }) => {
      inFlight += 1;
      peakInFlight = Math.max(peakInFlight, inFlight);
      if (opts?.signal) {
        signals.push(opts.signal);
      }
      const idx = resolvers.length;
      return new Promise((resolve) => {
        resolvers.push(() => {
          inFlight -= 1;
          resolve({
            data: { id: `asset-${idx}`, width: 800, height: 800, mime_type: "image/png" },
          });
        });
      });
    });

    const { container, unmount } = renderBatchStudio();
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    const files = Array.from(
      { length: 7 },
      (_, idx) => new File(["img"], `photo-${idx}.png`, { type: "image/png" }),
    );
    fireEvent.change(fileInput, { target: { files } });

    await waitFor(() => {
      expect(inFlight).toBe(MAX_UPLOAD_CONCURRENCY);
    });
    expect(peakInFlight).toBe(MAX_UPLOAD_CONCURRENCY);

    // Resolve first upload so one preview ObjectURL is created
    act(() => {
      resolvers[0]?.();
    });
    await waitFor(() => {
      expect(resolvers.length).toBe(MAX_UPLOAD_CONCURRENCY + 1);
    });
    expect(peakInFlight).toBe(MAX_UPLOAD_CONCURRENCY);

    // Unmount mid-upload: remaining uploads must be aborted and created ObjectURLs revoked
    unmount();
    expect(signals.every((s) => s.aborted)).toBe(true);
    expect(URL.revokeObjectURL).toHaveBeenCalledWith("blob:preview");
  });

  it("supports two-phase presigned upload strategy skeleton", async () => {
    const fetchMock = vi.fn().mockResolvedValue({ ok: true, status: 200 });
    vi.stubGlobal("fetch", fetchMock);
    const requestPresign = vi.fn().mockResolvedValue({
      assetId: "presigned-asset-1",
      uploadUrl: "https://storage.example.com/upload/1",
      headers: { "x-amz-acl": "private" },
    });
    const completeUpload = vi.fn().mockResolvedValue({
      id: "presigned-asset-1",
      width: 1024,
      height: 1024,
      mime_type: "image/jpeg",
    });

    const strategy = createPresignedUploadStrategy(requestPresign, completeUpload);
    const file = new File(["jpg"], "pic.jpg", { type: "image/jpeg" });
    const controller = new AbortController();
    const asset = await strategy.upload(file, { signal: controller.signal });

    expect(asset.id).toBe("presigned-asset-1");
    expect(requestPresign).toHaveBeenCalledWith(file, { signal: controller.signal });
    expect(fetchMock).toHaveBeenCalledWith(
      "https://storage.example.com/upload/1",
      expect.objectContaining({
        method: "PUT",
        body: file,
        signal: controller.signal,
      }),
    );
    expect(completeUpload).toHaveBeenCalledWith("presigned-asset-1", {
      signal: controller.signal,
    });
  });

  it("delays ZIP ObjectURL revocation by 60_000ms and tracks consecutive exports independently", async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true });
    const revokeSpy = vi.spyOn(URL, "revokeObjectURL").mockImplementation(() => {});
    let blobSeq = 0;
    vi.spyOn(URL, "createObjectURL").mockImplementation(() => {
      blobSeq += 1;
      return `blob:url-${blobSeq}`;
    });
    vi.spyOn(HTMLAnchorElement.prototype, "click").mockImplementation(() => {});
    vi.stubGlobal(
      "fetch",
      vi.fn().mockResolvedValue({
        ok: true,
        blob: async () => new Blob(["zip-bytes"], { type: "application/zip" }),
      }),
    );

    const { container } = renderBatchStudio();
    const fileInput = container.querySelector('input[type="file"]') as HTMLInputElement;
    fireEvent.change(fileInput, {
      target: { files: [new File(["img"], "shoe.png", { type: "image/png" })] },
    });
    await screen.findByText("shoe.png");

    fireEvent.click(screen.getByRole("button", { name: "Start Batch Processing" }));
    const downloadBtn = await screen.findByText("Download ZIP");

    // First export (blob:url-2; blob:url-1 was preview)
    fireEvent.click(downloadBtn);
    await waitFor(() => {
      expect(blobSeq).toBe(2);
    });
    expect(revokeSpy).not.toHaveBeenCalledWith("blob:url-2");

    // Advance 10s, trigger second export (blob:url-3)
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    fireEvent.click(downloadBtn);
    await waitFor(() => {
      expect(blobSeq).toBe(3);
    });

    // At ~59s from first export: neither should be revoked
    await act(async () => {
      vi.advanceTimersByTime(EXPORT_ZIP_REVOKE_DELAY_MS - 11_000);
    });
    expect(revokeSpy).not.toHaveBeenCalledWith("blob:url-2");
    expect(revokeSpy).not.toHaveBeenCalledWith("blob:url-3");

    // 2s later (~61s for first export, ~51s for second): first is revoked, second still alive
    await act(async () => {
      vi.advanceTimersByTime(2_000);
    });
    expect(revokeSpy).toHaveBeenCalledWith("blob:url-2");
    expect(revokeSpy).not.toHaveBeenCalledWith("blob:url-3");

    // 10_000ms later (>60_000ms for second export): second is revoked
    await act(async () => {
      vi.advanceTimersByTime(10_000);
    });
    expect(revokeSpy).toHaveBeenCalledWith("blob:url-3");
  });
});
