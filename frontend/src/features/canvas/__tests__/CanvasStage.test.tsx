import { act, cleanup, fireEvent, render, screen } from "@testing-library/react";
import type Konva from "konva";
import { type ForwardedRef, type ReactNode, forwardRef, useImperativeHandle } from "react";
import { afterEach, beforeAll, describe, expect, it, vi } from "vitest";
import i18n from "../../../i18n";
import { MAX_ZOOM, MIN_ZOOM, useViewportStore } from "../../../stores/useViewportStore";
import { CanvasStage } from "../CanvasStage";

let mockStageWheelHandler: ((e: Konva.KonvaEventObject<WheelEvent>) => void) | undefined;
let mockStagePointer = { x: 400, y: 300 };
let mockStagePos = { x: 100, y: 50 };

vi.mock("react-konva", () => ({
  Stage: forwardRef(
    (
      {
        children,
        draggable,
        onWheel,
      }: {
        children?: ReactNode;
        draggable?: boolean;
        onWheel?: (e: Konva.KonvaEventObject<WheelEvent>) => void;
      },
      ref: ForwardedRef<unknown>,
    ) => {
      mockStageWheelHandler = onWheel;
      useImperativeHandle(ref, () => ({
        x: () => mockStagePos.x,
        y: () => mockStagePos.y,
        getPointerPosition: () => mockStagePointer,
        getRelativePointerPosition: () => mockStagePointer,
      }));
      return (
        <div data-testid="mock-stage" data-draggable={String(Boolean(draggable))}>
          {children}
        </div>
      );
    },
  ),
  Layer: ({ children, id }: { children?: ReactNode; id?: string }) => (
    <div data-layer-id={id}>{children}</div>
  ),
  Group: ({ children }: { children?: ReactNode }) => <div>{children}</div>,
  Rect: ({ name }: { name?: string }) => <div data-rect-name={name} />,
}));

describe("CanvasStage infinite canvas and AI shimmer", () => {
  beforeAll(() => {
    if (typeof globalThis.ResizeObserver === "undefined") {
      globalThis.ResizeObserver = class {
        observe() {}
        unobserve() {}
        disconnect() {}
      };
    }
  });

  afterEach(() => {
    useViewportStore.setState({
      activeTool: "hand",
      isSpacePressed: false,
      zoom: 1,
      pan: { x: 0, y: 0 },
    });
    mockStageWheelHandler = undefined;
    mockStagePointer = { x: 400, y: 300 };
    mockStagePos = { x: 100, y: 50 };
    cleanup();
  });

  it("renders a pointer-events-none shimmer overlay while an AI task is processing", () => {
    const { rerender } = render(
      <CanvasStage canvasWidth={800} canvasHeight={600} isAiProcessing />,
    );

    const shimmer = screen.getByTestId("canvas-ai-shimmer");
    expect(shimmer.className).toContain("pointer-events-none");
    expect(shimmer.getAttribute("aria-label")).toBe(i18n.t("canvas.aiProcessing"));

    rerender(<CanvasStage canvasWidth={800} canvasHeight={600} isAiProcessing={false} />);
    expect(screen.queryByTestId("canvas-ai-shimmer")).toBeNull();
  });

  it("renders a viewport-clamped non-blocking AI status HUD for queued and running tasks", () => {
    useViewportStore.setState({
      zoom: 1,
      pan: { x: -2000, y: -1000 },
    });

    const { rerender } = render(
      <CanvasStage
        canvasWidth={800}
        canvasHeight={600}
        isAiProcessing
        aiProcessingMeta={{
          toolName: "remove_background",
          status: "queued",
          progress: 0,
          scope: "selection",
        }}
      />,
    );

    const hud = screen.getByTestId("canvas-ai-status-hud");
    expect(hud.className).toContain("pointer-events-none");
    expect(hud.tagName).toBe("OUTPUT");
    expect(hud.getAttribute("aria-live")).toBe("polite");
    expect(hud.textContent).toContain(i18n.t("planReview.toolTitles.remove_background"));
    expect(hud.textContent).toContain(i18n.t("canvas.aiHud.queued"));
    expect(hud.textContent).toContain(i18n.t("canvas.aiHud.scope.selection"));
    // Clamped inside visible viewport despite far-negative pan
    const transform = hud.parentElement?.style.transform ?? "";
    const match = transform.match(/translate3d\(([-\d.]+)px,\s*([-\d.]+)px,\s*0\)/);
    expect(match).not.toBeNull();
    expect(Number.parseFloat(match?.[1] ?? "NaN")).toBeGreaterThan(0);
    expect(Number.parseFloat(match?.[2] ?? "NaN")).toBeGreaterThanOrEqual(12);

    rerender(
      <CanvasStage
        canvasWidth={800}
        canvasHeight={600}
        isAiProcessing
        aiProcessingMeta={{
          toolName: "remove_background",
          status: "running",
          progress: 45,
          scope: "canvas",
        }}
      />,
    );

    const runningHud = screen.getByTestId("canvas-ai-status-hud");
    expect(runningHud.textContent).toContain("45%");
    expect(runningHud.textContent).toContain(i18n.t("canvas.aiHud.scope.canvas"));

    rerender(
      <CanvasStage
        canvasWidth={800}
        canvasHeight={600}
        isAiProcessing={false}
        aiProcessingMeta={null}
      />,
    );
    expect(screen.queryByTestId("canvas-ai-status-hud")).toBeNull();
    expect(screen.queryByTestId("canvas-ai-shimmer")).toBeNull();
  });

  it("hides the artboard frame and enables stage panning in default hand mode", () => {
    const { container } = render(<CanvasStage canvasWidth={800} canvasHeight={600} />);

    expect(useViewportStore.getState().activeTool).toBe("hand");
    expect(screen.getByTestId("mock-stage").getAttribute("data-draggable")).toBe("true");
    expect(container.querySelector('[data-layer-id="artboard-background"]')).toBeNull();
  });

  it("shows the artboard boundary only when the crop tool is active", () => {
    useViewportStore.setState({ activeTool: "crop" });
    const { container } = render(<CanvasStage canvasWidth={800} canvasHeight={600} />);

    expect(screen.getByTestId("mock-stage").getAttribute("data-draggable")).toBe("false");
    expect(container.querySelector('[data-layer-id="artboard-background"]')).not.toBeNull();
  });

  it("tracks zoom-scaled brush cursor diameter and SAM pending point feedback", () => {
    useViewportStore.setState({
      activeTool: "brush",
      brushSize: 40,
      zoom: 1.5,
      pan: { x: 10, y: 20 },
    });

    const { container } = render(
      <CanvasStage canvasWidth={800} canvasHeight={600} pendingSegmentPoint={{ x: 100, y: 80 }} />,
    );

    const stageContainer = container.querySelector(".studio-canvas") as HTMLElement;
    stageContainer.getBoundingClientRect = () =>
      ({ left: 0, top: 0, width: 800, height: 600, right: 800, bottom: 600 }) as DOMRect;

    fireEvent.pointerMove(stageContainer, { clientX: 120, clientY: 160 });

    const ring = screen.getByTestId("brush-cursor-ring");
    expect(ring.className).toContain("pointer-events-none");
    expect(ring.style.width).toBe("60px");
    expect(ring.style.height).toBe("60px");
    expect(ring.style.transform).toContain("translate3d(120px, 160px, 0)");

    const pending = screen.getByTestId("segment-point-pending");
    expect(pending.textContent).toContain(i18n.t("selection.segmenting"));
    expect(pending.style.left).toBe("160px");
    expect(pending.style.top).toBe("140px");
  });

  it("forwards dropped image files via onDropImage", () => {
    const onDropImage = vi.fn();
    const { container } = render(
      <CanvasStage canvasWidth={800} canvasHeight={600} onDropImage={onDropImage} />,
    );
    const stageContainer = container.querySelector(".studio-canvas") as HTMLElement;
    const file = new File(["img"], "drop.png", { type: "image/png" });

    fireEvent.drop(stageContainer, { dataTransfer: { files: [file], types: ["Files"] } });
    expect(onDropImage).toHaveBeenCalledWith(file);
  });

  it("guards Spacebar pan against editable elements, IME, and open modal dialogs, and resets on blur/visibilitychange", () => {
    render(
      <div>
        <CanvasStage canvasWidth={800} canvasHeight={600} />
        <input data-testid="space-input" />
        <textarea data-testid="space-textarea" />
        <select data-testid="space-select">
          <option value="a">A</option>
        </select>
        <div data-testid="space-editable" contentEditable suppressContentEditableWarning />
      </div>,
    );

    // Editable targets must not trigger Spacebar pan
    for (const testId of ["space-input", "space-textarea", "space-select", "space-editable"]) {
      fireEvent.keyDown(screen.getByTestId(testId), { code: "Space", key: " " });
      expect(useViewportStore.getState().isSpacePressed).toBe(false);
    }

    // IME composition must not trigger Spacebar pan
    fireEvent.keyDown(window, { code: "Space", key: " ", isComposing: true });
    expect(useViewportStore.getState().isSpacePressed).toBe(false);
    fireEvent.keyDown(window, { code: "Space", key: " ", keyCode: 229 });
    expect(useViewportStore.getState().isSpacePressed).toBe(false);

    // Open modal dialog must block Spacebar pan
    const dialog = document.createElement("div");
    dialog.setAttribute("role", "dialog");
    document.body.appendChild(dialog);
    fireEvent.keyDown(window, { code: "Space", key: " " });
    expect(useViewportStore.getState().isSpacePressed).toBe(false);
    dialog.remove();

    // Normal Spacebar press activates pan and window blur resets it
    fireEvent.keyDown(window, { code: "Space", key: " " });
    expect(useViewportStore.getState().isSpacePressed).toBe(true);
    fireEvent.blur(window);
    expect(useViewportStore.getState().isSpacePressed).toBe(false);

    // visibilitychange (hidden) also resets stuck Spacebar state
    fireEvent.keyDown(window, { code: "Space", key: " " });
    expect(useViewportStore.getState().isSpacePressed).toBe(true);
    Object.defineProperty(document, "hidden", { value: true, configurable: true });
    document.dispatchEvent(new Event("visibilitychange"));
    expect(useViewportStore.getState().isSpacePressed).toBe(false);
    Object.defineProperty(document, "hidden", { value: false, configurable: true });
  });

  it("applies smooth cursor-anchored exponential wheel zoom with clamping and modal guards", () => {
    useViewportStore.setState({ zoom: 1, pan: { x: 100, y: 50 } });
    render(<CanvasStage canvasWidth={800} canvasHeight={600} />);
    expect(mockStageWheelHandler).toBeDefined();

    // deltaY === 0 is a no-op
    const preventDefaultZero = vi.fn();
    mockStageWheelHandler?.({
      evt: {
        deltaY: 0,
        ctrlKey: false,
        preventDefault: preventDefaultZero,
      } as unknown as WheelEvent,
    } as Konva.KonvaEventObject<WheelEvent>);
    expect(preventDefaultZero).not.toHaveBeenCalled();
    expect(useViewportStore.getState().zoom).toBe(1);

    // Open aria-modal dialog ignores wheel zoom
    const modal = document.createElement("div");
    modal.setAttribute("role", "dialog");
    modal.setAttribute("aria-modal", "true");
    document.body.appendChild(modal);
    const preventDefaultModal = vi.fn();
    mockStageWheelHandler?.({
      evt: {
        deltaY: -40,
        ctrlKey: false,
        preventDefault: preventDefaultModal,
      } as unknown as WheelEvent,
    } as Konva.KonvaEventObject<WheelEvent>);
    expect(preventDefaultModal).not.toHaveBeenCalled();
    expect(useViewportStore.getState().zoom).toBe(1);
    modal.remove();

    // Smooth exponential zoom in anchored at pointer (400, 300)
    const preventDefaultZoom = vi.fn();
    mockStageWheelHandler?.({
      evt: {
        deltaY: -50,
        ctrlKey: true,
        preventDefault: preventDefaultZoom,
      } as unknown as WheelEvent,
    } as Konva.KonvaEventObject<WheelEvent>);
    expect(preventDefaultZoom).toHaveBeenCalledTimes(1);
    const expectedZoom = Number(Math.exp(50 * 0.008).toFixed(4));
    expect(useViewportStore.getState().zoom).toBe(expectedZoom);
    expect(useViewportStore.getState().pan).toEqual({
      x: Number((400 - ((400 - 100) / 1) * expectedZoom).toFixed(2)),
      y: Number((300 - ((300 - 50) / 1) * expectedZoom).toFixed(2)),
    });

    // Extreme deltaY is clamped to [-120, 120] and total zoom respects [MIN_ZOOM, MAX_ZOOM]
    act(() => {
      useViewportStore.setState({ zoom: MAX_ZOOM });
    });
    mockStageWheelHandler?.({
      evt: { deltaY: -9999, ctrlKey: true, preventDefault: vi.fn() } as unknown as WheelEvent,
    } as Konva.KonvaEventObject<WheelEvent>);
    expect(useViewportStore.getState().zoom).toBe(MAX_ZOOM);

    act(() => {
      useViewportStore.setState({ zoom: MIN_ZOOM });
    });
    mockStageWheelHandler?.({
      evt: { deltaY: 9999, ctrlKey: true, preventDefault: vi.fn() } as unknown as WheelEvent,
    } as Konva.KonvaEventObject<WheelEvent>);
    expect(useViewportStore.getState().zoom).toBe(MIN_ZOOM);
  });

  it("blocks crop Escape/Enter shortcuts while a modal dialog is open", () => {
    const onCropCommit = vi.fn();
    useViewportStore.setState({ activeTool: "crop" });
    render(<CanvasStage canvasWidth={800} canvasHeight={600} onCropCommit={onCropCommit} />);

    const dialog = document.createElement("dialog");
    dialog.setAttribute("open", "");
    document.body.appendChild(dialog);

    fireEvent.keyDown(window, { key: "Escape" });
    expect(useViewportStore.getState().activeTool).toBe("crop");

    fireEvent.keyDown(window, { key: "Enter" });
    expect(onCropCommit).not.toHaveBeenCalled();

    dialog.remove();
  });

  it("updates brush cursor ring via DOM translate3d without React re-renders", () => {
    useViewportStore.setState({ activeTool: "brush", brushSize: 40, zoom: 1 });
    const { container } = render(<CanvasStage canvasWidth={800} canvasHeight={600} />);

    const ring = container.querySelector('[data-testid="brush-cursor-ring"]') as HTMLDivElement;
    expect(ring).toBeTruthy();
    expect(ring.style.opacity).toBe("0");

    const stageWrapper = container.firstElementChild as HTMLDivElement;
    vi.spyOn(stageWrapper, "getBoundingClientRect").mockReturnValue({
      left: 10,
      top: 20,
      right: 810,
      bottom: 620,
      width: 800,
      height: 600,
      x: 10,
      y: 20,
      toJSON: () => ({}),
    });

    fireEvent.pointerMove(stageWrapper, { clientX: 110, clientY: 220 });
    expect(ring.style.opacity).toBe("1");
    expect(ring.style.transform).toContain("translate3d(100px, 200px, 0)");

    fireEvent.pointerLeave(stageWrapper);
    expect(ring.style.opacity).toBe("0");
  });
});
