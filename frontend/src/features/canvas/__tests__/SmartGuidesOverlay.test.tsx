import { act, cleanup, render, screen } from "@testing-library/react";
import type Konva from "konva";
import { type ForwardedRef, type ReactNode, forwardRef, useEffect } from "react";
import { afterEach, describe, expect, it, vi } from "vitest";
import type { LayerNode } from "../../../api/generated/types.gen";
import { useViewportStore } from "../../../stores/useViewportStore";
import { LayerRenderer } from "../LayerRenderer";
import { SmartGuidesOverlay } from "../SmartGuidesOverlay";

const mockLineProps: Array<Record<string, unknown>> = [];
const mockNodeHandlers: Record<
  string,
  {
    onDragMove?: (e: Konva.KonvaEventObject<DragEvent>) => void;
    onDragEnd?: (e: Konva.KonvaEventObject<DragEvent>) => void;
  }
> = {};
const mockKonvaNodes: Record<string, Konva.Node> = {};

const sharedFakeLayer = {} as Konva.Layer;

function createMockKonvaNode(
  id: string,
  bounds: { x: number; y: number; width: number; height: number },
  visible = true,
) {
  let x = bounds.x;
  let y = bounds.y;
  return {
    id: () => id,
    x: (next?: number) => {
      if (typeof next === "number") x = next;
      return x;
    },
    y: (next?: number) => {
      if (typeof next === "number") y = next;
      return y;
    },
    visible: () => visible,
    getLayer: () => sharedFakeLayer,
    getClientRect: () => ({ x, y, width: bounds.width, height: bounds.height }),
    opacity: () => 1,
    isDragging: () => false,
    stopDrag: vi.fn(),
  } as unknown as Konva.Node;
}

vi.mock("konva", () => ({
  default: {},
}));

vi.mock("react-konva", () => ({
  Layer: ({ children, id }: { children?: ReactNode; id?: string }) => (
    <div data-layer-id={id}>{children}</div>
  ),
  Line: (props: Record<string, unknown>) => {
    mockLineProps.push(props);
    return (
      <div
        data-testid="smart-guide-line"
        data-listening={String(props.listening)}
        data-stroke={String(props.stroke)}
      />
    );
  },
  Transformer: () => null,
}));

vi.mock("../TextLayerNode", () => ({
  TextLayerNode: forwardRef(() => null),
}));

vi.mock("../RasterLayerNode", () => ({
  RasterLayerNode: forwardRef(
    (
      {
        layer,
        onDragMove,
        onDragEndCleanup,
        onTransformChange,
      }: {
        layer: LayerNode;
        onDragMove?: (e: Konva.KonvaEventObject<DragEvent>) => void;
        onDragEndCleanup?: () => void;
        onTransformChange?: (transform: LayerNode["transform"]) => void;
      },
      ref: ForwardedRef<Konva.Node>,
    ) => {
      const id = layer.id ?? "";
      const node = mockKonvaNodes[id];
      useEffect(() => {
        if (typeof ref === "function") ref(node ?? null);
        return () => {
          if (typeof ref === "function") ref(null);
        };
      }, [node, ref]);
      mockNodeHandlers[id] = {
        onDragMove,
        onDragEnd: (e) => {
          onDragEndCleanup?.();
          onTransformChange?.({
            ...(layer.transform ?? {}),
            x: Math.round(e.target.x()),
            y: Math.round(e.target.y()),
          });
        },
      };
      return <div data-testid={`raster-${id}`} />;
    },
  ),
}));

describe("SmartGuidesOverlay and LayerRenderer integration", () => {
  afterEach(() => {
    cleanup();
    mockLineProps.length = 0;
    for (const key of Object.keys(mockNodeHandlers)) delete mockNodeHandlers[key];
    for (const key of Object.keys(mockKonvaNodes)) delete mockKonvaNodes[key];
    useViewportStore.setState({ zoom: 1, isSpacePressed: false, selectedLayerId: null });
  });

  it("renders non-interactive guide lines using solid center and dashed sibling/edge styles", () => {
    render(
      <SmartGuidesOverlay
        zoom={2}
        guides={[
          { orientation: "vertical", position: 500, start: 0, end: 600, kind: "artboard-center" },
          { orientation: "horizontal", position: 200, start: 0, end: 800, kind: "sibling" },
        ]}
      />,
    );

    const lines = screen.getAllByTestId("smart-guide-line");
    expect(lines).toHaveLength(2);
    expect(lines[0]?.getAttribute("data-listening")).toBe("false");
    expect(mockLineProps[0]?.strokeWidth).toBe(0.5);
    expect(mockLineProps[0]?.dash).toBeUndefined();
    expect(mockLineProps[1]?.dash).toEqual([3, 2]);
  });

  it("snaps on dragMove, bypasses with Alt, ignores hidden siblings, and commits once on dragEnd", () => {
    const onUpdateLayerTransform = vi.fn();
    mockKonvaNodes["layer-drag"] = createMockKonvaNode(
      "layer-drag",
      { x: 197, y: 100, width: 100, height: 100 },
      true,
    );
    mockKonvaNodes["layer-hidden"] = createMockKonvaNode(
      "layer-hidden",
      { x: 200, y: 100, width: 100, height: 100 },
      false,
    );
    mockKonvaNodes["layer-visible"] = createMockKonvaNode(
      "layer-visible",
      { x: 300, y: 200, width: 100, height: 100 },
      true,
    );

    const layers: LayerNode[] = [
      {
        id: "layer-drag",
        name: "Dragged",
        kind: "raster",
        visible: true,
        locked: false,
        transform: { x: 197, y: 100, scale_x: 1, scale_y: 1, rotation: 0 },
      },
      {
        id: "layer-hidden",
        name: "Hidden Sibling",
        kind: "raster",
        visible: false,
        locked: false,
        transform: { x: 200, y: 100, scale_x: 1, scale_y: 1, rotation: 0 },
      },
      {
        id: "layer-visible",
        name: "Visible Sibling",
        kind: "raster",
        visible: true,
        locked: false,
        transform: { x: 300, y: 200, scale_x: 1, scale_y: 1, rotation: 0 },
      },
    ];

    render(
      <LayerRenderer
        layers={layers}
        canvasWidth={1000}
        canvasHeight={800}
        onUpdateLayerTransform={onUpdateLayerTransform}
      />,
    );

    const dragNode = mockKonvaNodes["layer-drag"];

    // 1. Visible sibling snap (right edge 297 -> 300, dx=+3)
    act(() => {
      mockNodeHandlers["layer-drag"].onDragMove?.({
        target: dragNode,
        evt: { altKey: false } as DragEvent,
      } as Konva.KonvaEventObject<DragEvent>);
    });
    expect(dragNode.x()).toBe(200);
    expect(onUpdateLayerTransform).not.toHaveBeenCalled();

    // 2. Hidden sibling at x=200 must NOT attract dragged layer center (197)
    dragNode.x(147);
    act(() => {
      mockNodeHandlers["layer-drag"].onDragMove?.({
        target: dragNode,
        evt: { altKey: false } as DragEvent,
      } as Konva.KonvaEventObject<DragEvent>);
    });
    expect(dragNode.x()).toBe(147);

    // 3. Alt bypass near artboard center (x=448 -> center 498, 2px from 500)
    dragNode.x(448);
    act(() => {
      mockNodeHandlers["layer-drag"].onDragMove?.({
        target: dragNode,
        evt: { altKey: true } as DragEvent,
      } as Konva.KonvaEventObject<DragEvent>);
    });
    expect(dragNode.x()).toBe(448);
    expect(screen.queryByTestId("smart-guide-line")).toBeNull();

    // 4. Release without Alt near artboard center -> snaps to 450, commits exactly once on dragEnd
    act(() => {
      mockNodeHandlers["layer-drag"].onDragMove?.({
        target: dragNode,
        evt: { altKey: false } as DragEvent,
      } as Konva.KonvaEventObject<DragEvent>);
    });
    expect(dragNode.x()).toBe(450);

    act(() => {
      mockNodeHandlers["layer-drag"].onDragEnd?.({
        target: dragNode,
        evt: {} as DragEvent,
      } as Konva.KonvaEventObject<DragEvent>);
    });
    expect(onUpdateLayerTransform).toHaveBeenCalledTimes(1);
    expect(onUpdateLayerTransform).toHaveBeenCalledWith(
      "layer-drag",
      expect.objectContaining({ x: 450, y: 100 }),
    );
    expect(screen.queryByTestId("smart-guide-line")).toBeNull();
  });

  it("disables Smart Guides when interactive is false", () => {
    mockKonvaNodes["layer-1"] = createMockKonvaNode(
      "layer-1",
      { x: 448, y: 100, width: 100, height: 100 },
      true,
    );
    const layers: LayerNode[] = [
      { id: "layer-1", name: "Layer 1", kind: "raster", visible: true, locked: false },
    ];

    render(
      <LayerRenderer layers={layers} canvasWidth={1000} canvasHeight={800} interactive={false} />,
    );
    expect(mockNodeHandlers["layer-1"].onDragMove).toBeUndefined();
    expect(screen.queryByTestId("smart-guide-line")).toBeNull();
  });
});
