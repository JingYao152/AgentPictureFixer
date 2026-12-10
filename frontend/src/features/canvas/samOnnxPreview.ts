/**
 * Browser-side SAM / SAM-2 ONNX hover preview decoder.
 *
 * Unpacks gzip-compressed IEEE-754 float16 embeddings cached by the backend,
 * projects pointer coordinates via the encoder's 3x3 affine transform, and
 * invokes an optional ONNX Runtime Web backend (`globalThis.ort`) for
 * millisecond-level hover contour previews without mandatory bundler bloat.
 */

export interface SamEmbeddingPayload {
  asset_id: string;
  embedding_b64: string;
  embedding_shape: number[];
  dtype: "float16";
  compression: "gzip";
  original_width: number;
  original_height: number;
  input_width: number;
  input_height: number;
  transform_matrix: number[][];
  cached: boolean;
  decoder_model_url: string;
}

export interface OnnxTensorLike {
  readonly data: Float32Array | Uint8Array | Int32Array;
  readonly dims: readonly number[];
  dispose?: () => void;
}

export interface OnnxSessionLike {
  run(feeds: Record<string, OnnxTensorLike>): Promise<Record<string, OnnxTensorLike>>;
  release?: () => Promise<void> | void;
}

export interface OnnxRuntimeLike {
  Tensor: new (type: "float32", data: Float32Array, dims: readonly number[]) => OnnxTensorLike;
  InferenceSession: {
    create(
      modelUrlOrBuffer: string | ArrayBuffer,
      options?: { executionProviders?: string[] },
    ): Promise<OnnxSessionLike>;
  };
}

/** Convert one IEEE-754 binary16 bit pattern to a JavaScript float32 number. */
export function float16BitsToFloat32(bits: number): number {
  const sign = (bits & 0x8000) !== 0 ? -1 : 1;
  const exponent = (bits >> 10) & 0x1f;
  const fraction = bits & 0x03ff;

  if (exponent === 0) {
    if (fraction === 0) return sign === -1 ? -0 : 0;
    return sign * 2 ** -14 * (fraction / 1024);
  }
  if (exponent === 0x1f) {
    return fraction === 0 ? sign * Number.POSITIVE_INFINITY : Number.NaN;
  }
  return sign * 2 ** (exponent - 15) * (1 + fraction / 1024);
}

/** Decode a little-endian float16 byte buffer into a Float32Array. */
export function decodeFloat16Buffer(bytes: Uint8Array): Float32Array {
  const count = Math.floor(bytes.byteLength / 2);
  const out = new Float32Array(count);
  const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
  for (let i = 0; i < count; i += 1) {
    out[i] = float16BitsToFloat32(view.getUint16(i * 2, true));
  }
  return out;
}

/** Decode a base64 string into a Uint8Array in both browser and jsdom runtimes. */
export function base64ToBytes(b64: string): Uint8Array {
  const binary = atob(b64);
  const bytes = new Uint8Array(binary.length);
  for (let i = 0; i < binary.length; i += 1) {
    bytes[i] = binary.charCodeAt(i);
  }
  return bytes;
}

/** Decompress a gzipped Uint8Array via native DecompressionStream when available. */
export async function gunzipBytes(compressed: Uint8Array): Promise<Uint8Array> {
  if (typeof DecompressionStream === "undefined") {
    throw new Error("DecompressionStream is unavailable in this browser");
  }
  const stream = new DecompressionStream("gzip");
  const writer = stream.writable.getWriter();
  const copy = new Uint8Array(compressed.byteLength);
  copy.set(compressed);
  void writer.write(copy);
  void writer.close();

  const reader = stream.readable.getReader();
  const chunks: Uint8Array[] = [];
  let totalLength = 0;
  while (true) {
    const { done, value } = await reader.read();
    if (done) break;
    if (value) {
      chunks.push(value);
      totalLength += value.byteLength;
    }
  }
  const output = new Uint8Array(totalLength);
  let offset = 0;
  for (const chunk of chunks) {
    output.set(chunk, offset);
    offset += chunk.byteLength;
  }
  return output;
}

/** Unpack a base64 gzipped float16 SAM embedding into a Float32Array. */
export async function unpackGzipFloat16Embedding(embeddingB64: string): Promise<Float32Array> {
  const compressed = base64ToBytes(embeddingB64);
  const raw = await gunzipBytes(compressed);
  return decodeFloat16Buffer(raw);
}

/** Project a source-image pixel `(x, y)` through the encoder's 3x3 affine matrix. */
export function projectPointToEncoderSpace(
  x: number,
  y: number,
  matrix: number[][],
): [number, number] {
  const row0 = matrix[0] ?? [1, 0, 0];
  const row1 = matrix[1] ?? [0, 1, 0];
  const px = (row0[0] ?? 1) * x + (row0[1] ?? 0) * y + (row0[2] ?? 0);
  const py = (row1[0] ?? 0) * x + (row1[1] ?? 1) * y + (row1[2] ?? 0);
  return [px, py];
}

export type SamExecutionProvider = "webgpu" | "wasm";

/** Detect an ONNX Runtime Web instance exposed globally (e.g. via CDN or bundler). */
export function getBrowserOnnxRuntime(): OnnxRuntimeLike | null {
  const candidate = (globalThis as { ort?: unknown }).ort;
  if (
    candidate &&
    typeof candidate === "object" &&
    "Tensor" in candidate &&
    "InferenceSession" in candidate
  ) {
    return candidate as OnnxRuntimeLike;
  }
  return null;
}

let cachedOrtPromise: Promise<OnnxRuntimeLike | null> | null = null;

/**
 * Lazily load ONNX Runtime Web, preferring any pre-injected `globalThis.ort`.
 * Cached across calls so repeated tool activations avoid duplicate module loads.
 */
export async function loadBrowserOnnxRuntime(): Promise<OnnxRuntimeLike | null> {
  const injected = getBrowserOnnxRuntime();
  if (injected) return injected;

  if (!cachedOrtPromise) {
    cachedOrtPromise = import("onnxruntime-web")
      .then((mod) => {
        if (mod && "Tensor" in mod && "InferenceSession" in mod) {
          return mod as unknown as OnnxRuntimeLike;
        }
        return null;
      })
      .catch(() => null);
  }
  return cachedOrtPromise;
}

export interface MaskCropRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

/**
 * Compute the valid (non-padded) sub-rectangle inside a SAM decoder mask
 * corresponding to the original unpadded layer image.
 */
export function computeMaskValidCropRect(
  maskWidth: number,
  maskHeight: number,
  payload: Pick<
    SamEmbeddingPayload,
    "original_width" | "original_height" | "input_width" | "input_height" | "transform_matrix"
  >,
): MaskCropRect {
  if (maskWidth <= 0 || maskHeight <= 0) {
    return { x: 0, y: 0, width: 0, height: 0 };
  }
  const [ex0, ey0] = projectPointToEncoderSpace(0, 0, payload.transform_matrix);
  const [ex1, ey1] = projectPointToEncoderSpace(
    payload.original_width,
    payload.original_height,
    payload.transform_matrix,
  );
  const sx = maskWidth / Math.max(1, payload.input_width);
  const sy = maskHeight / Math.max(1, payload.input_height);

  const x0 = Math.max(0, Math.min(maskWidth - 1, Math.floor(Math.min(ex0, ex1) * sx)));
  const y0 = Math.max(0, Math.min(maskHeight - 1, Math.floor(Math.min(ey0, ey1) * sy)));
  const x1 = Math.max(x0 + 1, Math.min(maskWidth, Math.ceil(Math.max(ex0, ex1) * sx)));
  const y1 = Math.max(y0 + 1, Math.min(maskHeight, Math.ceil(Math.max(ey0, ey1) * sy)));
  return { x: x0, y: y0, width: x1 - x0, height: y1 - y0 };
}

/** Render decoded mask logits into a translucent cyan hover-preview canvas. */
export function renderMaskLogitsToCanvas(
  logits: Float32Array,
  maskWidth: number,
  maskHeight: number,
  threshold = 0.0,
  crop?: MaskCropRect,
  reuseCanvas?: HTMLCanvasElement | null,
): HTMLCanvasElement | null {
  if (typeof document === "undefined" || maskWidth <= 0 || maskHeight <= 0) {
    return null;
  }
  const cropX = Math.max(0, Math.min(maskWidth - 1, crop?.x ?? 0));
  const cropY = Math.max(0, Math.min(maskHeight - 1, crop?.y ?? 0));
  const cropW = Math.max(0, Math.min(maskWidth - cropX, crop?.width ?? maskWidth));
  const cropH = Math.max(0, Math.min(maskHeight - cropY, crop?.height ?? maskHeight));
  if (cropW <= 0 || cropH <= 0) return null;

  const canvas = reuseCanvas ?? document.createElement("canvas");
  if (canvas.width !== cropW) canvas.width = cropW;
  if (canvas.height !== cropH) canvas.height = cropH;
  const ctx = canvas.getContext("2d");
  if (!ctx) return null;

  const imageData = ctx.createImageData(cropW, cropH);
  const data = imageData.data;
  let selectedPixels = 0;

  for (let cy = 0; cy < cropH; cy += 1) {
    const my = cropY + cy;
    const rowStart = my * maskWidth;
    for (let cx = 0; cx < cropW; cx += 1) {
      const mx = cropX + cx;
      const idx = rowStart + mx;
      if (idx >= logits.length) continue;
      const active = (logits[idx] ?? -1) > threshold;
      if (!active) continue;
      selectedPixels += 1;
      const isEdge =
        cx === 0 ||
        cy === 0 ||
        cx === cropW - 1 ||
        cy === cropH - 1 ||
        (logits[idx - 1] ?? -1) <= threshold ||
        (logits[idx + 1] ?? -1) <= threshold ||
        (logits[idx - maskWidth] ?? -1) <= threshold ||
        (logits[idx + maskWidth] ?? -1) <= threshold;

      const offset = (cy * cropW + cx) * 4;
      if (isEdge) {
        data[offset] = 56;
        data[offset + 1] = 189;
        data[offset + 2] = 248;
        data[offset + 3] = 235;
      } else {
        data[offset] = 14;
        data[offset + 1] = 165;
        data[offset + 2] = 233;
        data[offset + 3] = 95;
      }
    }
  }

  if (selectedPixels === 0) return null;
  ctx.putImageData(imageData, 0, 0);
  return canvas;
}

export class SamOnnxDecoderClient {
  private readonly ort: OnnxRuntimeLike;
  private readonly session: OnnxSessionLike;
  private readonly embeddingTensor: OnnxTensorLike;
  private readonly pointLabelsTensor: OnnxTensorLike;
  private readonly maskInputTensor: OnnxTensorLike;
  private readonly hasMaskInputTensor: OnnxTensorLike;
  private readonly origImSizeTensor: OnnxTensorLike;
  private readonly payload: SamEmbeddingPayload;
  private disposed = false;
  readonly executionProvider: SamExecutionProvider;

  constructor(
    ort: OnnxRuntimeLike,
    session: OnnxSessionLike,
    embeddingData: Float32Array,
    payload: SamEmbeddingPayload,
    executionProvider: SamExecutionProvider = "wasm",
  ) {
    this.ort = ort;
    this.session = session;
    this.payload = payload;
    this.executionProvider = executionProvider;
    this.embeddingTensor = new ort.Tensor("float32", embeddingData, payload.embedding_shape);
    this.pointLabelsTensor = new ort.Tensor("float32", new Float32Array([1, -1]), [1, 2]);
    this.maskInputTensor = new ort.Tensor("float32", new Float32Array(256 * 256), [1, 1, 256, 256]);
    this.hasMaskInputTensor = new ort.Tensor("float32", new Float32Array([0]), [1]);
    this.origImSizeTensor = new ort.Tensor(
      "float32",
      new Float32Array([payload.input_height, payload.input_width]),
      [2],
    );
  }

  static async create(
    payload: SamEmbeddingPayload,
    options?: {
      runtime?: OnnxRuntimeLike | null;
      unpack?: (b64: string) => Promise<Float32Array>;
    },
  ): Promise<SamOnnxDecoderClient> {
    const ort = options?.runtime !== undefined ? options.runtime : await loadBrowserOnnxRuntime();
    if (!ort) {
      throw new Error("Browser ONNX runtime is not available");
    }
    const embeddingData = await (options?.unpack ?? unpackGzipFloat16Embedding)(
      payload.embedding_b64,
    );

    let session: OnnxSessionLike;
    let executionProvider: SamExecutionProvider = "webgpu";
    try {
      session = await ort.InferenceSession.create(payload.decoder_model_url, {
        executionProviders: ["webgpu"],
      });
    } catch {
      executionProvider = "wasm";
      session = await ort.InferenceSession.create(payload.decoder_model_url, {
        executionProviders: ["wasm"],
      });
    }

    return new SamOnnxDecoderClient(ort, session, embeddingData, payload, executionProvider);
  }

  async decodeHoverPoint(
    layerX: number,
    layerY: number,
  ): Promise<{
    logits: Float32Array;
    width: number;
    height: number;
    crop: MaskCropRect;
    originalWidth: number;
    originalHeight: number;
  } | null> {
    if (
      this.disposed ||
      layerX < 0 ||
      layerY < 0 ||
      layerX > this.payload.original_width ||
      layerY > this.payload.original_height
    ) {
      return null;
    }

    const [px, py] = projectPointToEncoderSpace(layerX, layerY, this.payload.transform_matrix);
    const pointCoords = new this.ort.Tensor("float32", new Float32Array([px, py, 0, 0]), [1, 2, 2]);
    let outputs: Record<string, OnnxTensorLike> | null = null;

    try {
      outputs = await this.session.run({
        image_embeddings: this.embeddingTensor,
        point_coords: pointCoords,
        point_labels: this.pointLabelsTensor,
        mask_input: this.maskInputTensor,
        has_mask_input: this.hasMaskInputTensor,
        orig_im_size: this.origImSizeTensor,
      });

      const maskOutput = outputs.masks ?? outputs.low_res_masks ?? Object.values(outputs)[0];
      if (!maskOutput || !(maskOutput.data instanceof Float32Array)) {
        return null;
      }
      const dims = maskOutput.dims;
      const height = dims[dims.length - 2] ?? 256;
      const width = dims[dims.length - 1] ?? 256;
      const crop = computeMaskValidCropRect(width, height, this.payload);
      // Copy logits into an independent Float32Array before disposing ONNX output tensors
      const logitsCopy = new Float32Array(maskOutput.data);
      return {
        logits: logitsCopy,
        width,
        height,
        crop,
        originalWidth: this.payload.original_width,
        originalHeight: this.payload.original_height,
      };
    } finally {
      pointCoords.dispose?.();
      if (outputs) {
        for (const tensor of Object.values(outputs)) {
          tensor?.dispose?.();
        }
      }
    }
  }

  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    this.embeddingTensor.dispose?.();
    this.pointLabelsTensor.dispose?.();
    this.maskInputTensor.dispose?.();
    this.hasMaskInputTensor.dispose?.();
    this.origImSizeTensor.dispose?.();
    void this.session.release?.();
  }
}
