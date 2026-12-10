import { act, cleanup, render } from "@testing-library/react";
import { type ReactNode, forwardRef, useImperativeHandle } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";

const konvaMocks = vi.hoisted(() => ({
  animationStarts: vi.fn(),
  animationStops: vi.fn(),
  hoverImageBatchDraw: vi.fn(),
  layerProps: {} as Record<string, (...args: unknown[]) => void>,
}));

vi.mock("konva", () => ({
  default: {
    Animation: class {
      start() {
        konvaMocks.animationStarts();
      }
      stop() {
        konvaMocks.animationStops();
      }
    },
    Line: class {},
  },
}));

vi.mock("react-konva", () => ({
  Image: forwardRef((_props: Record<string, unknown>, ref) => {
    useImperativeHandle(ref, () => ({
      getLayer: () => ({ batchDraw: konvaMocks.hoverImageBatchDraw }),
    }));
    return null;
  }),
  Layer: forwardRef((props: Record<string, unknown>, ref) => {
    konvaMocks.layerProps = props as Record<string, (...args: unknown[]) => void>;
    useImperativeHandle(ref, () => ({ find: () => [], batchDraw: () => {} }));
    return (props.children as ReactNode) ?? null;
  }),
  Line: () => null,
}));

import BrushMaskLayer, { parseTintRgb, rasterizeMaskCanvas } from "../BrushMaskLayer";

function createMockCanvas(width: number, height: number, initialAlpha: number[]) {
  const ops: string[] = [];
  const data = new Uint8ClampedArray(width * height * 4);
  for (let i = 0; i < initialAlpha.length; i++) {
    data[i * 4 + 3] = initialAlpha[i] ?? 0;
  }
  const imageData = { data, width, height } as ImageData;
  let putCalled = false;

  const ctx = {
    globalCompositeOperation: "source-over",
    strokeStyle: "",
    fillStyle: "",
    lineWidth: 1,
    lineCap: "round",
    lineJoin: "round",
    clearRect: vi.fn(() => ops.push("clearRect")),
    drawImage: vi.fn(() => ops.push(`drawImage:${ctx.globalCompositeOperation}`)),
    fillRect: vi.fn(() => ops.push(`fillRect:${ctx.globalCompositeOperation}`)),
    beginPath: vi.fn(),
    arc: vi.fn(() => ops.push(`arc:${ctx.globalCompositeOperation}`)),
    moveTo: vi.fn(),
    lineTo: vi.fn(),
    fill: vi.fn(() => ops.push(`fill:${ctx.globalCompositeOperation}`)),
    stroke: vi.fn(() => ops.push(`stroke:${ctx.globalCompositeOperation}`)),
    getImageData: vi.fn(() => {
      ops.push("getImageData");
      return imageData;
    }),
    putImageData: vi.fn((updated: ImageData) => {
      putCalled = true;
      ops.push("putImageData");
      for (let i = 0; i < updated.data.length; i++) {
        data[i] = updated.data[i] ?? 0;
      }
    }),
  };

  const canvas = {
    width,
    height,
    getContext: vi.fn(() => ctx),
  } as unknown as HTMLCanvasElement;

  return { canvas, ctx, ops, data, wasPutCalled: () => putCalled };
}

describe("BrushMaskLayer rasterization", () => {
  it("parses hex and rgb tint strings", () => {
    expect(parseTintRgb("#3b82f6")).toEqual([59, 130, 246]);
    expect(parseTintRgb("#0f8")).toEqual([0, 255, 136]);
    expect(parseTintRgb("rgb(10, 20, 30)")).toEqual([10, 20, 30]);
  });

  it("composites baseMaskImage with paint (source-over) and erase (destination-out) strokes", () => {
    const { canvas, ops } = createMockCanvas(4, 1, [255, 255, 0, 0]);
    const fakeBase = {} as HTMLImageElement;

    rasterizeMaskCanvas({
      maskCanvas: canvas,
      canvasWidth: 4,
      canvasHeight: 1,
      baseMaskImage: fakeBase,
      strokes: [
        { id: 1, tool: "brush", points: [1, 0, 2, 0], size: 4 },
        { id: 2, tool: "eraser", points: [0, 0, 1, 0], size: 4 },
      ],
      inverted: false,
      tintColor: "#3b82f6",
    });

    expect(ops).toEqual([
      "clearRect",
      "drawImage:source-over",
      "fillRect:source-in",
      "stroke:source-over",
      "stroke:destination-out",
    ]);
  });

  it("composites baseMaskImage + strokes BEFORE inverting alpha when inverted is true", () => {
    const { canvas, ops, data, wasPutCalled } = createMockCanvas(2, 1, [255, 0]);
    const fakeBase = {} as HTMLImageElement;

    rasterizeMaskCanvas({
      maskCanvas: canvas,
      canvasWidth: 2,
      canvasHeight: 1,
      baseMaskImage: fakeBase,
      strokes: [{ id: 1, tool: "eraser", points: [0, 0, 1, 0], size: 4 }],
      inverted: true,
      tintColor: "#102030",
    });

    // Inversion happens strictly after drawImage + strokes
    expect(ops).toEqual([
      "clearRect",
      "drawImage:source-over",
      "fillRect:source-in",
      "stroke:destination-out",
      "getImageData",
      "putImageData",
    ]);
    expect(wasPutCalled()).toBe(true);
    // Pixel 0 had alpha 255 -> inverted to 0
    expect(data[3]).toBe(0);
    // Pixel 1 had alpha 0 -> inverted to 255 with tint RGB (#102030)
    expect([data[4], data[5], data[6], data[7]]).toEqual([0x10, 0x20, 0x30, 255]);
  });
});

function makeKonvaEvent(pos: { x: number; y: number }, scaleX = 1) {
  return {
    target: {
      getStage: () => ({
        getRelativePointerPosition: () => pos,
        scaleX: () => scaleX,
      }),
    },
  };
}

describe("BrushMaskLayer interaction lifecycle", () => {
  afterEach(() => {
    cleanup();
    konvaMocks.animationStarts.mockReset();
    konvaMocks.animationStops.mockReset();
    konvaMocks.hoverImageBatchDraw.mockReset();
  });

  it("gates Konva.Animation on brush strokes (eraser-only stays stopped)", () => {
    const { rerender } = render(
      <BrushMaskLayer canvasWidth={200} canvasHeight={200} enabled isErasing brushSize={12} />,
    );

    act(() => {
      konvaMocks.layerProps.onMouseDown?.(makeKonvaEvent({ x: 10, y: 10 }));
      konvaMocks.layerProps.onMouseMove?.(makeKonvaEvent({ x: 30, y: 30 }));
      konvaMocks.layerProps.onMouseUp?.(makeKonvaEvent({ x: 30, y: 30 }));
    });
    expect(konvaMocks.animationStarts).not.toHaveBeenCalled();

    rerender(
      <BrushMaskLayer
        canvasWidth={200}
        canvasHeight={200}
        enabled
        isErasing={false}
        brushSize={12}
      />,
    );
    act(() => {
      konvaMocks.layerProps.onMouseDown?.(makeKonvaEvent({ x: 10, y: 10 }));
      konvaMocks.layerProps.onMouseMove?.(makeKonvaEvent({ x: 40, y: 40 }));
      konvaMocks.layerProps.onMouseUp?.(makeKonvaEvent({ x: 40, y: 40 }));
    });
    expect(konvaMocks.animationStarts).toHaveBeenCalledTimes(1);

    // Disabling resets draft strokes and stops animation
    rerender(
      <BrushMaskLayer
        canvasWidth={200}
        canvasHeight={200}
        enabled={false}
        isErasing={false}
        brushSize={12}
      />,
    );
    expect(konvaMocks.animationStops).toHaveBeenCalledTimes(1);
  });

  it("scales tap threshold by stage.scaleX() and finalizes outside-stage mouseup", () => {
    const onPointClick = vi.fn();
    const onStrokeComplete = vi.fn();
    render(
      <BrushMaskLayer
        canvasWidth={200}
        canvasHeight={200}
        enabled
        isErasing={false}
        brushSize={12}
        onPointClick={onPointClick}
        onStrokeComplete={onStrokeComplete}
      />,
    );

    // At 0.25x zoom, 8px canvas delta is 2px screen delta (< 4px) -> treated as tap
    act(() => {
      konvaMocks.layerProps.onMouseDown?.(makeKonvaEvent({ x: 20, y: 20 }, 0.25));
      konvaMocks.layerProps.onMouseUp?.(makeKonvaEvent({ x: 28, y: 20 }, 0.25));
    });
    expect(onPointClick).toHaveBeenCalledWith({ x: 20, y: 20 });

    // Start drawing and release outside Konva stage -> window mouseup ends drawing
    onStrokeComplete.mockClear();
    act(() => {
      konvaMocks.layerProps.onMouseDown?.(makeKonvaEvent({ x: 10, y: 10 }, 1));
      konvaMocks.layerProps.onMouseMove?.(makeKonvaEvent({ x: 50, y: 50 }, 1));
      window.dispatchEvent(new MouseEvent("mouseup"));
    });
    expect(onStrokeComplete).toHaveBeenCalledTimes(1);
    expect(onStrokeComplete.mock.calls[0]?.[0]).toHaveLength(1);
  });

  it("calls layer.batchDraw when hoverPreviewRevision increments on a reused offscreen canvas", () => {
    const sharedCanvas = document.createElement("canvas");
    const { rerender } = render(
      <BrushMaskLayer
        canvasWidth={200}
        canvasHeight={200}
        enabled
        hoverPreviewCanvas={sharedCanvas}
        hoverPreviewRevision={0}
      />,
    );
    expect(konvaMocks.hoverImageBatchDraw).not.toHaveBeenCalled();

    rerender(
      <BrushMaskLayer
        canvasWidth={200}
        canvasHeight={200}
        enabled
        hoverPreviewCanvas={sharedCanvas}
        hoverPreviewRevision={1}
      />,
    );
    expect(konvaMocks.hoverImageBatchDraw).toHaveBeenCalledTimes(1);

    rerender(
      <BrushMaskLayer
        canvasWidth={200}
        canvasHeight={200}
        enabled
        hoverPreviewCanvas={sharedCanvas}
        hoverPreviewRevision={2}
      />,
    );
    expect(konvaMocks.hoverImageBatchDraw).toHaveBeenCalledTimes(2);
  });
});
