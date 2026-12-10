import { afterEach, describe, expect, it, vi } from "vitest";
import {
  MAX_BLURHASH_CACHE_SIZE,
  clearBlurHashCache,
  getBlurHashCacheSize,
  getBlurHashCanvas,
} from "../BlurHashCanvas";
import { applyMaskedCompositeCached } from "../layerCompositing";

function installFake2d() {
  const drawImage = vi.fn();
  const spy = vi.spyOn(HTMLCanvasElement.prototype, "getContext");
  spy.mockImplementation(((type: string) => {
    if (type === "2d") {
      return {
        drawImage,
        clearRect: vi.fn(),
        globalCompositeOperation: "source-over",
      } as unknown as CanvasRenderingContext2D;
    }
    return null;
  }) as typeof HTMLCanvasElement.prototype.getContext);
  return drawImage;
}

function makeCanvas(): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = 16;
  canvas.height = 16;
  return canvas;
}

describe("applyMaskedCompositeCached", () => {
  afterEach(() => {
    vi.restoreAllMocks();
  });

  it("reuses the composite canvas in place and only redraws when mask, inversion, or revision changes", () => {
    const drawImage = installFake2d();
    const source = makeCanvas();
    const mask = makeCanvas();

    const first = applyMaskedCompositeCached(source, mask, false, 1);
    expect(drawImage).toHaveBeenCalledTimes(2);

    // Same revision/mask/inversion: cache hit without redraw
    expect(applyMaskedCompositeCached(source, mask, false, 1)).toBe(first);
    expect(drawImage).toHaveBeenCalledTimes(2);

    // Revision changes: reuses the exact same canvas in place and redraws
    expect(applyMaskedCompositeCached(source, mask, false, 2)).toBe(first);
    expect(drawImage).toHaveBeenCalledTimes(4);

    // Inversion changes: reuses the exact same canvas in place and redraws
    expect(applyMaskedCompositeCached(source, mask, true, 2)).toBe(first);
    expect(drawImage).toHaveBeenCalledTimes(6);
  });

  it("keeps a layer's composite when another layer updates", () => {
    installFake2d();
    const layerA = makeCanvas();
    const layerB = makeCanvas();
    const maskA = makeCanvas();
    const maskB = makeCanvas();

    const compositeA = applyMaskedCompositeCached(layerA, maskA, false, 1);
    applyMaskedCompositeCached(layerB, maskB, false, 7);

    expect(applyMaskedCompositeCached(layerA, maskA, false, 1)).toBe(compositeA);
  });
});

describe("BlurHashCanvas LRU cache", () => {
  afterEach(() => {
    clearBlurHashCache();
    vi.restoreAllMocks();
  });

  it("caps cache at 100 entries and zeros out evicted canvas dimensions", () => {
    vi.spyOn(HTMLCanvasElement.prototype, "getContext").mockReturnValue({
      createImageData: (w: number, h: number) => ({ data: new Uint8ClampedArray(w * h * 4) }),
      putImageData: vi.fn(),
    } as unknown as CanvasRenderingContext2D);

    const validHash = "LEHV6nWB2yk8pyo0adR*.7kCMdnj";
    const first = getBlurHashCanvas(validHash, 16, 16);
    expect(first).not.toBeNull();
    expect(first?.width).toBe(16);

    for (let i = 1; i <= MAX_BLURHASH_CACHE_SIZE; i += 1) {
      getBlurHashCanvas(validHash, 16 + i, 16);
    }

    expect(getBlurHashCacheSize()).toBe(MAX_BLURHASH_CACHE_SIZE);
    // Oldest entry (16x16) was evicted and its backing store zeroed
    expect(first?.width).toBe(0);
    expect(first?.height).toBe(0);
  });
});
