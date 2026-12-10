import type { Transform2D } from "../../api/generated/types.gen";

export interface TransformNodeGeometry {
  x(): number;
  y(): number;
  scaleX(): number;
  scaleY(): number;
  rotation(): number;
}

/** Convert a Konva node's absolute geometry into a document transform. */
export const transformFromNode = (node: TransformNodeGeometry): Transform2D => {
  const scaleX = node.scaleX();
  const scaleY = node.scaleY();
  return {
    x: Math.round(node.x()),
    y: Math.round(node.y()),
    scale_x: Number(Math.abs(scaleX).toFixed(4)),
    scale_y: Number(Math.abs(scaleY).toFixed(4)),
    rotation: Number(node.rotation().toFixed(3)),
    flip_x: scaleX < 0,
    flip_y: scaleY < 0,
  };
};

export const isSameTransform = (a: Transform2D, b: Transform2D): boolean =>
  a.x === b.x &&
  a.y === b.y &&
  a.scale_x === b.scale_x &&
  a.scale_y === b.scale_y &&
  a.rotation === b.rotation &&
  a.flip_x === b.flip_x &&
  a.flip_y === b.flip_y;
