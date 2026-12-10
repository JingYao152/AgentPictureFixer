import type { LayerNode } from "../../api/generated/types.gen";

/**
 * Maps a stage-space point into the layer asset's local coordinates.
 *
 * The inverse matches the Konva node composition: translate, rotate, then
 * divide by the signed scale (negative when the layer is flipped).
 */
export function canvasToLayerPoint(
  layer: LayerNode,
  point: { x: number; y: number },
): { x: number; y: number } {
  const transform = layer.transform ?? {};
  const dx = point.x - (transform.x ?? 0);
  const dy = point.y - (transform.y ?? 0);
  const angle = -((transform.rotation ?? 0) * Math.PI) / 180;
  const rotatedX = dx * Math.cos(angle) - dy * Math.sin(angle);
  const rotatedY = dx * Math.sin(angle) + dy * Math.cos(angle);
  const scaleX = (transform.scale_x ?? 1) * (transform.flip_x ? -1 : 1);
  const scaleY = (transform.scale_y ?? 1) * (transform.flip_y ? -1 : 1);

  return { x: rotatedX / scaleX, y: rotatedY / scaleY };
}
