import { act, renderHook, waitFor } from "@testing-library/react";
import { afterEach, describe, expect, it, vi } from "vitest";

const mocks = vi.hoisted(() => ({
  getEmbedding: vi.fn(),
  loadBrowserOnnxRuntime: vi.fn(),
  createDecoder: vi.fn(),
  renderMaskLogitsToCanvas: vi.fn(),
}));

vi.mock("../../../api/generated/sdk.gen", () => ({
  segmentEmbeddingApiSessionsSessionIdSegmentEmbeddingPost: mocks.getEmbedding,
}));

vi.mock("../samOnnxPreview", () => ({
  loadBrowserOnnxRuntime: mocks.loadBrowserOnnxRuntime,
  SamOnnxDecoderClient: {
    create: mocks.createDecoder,
  },
  renderMaskLogitsToCanvas: mocks.renderMaskLogitsToCanvas,
}));

import { useSamHoverPreview } from "../useSamHoverPreview";

describe("useSamHoverPreview", () => {
  afterEach(() => {
    vi.clearAllMocks();
  });

  it("increments previewRevision on each successful write into a reused offscreen canvas", async () => {
    const sharedCanvas = document.createElement("canvas");
    const decodeHoverPoint = vi.fn().mockResolvedValue({
      logits: new Float32Array([1, -1, 1, -1]),
      width: 2,
      height: 2,
      originalWidth: 640,
      originalHeight: 480,
      crop: { x: 0, y: 0, width: 2, height: 2 },
    });
    const dispose = vi.fn();

    mocks.loadBrowserOnnxRuntime.mockResolvedValue({ Tensor: vi.fn(), InferenceSession: {} });
    mocks.getEmbedding.mockResolvedValue({ data: { embedding_b64: "abc" } });
    mocks.createDecoder.mockResolvedValue({
      executionProvider: "wasm",
      decodeHoverPoint,
      dispose,
    });
    mocks.renderMaskLogitsToCanvas.mockImplementation(
      (
        _logits: Float32Array,
        _w: number,
        _h: number,
        _threshold: number,
        _crop: unknown,
        targetCanvas?: HTMLCanvasElement | null,
      ) => targetCanvas ?? sharedCanvas,
    );

    const nowSpy = vi.spyOn(performance, "now");
    nowSpy.mockReturnValue(100);

    const { result, unmount } = renderHook(() =>
      useSamHoverPreview({ sessionId: "sess-1", layerId: "layer-1", enabled: true }),
    );

    await waitFor(() => {
      expect(result.current.status).toBe("ready");
    });
    expect(result.current.previewRevision).toBe(0);

    await act(async () => {
      result.current.predictHoverPoint(10, 20);
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(result.current.previewRevision).toBe(1);
    });
    expect(result.current.previewCanvas).toBe(sharedCanvas);

    nowSpy.mockReturnValue(200);
    await act(async () => {
      result.current.predictHoverPoint(30, 40);
      await Promise.resolve();
    });

    await waitFor(() => {
      expect(result.current.previewRevision).toBe(2);
    });
    expect(result.current.previewCanvas).toBe(sharedCanvas);
    expect(mocks.renderMaskLogitsToCanvas).toHaveBeenNthCalledWith(
      2,
      expect.any(Float32Array),
      2,
      2,
      0.0,
      { x: 0, y: 0, width: 2, height: 2 },
      sharedCanvas,
    );

    nowSpy.mockRestore();
    unmount();
    expect(dispose).toHaveBeenCalledTimes(1);
  });
});
