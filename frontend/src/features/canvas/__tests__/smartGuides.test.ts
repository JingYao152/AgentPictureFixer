import { describe, expect, it } from "vitest";
import { computeSmartGuides } from "../smartGuides";

describe("computeSmartGuides", () => {
  it("snaps dragged layer center to artboard center", () => {
    const result = computeSmartGuides({
      draggedBounds: { x: 448, y: 247, width: 100, height: 100 },
      canvasWidth: 1000,
      canvasHeight: 600,
      siblingBounds: [],
      zoom: 1,
    });

    expect(result.dx).toBe(2);
    expect(result.dy).toBe(3);
    expect(result.guides).toHaveLength(2);
    expect(result.guides[0]).toMatchObject({ orientation: "vertical", position: 500 });
    expect(result.guides[1]).toMatchObject({ orientation: "horizontal", position: 300 });
  });

  it("snaps to artboard edges", () => {
    const result = computeSmartGuides({
      draggedBounds: { x: 4, y: 497, width: 100, height: 100 },
      canvasWidth: 1000,
      canvasHeight: 600,
      siblingBounds: [],
      zoom: 1,
    });

    expect(result.dx).toBe(-4);
    expect(result.dy).toBe(3);
    expect(result.guides.some((g) => g.orientation === "vertical" && g.position === 0)).toBe(true);
    expect(result.guides.some((g) => g.orientation === "horizontal" && g.position === 600)).toBe(
      true,
    );
  });

  it("snaps to sibling layer edges and centers", () => {
    const result = computeSmartGuides({
      draggedBounds: { x: 196, y: 147, width: 80, height: 60 },
      canvasWidth: 1000,
      canvasHeight: 800,
      siblingBounds: [{ id: "sib-1", x: 200, y: 150, width: 120, height: 80 }],
      zoom: 1,
    });

    expect(result.dx).toBe(4);
    expect(result.dy).toBe(3);
    expect(result.guides.some((g) => g.orientation === "vertical" && g.position === 200)).toBe(
      true,
    );
    expect(result.guides.some((g) => g.orientation === "horizontal" && g.position === 150)).toBe(
      true,
    );
  });

  it("compensates snap threshold by zoom (6px / zoom)", () => {
    // At zoom=2, threshold is 3px in canvas units -> 4px offset should NOT snap
    const zoomedIn = computeSmartGuides({
      draggedBounds: { x: 446, y: 100, width: 100, height: 100 },
      canvasWidth: 1000,
      canvasHeight: 600,
      siblingBounds: [],
      zoom: 2,
    });
    expect(zoomedIn.dx).toBe(0);
    expect(zoomedIn.guides).toHaveLength(0);

    // At zoom=0.5, threshold is 12px in canvas units -> 10px offset SHOULD snap
    const zoomedOut = computeSmartGuides({
      draggedBounds: { x: 440, y: 100, width: 100, height: 100 },
      canvasWidth: 1000,
      canvasHeight: 600,
      siblingBounds: [],
      zoom: 0.5,
    });
    expect(zoomedOut.dx).toBe(10);
    expect(zoomedOut.guides).toHaveLength(1);
  });

  it("returns relative delta (dx, dy) suitable for rotated/flipped bounding boxes", () => {
    const result = computeSmartGuides({
      draggedBounds: { x: 497, y: 100, width: 141.4, height: 141.4 },
      canvasWidth: 1000,
      canvasHeight: 800,
      siblingBounds: [],
      zoom: 1,
    });

    expect(result.dx).toBe(3);
    expect(result.dy).toBe(0);
  });
});
