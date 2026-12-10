import { describe, expect, it } from "vitest";
import type { LayerNode } from "../../../api/generated/types.gen";
import { canvasToLayerPoint } from "../selectionGeometry";

const layer = (transform: LayerNode["transform"]): LayerNode => ({
  name: "Layer",
  transform,
});

describe("canvasToLayerPoint", () => {
  it("maps an untransformed layer one to one", () => {
    expect(canvasToLayerPoint(layer({}), { x: 12, y: 34 })).toEqual({
      x: 12,
      y: 34,
    });
  });

  it("removes translation and scale", () => {
    const point = canvasToLayerPoint(layer({ x: 100, y: 50, scale_x: 2, scale_y: 4 }), {
      x: 140,
      y: 90,
    });
    expect(point).toEqual({ x: 20, y: 10 });
  });

  it("inverts rotation", () => {
    const point = canvasToLayerPoint(layer({ rotation: 90 }), { x: 10, y: 0 });
    expect(point.x).toBeCloseTo(0);
    expect(point.y).toBeCloseTo(-10);
  });

  it("inverts a horizontal flip through the signed scale", () => {
    const point = canvasToLayerPoint(layer({ x: 100, flip_x: true }), {
      x: 80,
      y: 0,
    });
    expect(point).toEqual({ x: 20, y: 0 });
  });
});
