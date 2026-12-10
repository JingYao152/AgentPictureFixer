import type { CropRect } from "./CropOverlay";

export const clamp = (value: number, min: number, max: number): number =>
  Math.max(min, Math.min(max, value));

/** Build a ratio-constrained rectangle from an anchor point and pointer delta. */
export const ratioRect = (
  anchorX: number,
  anchorY: number,
  dx: number,
  dy: number,
  dirX: 1 | -1,
  dirY: 1 | -1,
  ratio: number,
  canvasWidth: number,
  canvasHeight: number,
): CropRect => {
  const maxWidth = dirX > 0 ? canvasWidth - anchorX : anchorX;
  const maxHeight = dirY > 0 ? canvasHeight - anchorY : anchorY;
  let width = Math.min(dx, maxWidth);
  let height = width / ratio;
  if (dy > 0 && height > dy) {
    height = dy;
    width = height * ratio;
  }
  if (height > maxHeight) {
    height = maxHeight;
    width = height * ratio;
  }
  width = Math.min(width, maxWidth);
  height = width / ratio;
  return {
    x: dirX > 0 ? anchorX : anchorX - width,
    y: dirY > 0 ? anchorY : anchorY - height,
    width,
    height,
  };
};

/** Adjust an existing rectangle to a ratio, keeping it centered and on-canvas. */
export const constrainRectToRatio = (
  rect: CropRect,
  ratio: number,
  canvasWidth: number,
  canvasHeight: number,
): CropRect => {
  const centerX = rect.x + rect.width / 2;
  const centerY = rect.y + rect.height / 2;
  let width = Math.min(rect.width, canvasWidth);
  let height = width / ratio;
  if (height > canvasHeight) {
    height = canvasHeight;
    width = height * ratio;
  }
  return {
    x: clamp(centerX - width / 2, 0, canvasWidth - width),
    y: clamp(centerY - height / 2, 0, canvasHeight - height),
    width,
    height,
  };
};
