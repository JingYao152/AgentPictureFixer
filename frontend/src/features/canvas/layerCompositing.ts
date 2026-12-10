import type Konva from "konva";
import { useEffect, useState } from "react";
import type { LayerNode } from "../../api/generated/types.gen";

export type LayerBlendMode = NonNullable<LayerNode["blend_mode"]>;

type KonvaComposite = Konva.NodeConfig["globalCompositeOperation"];

const KONVA_BLEND_MODES: Record<LayerBlendMode, KonvaComposite> = {
  normal: undefined,
  multiply: "multiply",
  screen: "screen",
  overlay: "overlay",
  soft_light: "soft-light",
};

/** Map a document blend mode to Konva's globalCompositeOperation value. */
export function konvaBlendMode(mode: LayerBlendMode | undefined): KonvaComposite {
  return KONVA_BLEND_MODES[mode ?? "normal"];
}

/**
 * Normalize a mask image into an alpha-only canvas. Masks produced by the
 * backend carry their shape in the alpha channel; grayscale masks fall back to
 * luminance so both forms clip identically.
 */
export function prepareMaskCanvas(mask: HTMLImageElement): HTMLCanvasElement {
  const canvas = document.createElement("canvas");
  canvas.width = Math.max(1, mask.naturalWidth || mask.width);
  canvas.height = Math.max(1, mask.naturalHeight || mask.height);
  const context = canvas.getContext("2d", { willReadFrequently: true });
  if (!context) return canvas;
  context.drawImage(mask, 0, 0, canvas.width, canvas.height);

  const image = context.getImageData(0, 0, canvas.width, canvas.height);
  const { data } = image;
  let hasAlpha = false;
  for (let index = 3; index < data.length; index += 4) {
    if ((data[index] ?? 255) < 250) {
      hasAlpha = true;
      break;
    }
  }
  if (!hasAlpha) {
    for (let index = 0; index < data.length; index += 4) {
      const luminance =
        0.2126 * (data[index] ?? 0) +
        0.7152 * (data[index + 1] ?? 0) +
        0.0722 * (data[index + 2] ?? 0);
      data[index + 3] = luminance;
    }
    context.putImageData(image, 0, 0);
  }
  return canvas;
}

/** Load and normalize a layer mask for canvas compositing. */
export function useMaskCanvas(maskUrl: string | null | undefined): HTMLCanvasElement | null {
  const [canvas, setCanvas] = useState<HTMLCanvasElement | null>(null);

  useEffect(() => {
    if (!maskUrl) {
      setCanvas(null);
      return;
    }
    const image = new Image();
    image.crossOrigin = "anonymous";
    image.onload = () => setCanvas(prepareMaskCanvas(image));
    image.onerror = () => {
      console.warn("Failed to load layer mask at:", maskUrl);
      setCanvas(null);
    };
    image.src = maskUrl;
    return () => {
      image.onload = null;
      image.onerror = null;
    };
  }, [maskUrl]);

  return canvas;
}

/** Apply a mask alpha channel to a rendered canvas without mutating the source. */
export function applyAlphaMask(
  source: HTMLCanvasElement,
  mask: CanvasImageSource,
  inverted: boolean,
  reuseCanvas?: HTMLCanvasElement | null,
): HTMLCanvasElement {
  const canvas = reuseCanvas ?? document.createElement("canvas");
  if (canvas.width !== source.width) canvas.width = source.width;
  if (canvas.height !== source.height) canvas.height = source.height;
  const context = canvas.getContext("2d");
  if (!context) return source;
  context.globalCompositeOperation = "source-over";
  context.clearRect(0, 0, canvas.width, canvas.height);
  context.drawImage(source, 0, 0);
  context.globalCompositeOperation = inverted ? "destination-out" : "destination-in";
  context.drawImage(mask, 0, 0, canvas.width, canvas.height);
  context.globalCompositeOperation = "source-over";
  return canvas;
}

interface MaskCompositeEntry {
  mask: CanvasImageSource;
  inverted: boolean;
  revision: number;
  result: HTMLCanvasElement;
}

const maskCompositeCache = new WeakMap<HTMLCanvasElement, MaskCompositeEntry>();

/**
 * Reuse a layer's masked composite until its mask, inversion, or the
 * rendered pixels (revision) change.
 *
 * Args:
 *   source: The layer's rendered source canvas.
 *   mask: Normalized mask canvas.
 *   inverted: Whether the mask is inverted.
 *   revision: Increments whenever `source` is re-rendered.
 *
 * Returns:
 *   The cached or freshly composited canvas.
 */
export function applyMaskedCompositeCached(
  source: HTMLCanvasElement,
  mask: CanvasImageSource,
  inverted: boolean,
  revision: number,
): HTMLCanvasElement {
  const cached = maskCompositeCache.get(source);
  if (
    cached &&
    cached.mask === mask &&
    cached.inverted === inverted &&
    cached.revision === revision
  ) {
    return cached.result;
  }
  const result = applyAlphaMask(source, mask, inverted, cached?.result);
  maskCompositeCache.set(source, { mask, inverted, revision, result });
  return result;
}
