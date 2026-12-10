import { describe, expect, it, vi } from "vitest";
import {
  type OnnxRuntimeLike,
  type SamEmbeddingPayload,
  SamOnnxDecoderClient,
  computeMaskValidCropRect,
  decodeFloat16Buffer,
  float16BitsToFloat32,
  getBrowserOnnxRuntime,
  loadBrowserOnnxRuntime,
  projectPointToEncoderSpace,
  renderMaskLogitsToCanvas,
} from "../samOnnxPreview";

const SAMPLE_PAYLOAD: SamEmbeddingPayload = {
  asset_id: "asset-1",
  embedding_b64: "H4sIAAAAAAAAAw==",
  embedding_shape: [1, 1, 2, 2],
  dtype: "float16",
  compression: "gzip",
  original_width: 640,
  original_height: 480,
  input_width: 1024,
  input_height: 684,
  transform_matrix: [
    [1.5, 0, 10],
    [0, 1.5, 20],
    [0, 0, 1],
  ],
  cached: false,
  decoder_model_url: "/api/sessions/segmentation/decoder-model",
};

describe("samOnnxPreview", () => {
  it("decodes IEEE-754 float16 bit patterns accurately", () => {
    // 0.0, 1.0 (0x3c00), -2.0 (0xc000), 0.5 (0x3800)
    expect(float16BitsToFloat32(0x0000)).toBe(0);
    expect(float16BitsToFloat32(0x3c00)).toBe(1);
    expect(float16BitsToFloat32(0xc000)).toBe(-2);
    expect(float16BitsToFloat32(0x3800)).toBe(0.5);

    const bytes = new Uint8Array([0x00, 0x3c, 0x00, 0xc0, 0x00, 0x38]);
    const decoded = decodeFloat16Buffer(bytes);
    expect(Array.from(decoded)).toEqual([1, -2, 0.5]);
  });

  it("projects hover coordinates through the 3x3 affine transform matrix", () => {
    const [px, py] = projectPointToEncoderSpace(100, 200, SAMPLE_PAYLOAD.transform_matrix);
    expect(px).toBe(160);
    expect(py).toBe(320);
  });

  it("returns null runtime when globalThis.ort is not loaded", () => {
    expect(getBrowserOnnxRuntime()).toBeNull();
  });

  it("computes unpadded valid crop rect for square images in 1024x684 encoder space", () => {
    const squarePayload = {
      original_width: 1000,
      original_height: 1000,
      input_width: 1024,
      input_height: 684,
      transform_matrix: [
        [0.684, 0, 0],
        [0, 0.684, 0],
        [0, 0, 1],
      ],
    };
    const fullResCrop = computeMaskValidCropRect(1024, 684, squarePayload);
    expect(fullResCrop).toEqual({ x: 0, y: 0, width: 684, height: 684 });

    const lowResCrop = computeMaskValidCropRect(256, 256, squarePayload);
    expect(lowResCrop).toEqual({ x: 0, y: 0, width: 171, height: 256 });
  });

  it("runs ONNX decoder session with projected coordinates and returns mask logits", async () => {
    const runMock = vi.fn().mockResolvedValue({
      masks: {
        data: new Float32Array([1.2, -0.5, 0.8, -1.0]),
        dims: [1, 1, 2, 2],
      },
    });
    const releaseMock = vi.fn();

    class FakeTensor {
      readonly data: Float32Array;
      readonly dims: readonly number[];
      constructor(_type: "float32", data: Float32Array, dims: readonly number[]) {
        this.data = data;
        this.dims = dims;
      }
    }

    const fakeRuntime: OnnxRuntimeLike = {
      Tensor: FakeTensor,
      InferenceSession: {
        create: vi.fn().mockResolvedValue({ run: runMock, release: releaseMock }),
      },
    };

    const client = await SamOnnxDecoderClient.create(SAMPLE_PAYLOAD, {
      runtime: fakeRuntime,
      unpack: async () => new Float32Array([0.1, 0.2, 0.3, 0.4]),
    });

    const outOfBounds = await client.decodeHoverPoint(-5, 10);
    expect(outOfBounds).toBeNull();

    const result = await client.decodeHoverPoint(100, 200);
    expect(result).not.toBeNull();
    expect(result?.width).toBe(2);
    expect(result?.height).toBe(2);
    expect(result?.originalWidth).toBe(640);
    expect(result?.originalHeight).toBe(480);
    expect(result?.crop.width).toBeGreaterThan(0);
    expect(runMock).toHaveBeenCalledTimes(1);

    const feeds = runMock.mock.calls[0]?.[0];
    expect(Array.from(feeds.point_coords.data)).toEqual([160, 320, 0, 0]);
    expect(Array.from(feeds.point_labels.data)).toEqual([1, -1]);

    client.dispose();
    expect(releaseMock).toHaveBeenCalledTimes(1);
  });

  it("falls back from webgpu to wasm when webgpu session initialization fails", async () => {
    const createMock = vi
      .fn()
      .mockRejectedValueOnce(new Error("WebGPU adapter unavailable"))
      .mockResolvedValueOnce({ run: vi.fn(), release: vi.fn() });

    class FakeTensor {
      readonly data: Float32Array;
      readonly dims: readonly number[];
      constructor(_type: "float32", data: Float32Array, dims: readonly number[]) {
        this.data = data;
        this.dims = dims;
      }
    }

    const fakeRuntime: OnnxRuntimeLike = {
      Tensor: FakeTensor,
      InferenceSession: { create: createMock },
    };

    const client = await SamOnnxDecoderClient.create(SAMPLE_PAYLOAD, {
      runtime: fakeRuntime,
      unpack: async () => new Float32Array([0.1, 0.2, 0.3, 0.4]),
    });

    expect(createMock).toHaveBeenNthCalledWith(1, SAMPLE_PAYLOAD.decoder_model_url, {
      executionProviders: ["webgpu"],
    });
    expect(createMock).toHaveBeenNthCalledWith(2, SAMPLE_PAYLOAD.decoder_model_url, {
      executionProviders: ["wasm"],
    });
    expect(client.executionProvider).toBe("wasm");
  });

  it("loads injected globalThis.ort synchronously via loadBrowserOnnxRuntime", async () => {
    const fakeOrt = { Tensor: vi.fn(), InferenceSession: { create: vi.fn() } };
    (globalThis as { ort?: unknown }).ort = fakeOrt;
    try {
      expect(await loadBrowserOnnxRuntime()).toBe(fakeOrt);
    } finally {
      (globalThis as { ort?: unknown }).ort = undefined;
    }
  });

  it("reuses pre-allocated constant tensors and disposes per-hover input & output tensors in try/finally", async () => {
    const createdTensors: Array<{ dispose: ReturnType<typeof vi.fn>; dims: readonly number[] }> =
      [];
    const outputDisposeSpies: Array<ReturnType<typeof vi.fn>> = [];

    class TrackingTensor {
      readonly data: Float32Array;
      readonly dims: readonly number[];
      readonly dispose = vi.fn();
      constructor(_type: "float32", data: Float32Array, dims: readonly number[]) {
        this.data = data;
        this.dims = dims;
        createdTensors.push(this);
      }
    }

    const runMock = vi.fn().mockImplementation(async () => {
      const maskDispose = vi.fn();
      const iouDispose = vi.fn();
      outputDisposeSpies.push(maskDispose, iouDispose);
      return {
        masks: {
          data: new Float32Array([1.5, -0.2, 0.9, -0.5]),
          dims: [1, 1, 2, 2],
          dispose: maskDispose,
        },
        iou_predictions: {
          data: new Float32Array([0.95]),
          dims: [1, 1],
          dispose: iouDispose,
        },
      };
    });
    const releaseMock = vi.fn();

    const client = await SamOnnxDecoderClient.create(SAMPLE_PAYLOAD, {
      runtime: {
        Tensor: TrackingTensor,
        InferenceSession: {
          create: vi.fn().mockResolvedValue({ run: runMock, release: releaseMock }),
        },
      },
      unpack: async () => new Float32Array([0.1, 0.2, 0.3, 0.4]),
    });

    // 5 pre-allocated tensors: embedding + 4 constants
    expect(createdTensors).toHaveLength(5);

    const first = await client.decodeHoverPoint(10, 20);
    const second = await client.decodeHoverPoint(30, 40);

    // Only 2 per-hover point_coords tensors created (total 7)
    expect(createdTensors).toHaveLength(7);
    expect(first?.logits).toEqual(new Float32Array([1.5, -0.2, 0.9, -0.5]));
    expect(second?.logits).toEqual(new Float32Array([1.5, -0.2, 0.9, -0.5]));

    // Constant tensors are identical references across calls
    const feed0 = runMock.mock.calls[0]?.[0];
    const feed1 = runMock.mock.calls[1]?.[0];
    expect(feed0.mask_input).toBe(feed1.mask_input);
    expect(feed0.point_labels).toBe(feed1.point_labels);
    expect(feed0.has_mask_input).toBe(feed1.has_mask_input);
    expect(feed0.orig_im_size).toBe(feed1.orig_im_size);

    // Per-hover point_coords & all output tensors were disposed immediately
    expect(createdTensors[5]?.dispose).toHaveBeenCalledTimes(1);
    expect(createdTensors[6]?.dispose).toHaveBeenCalledTimes(1);
    for (const spy of outputDisposeSpies) {
      expect(spy).toHaveBeenCalledTimes(1);
    }

    // Even if session.run throws, point_coords is still disposed
    runMock.mockRejectedValueOnce(new Error("Inference failed"));
    await expect(client.decodeHoverPoint(50, 60)).rejects.toThrow("Inference failed");
    expect(createdTensors[7]?.dispose).toHaveBeenCalledTimes(1);

    // client.dispose() disposes embedding + all 4 constant tensors + releases session
    client.dispose();
    for (let i = 0; i < 5; i += 1) {
      expect(createdTensors[i]?.dispose).toHaveBeenCalledTimes(1);
    }
    expect(releaseMock).toHaveBeenCalledTimes(1);
  });

  it("reuses a provided offscreen canvas in renderMaskLogitsToCanvas", () => {
    const reuse = document.createElement("canvas");
    const putImageData = vi.fn();
    vi.spyOn(reuse, "getContext").mockReturnValue({
      createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) }),
      putImageData,
    } as unknown as CanvasRenderingContext2D);

    const out = renderMaskLogitsToCanvas(
      new Float32Array([1.0, -1.0, -1.0, 1.0]),
      2,
      2,
      0.0,
      undefined,
      reuse,
    );
    expect(out).toBe(reuse);
    expect(reuse.width).toBe(2);
    expect(reuse.height).toBe(2);
    expect(putImageData).toHaveBeenCalledTimes(1);
  });
});
