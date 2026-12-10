import { decode } from "blurhash";

export const MAX_BLURHASH_CACHE_SIZE = 100;

const blurhashCache = new Map<string, HTMLCanvasElement>();

export function clearBlurHashCache(): void {
  for (const canvas of blurhashCache.values()) {
    canvas.width = 0;
    canvas.height = 0;
  }
  blurhashCache.clear();
}

export function getBlurHashCacheSize(): number {
  return blurhashCache.size;
}

/**
 * Decode a BlurHash string into a memoized offscreen HTMLCanvasElement placeholder
 * backed by a bounded LRU cache that releases evicted canvas backing stores.
 */
export function getBlurHashCanvas(hash: string, width = 32, height = 32): HTMLCanvasElement | null {
  if (!hash || hash.length < 6) return null;

  const cacheKey = `${hash}_${width}_${height}`;
  const cached = blurhashCache.get(cacheKey);
  if (cached) {
    // Promote hit to most-recently-used position
    blurhashCache.delete(cacheKey);
    blurhashCache.set(cacheKey, cached);
    return cached;
  }

  try {
    const pixels = decode(hash, width, height);
    const canvas = document.createElement("canvas");
    canvas.width = width;
    canvas.height = height;

    const ctx = canvas.getContext("2d");
    if (!ctx) return null;

    const imageData = ctx.createImageData(width, height);
    imageData.data.set(pixels);
    ctx.putImageData(imageData, 0, 0);

    if (blurhashCache.size >= MAX_BLURHASH_CACHE_SIZE) {
      const oldest = blurhashCache.entries().next().value as
        | [string, HTMLCanvasElement]
        | undefined;
      if (oldest) {
        const [oldestKey, oldestCanvas] = oldest;
        blurhashCache.delete(oldestKey);
        oldestCanvas.width = 0;
        oldestCanvas.height = 0;
      }
    }

    blurhashCache.set(cacheKey, canvas);
    return canvas;
  } catch (err) {
    console.warn("Failed to decode BlurHash string:", hash, err);
    return null;
  }
}
