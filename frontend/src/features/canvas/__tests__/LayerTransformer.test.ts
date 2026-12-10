import { describe, expect, it } from "vitest";
import { transformFromNode } from "../transformGeometry";

const makeNode = (x: number, y: number, scaleX: number, scaleY: number, rotation = 0) => ({
  x: () => x,
  y: () => y,
  scaleX: () => scaleX,
  scaleY: () => scaleY,
  rotation: () => rotation,
});

describe("transformFromNode", () => {
  it("commits position, scale, and rotation", () => {
    const transform = transformFromNode(makeNode(12.4, 8.6, 1.5, 2.25, 33.333));
    expect(transform).toEqual({
      x: 12,
      y: 9,
      scale_x: 1.5,
      scale_y: 2.25,
      rotation: 33.333,
      flip_x: false,
      flip_y: false,
    });
  });

  it("keeps flips as flags with positive scale", () => {
    const transform = transformFromNode(makeNode(0, 0, -2, -0.5));
    expect(transform.scale_x).toBe(2);
    expect(transform.scale_y).toBe(0.5);
    expect(transform.flip_x).toBe(true);
    expect(transform.flip_y).toBe(true);
  });
});
