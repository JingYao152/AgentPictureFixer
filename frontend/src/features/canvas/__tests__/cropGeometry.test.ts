import { describe, expect, it } from "vitest";
import { constrainRectToRatio, ratioRect } from "../cropGeometry";

describe("crop geometry", () => {
  it("keeps a dragged rectangle at the preset ratio", () => {
    const rect = ratioRect(0, 0, 100, 50, 1, 1, 1, 1000, 800);
    expect(rect.width).toBe(rect.height);
    expect(rect.width).toBe(50);
  });

  it("stays inside the canvas when dragged past an edge", () => {
    const rect = ratioRect(900, 700, 500, 500, 1, 1, 16 / 9, 1000, 800);
    expect(rect.x + rect.width).toBeLessThanOrEqual(1000);
    expect(rect.y + rect.height).toBeLessThanOrEqual(800);
    expect(rect.width / rect.height).toBeCloseTo(16 / 9, 5);
  });

  it("adjusts an existing rectangle to the preset ratio", () => {
    const rect = constrainRectToRatio(
      { x: 100, y: 100, width: 300, height: 300 },
      16 / 9,
      1000,
      800,
    );
    expect(rect.width / rect.height).toBeCloseTo(16 / 9, 5);
    expect(rect.x).toBeGreaterThanOrEqual(0);
    expect(rect.y).toBeGreaterThanOrEqual(0);
    expect(rect.x + rect.width).toBeLessThanOrEqual(1000);
    expect(rect.y + rect.height).toBeLessThanOrEqual(800);
  });
});
