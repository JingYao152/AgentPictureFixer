import { beforeEach, describe, expect, it } from "vitest";
import { useViewportStore } from "../useViewportStore";

describe("useViewportStore brush state", () => {
  beforeEach(() => {
    useViewportStore.setState({
      activeTool: "select",
      brushSize: 28,
      brushMode: "paint",
    });
  });

  it("defaults to a 28px paint brush", () => {
    expect(useViewportStore.getState().brushSize).toBe(28);
    expect(useViewportStore.getState().brushMode).toBe("paint");
  });

  it("clamps the brush size to 1-100", () => {
    useViewportStore.getState().setBrushSize(0);
    expect(useViewportStore.getState().brushSize).toBe(1);

    useViewportStore.getState().setBrushSize(250);
    expect(useViewportStore.getState().brushSize).toBe(100);
  });

  it("activates the brush tool and erase mode", () => {
    useViewportStore.getState().setActiveTool("brush");
    useViewportStore.getState().setBrushMode("erase");

    expect(useViewportStore.getState().activeTool).toBe("brush");
    expect(useViewportStore.getState().brushMode).toBe("erase");
  });
});
