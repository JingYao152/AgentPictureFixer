import { create } from "zustand";

export type CanvasTool = "select" | "hand" | "crop" | "text" | "eyedropper" | "brush";

export type BrushMode = "paint" | "erase";

export interface ViewportState {
  zoom: number;
  pan: { x: number; y: number };
  activeTool: CanvasTool;
  selectedLayerId: string | null;
  isComparing: boolean;
  isSplitView: boolean;
  splitRatio: number;
  isSpacePressed: boolean;
  brushSize: number;
  brushMode: BrushMode;
  workspaceSize: { width: number; height: number } | null;
  setWorkspaceSize: (width: number, height: number) => void;

  setZoom: (zoom: number | ((prev: number) => number)) => void;
  zoomIn: () => void;
  zoomOut: () => void;
  zoomTo: (targetZoom: number) => void;
  zoomToFit: (
    canvasWidth: number,
    canvasHeight: number,
    containerWidth: number,
    containerHeight: number,
  ) => void;
  setPan: (
    pan: { x: number; y: number } | ((prev: { x: number; y: number }) => { x: number; y: number }),
  ) => void;
  setViewport: (zoom: number, pan: { x: number; y: number }) => void;
  setActiveTool: (tool: CanvasTool) => void;
  setSelectedLayerId: (id: string | null) => void;
  setIsComparing: (isComparing: boolean) => void;
  setIsSplitView: (isSplitView: boolean) => void;
  setSplitRatio: (ratio: number) => void;
  setIsSpacePressed: (isPressed: boolean) => void;
  setBrushSize: (size: number) => void;
  setBrushMode: (mode: BrushMode) => void;
}

export const MIN_ZOOM = 0.1;
export const MAX_ZOOM = 32.0;

export const useViewportStore = create<ViewportState>((set) => ({
  zoom: 1.0,
  pan: { x: 0, y: 0 },
  activeTool: "hand",
  selectedLayerId: null,
  isComparing: false,
  isSplitView: false,
  splitRatio: 0.5,
  isSpacePressed: false,
  brushSize: 28,
  brushMode: "paint",
  workspaceSize: null,
  setWorkspaceSize: (width, height) => set({ workspaceSize: { width, height } }),

  setZoom: (zoomOrUpdater) =>
    set((state) => {
      const targetZoom =
        typeof zoomOrUpdater === "function" ? zoomOrUpdater(state.zoom) : zoomOrUpdater;
      return {
        zoom: Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(targetZoom.toFixed(4)))),
      };
    }),

  zoomIn: () =>
    set((state) => ({
      zoom: Math.min(MAX_ZOOM, Number((state.zoom * 1.25).toFixed(4))),
    })),

  zoomOut: () =>
    set((state) => ({
      zoom: Math.max(MIN_ZOOM, Number((state.zoom / 1.25).toFixed(4))),
    })),

  zoomTo: (targetZoom) =>
    set({
      zoom: Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(targetZoom.toFixed(4)))),
    }),

  zoomToFit: (canvasWidth, canvasHeight, containerWidth, containerHeight) => {
    const { workspaceSize, isSplitView } = useViewportStore.getState();
    const width = workspaceSize?.width ?? containerWidth;
    const height = workspaceSize?.height ?? containerHeight;
    if (canvasWidth <= 0 || canvasHeight <= 0 || width <= 0 || height <= 0) {
      return;
    }
    // Safe-area insets reserve space for floating glass islands on full-bleed canvas
    const inset = isSplitView
      ? { top: 72, right: 16, bottom: 84, left: 16 }
      : width <= 600
        ? { top: 126, right: 12, bottom: 140, left: 12 }
        : width <= 900
          ? { top: 72, right: 16, bottom: 126, left: 80 }
          : { top: 72, right: 304, bottom: 126, left: 80 };
    const padding = 16;
    const availableWidth = Math.max(1, width - inset.left - inset.right - padding * 2);
    const availableHeight = Math.max(1, height - inset.top - inset.bottom - padding * 2);
    const scaleX = availableWidth / canvasWidth;
    const scaleY = availableHeight / canvasHeight;
    const fitZoom = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Math.min(scaleX, scaleY)));

    const centeredPanX =
      inset.left + (width - inset.left - inset.right - canvasWidth * fitZoom) / 2;
    const centeredPanY =
      inset.top + (height - inset.top - inset.bottom - canvasHeight * fitZoom) / 2;

    set({
      zoom: Number(fitZoom.toFixed(4)),
      pan: { x: Math.round(centeredPanX), y: Math.round(centeredPanY) },
    });
  },

  setPan: (panOrUpdater) =>
    set((state) => {
      const nextPan = typeof panOrUpdater === "function" ? panOrUpdater(state.pan) : panOrUpdater;
      return { pan: nextPan };
    }),

  setViewport: (zoom, pan) =>
    set({
      zoom: Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, Number(zoom.toFixed(4)))),
      pan,
    }),

  setActiveTool: (activeTool) => set({ activeTool }),
  setSelectedLayerId: (selectedLayerId) => set({ selectedLayerId }),
  setIsComparing: (isComparing) => set({ isComparing }),
  setIsSplitView: (isSplitView) => set({ isSplitView }),
  setSplitRatio: (ratio) => set({ splitRatio: Math.max(0.05, Math.min(0.95, ratio)) }),
  setIsSpacePressed: (isSpacePressed) => set({ isSpacePressed }),
  setBrushSize: (brushSize) => set({ brushSize: Math.max(1, Math.min(100, brushSize)) }),
  setBrushMode: (brushMode) => set({ brushMode }),
}));
