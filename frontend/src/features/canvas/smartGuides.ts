export interface BoundsRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface SiblingBounds extends BoundsRect {
  id: string;
}

export type SnapGuideKind = "artboard-center" | "artboard-edge" | "sibling";

export interface SnapGuideLine {
  orientation: "vertical" | "horizontal";
  kind: SnapGuideKind;
  /** Guide coordinate in canvas space (x for vertical, y for horizontal). */
  position: number;
  /** Span start in canvas space (y1 for vertical, x1 for horizontal). */
  start: number;
  /** Span end in canvas space (y2 for vertical, x2 for horizontal). */
  end: number;
}

export interface ComputeSmartGuidesInput {
  draggedBounds: BoundsRect;
  canvasWidth: number;
  canvasHeight: number;
  siblingBounds: readonly SiblingBounds[];
  zoom: number;
  thresholdPx?: number;
}

export interface SmartGuidesResult {
  dx: number;
  dy: number;
  guides: SnapGuideLine[];
}

interface AxisTarget {
  position: number;
  spanStart: number;
  spanEnd: number;
  kind: SnapGuideKind;
}

export interface PrebuiltSmartGuideTargets {
  vertical: readonly AxisTarget[];
  horizontal: readonly AxisTarget[];
}

const MATCH_EPSILON = 1e-3;

function findBestAxisSnap(
  draggedEdges: readonly number[],
  targets: readonly AxisTarget[],
  threshold: number,
): { delta: number; snapped: boolean } {
  let bestDelta = 0;
  let bestDist = Number.POSITIVE_INFINITY;

  for (let i = 0; i < draggedEdges.length; i++) {
    const edge = draggedEdges[i];
    for (let j = 0; j < targets.length; j++) {
      const diff = targets[j].position - edge;
      const dist = Math.abs(diff);
      if (dist <= threshold && dist < bestDist) {
        bestDist = dist;
        bestDelta = diff;
      }
    }
  }

  return {
    delta: bestDist <= threshold ? bestDelta : 0,
    snapped: bestDist <= threshold,
  };
}

function appendMatchedGuides(
  out: SnapGuideLine[],
  orientation: "vertical" | "horizontal",
  snappedEdge0: number,
  snappedEdge1: number,
  snappedEdge2: number,
  draggedSpanStart: number,
  draggedSpanEnd: number,
  targets: readonly AxisTarget[],
): void {
  const startLen = out.length;

  for (let i = 0; i < targets.length; i++) {
    const target = targets[i];
    const matches =
      Math.abs(target.position - snappedEdge0) <= MATCH_EPSILON ||
      Math.abs(target.position - snappedEdge1) <= MATCH_EPSILON ||
      Math.abs(target.position - snappedEdge2) <= MATCH_EPSILON;
    if (!matches) continue;

    const spanStart = Math.min(draggedSpanStart, target.spanStart);
    const spanEnd = Math.max(draggedSpanEnd, target.spanEnd);

    let merged = false;
    for (let k = startLen; k < out.length; k++) {
      const existing = out[k];
      if (Math.abs(existing.position - target.position) <= MATCH_EPSILON) {
        existing.start = Math.min(existing.start, spanStart);
        existing.end = Math.max(existing.end, spanEnd);
        if (target.kind === "artboard-center") {
          existing.kind = "artboard-center";
        }
        merged = true;
        break;
      }
    }

    if (!merged) {
      out.push({
        orientation,
        kind: target.kind,
        position: target.position,
        start: spanStart,
        end: spanEnd,
      });
    }
  }
}

/** Pre-build static artboard + visible sibling snap targets once per drag start. */
export function buildSmartGuideTargets(
  canvasWidth: number,
  canvasHeight: number,
  siblingBounds: readonly SiblingBounds[],
): PrebuiltSmartGuideTargets {
  const vertical: AxisTarget[] = [
    { position: 0, spanStart: 0, spanEnd: canvasHeight, kind: "artboard-edge" },
    { position: canvasWidth / 2, spanStart: 0, spanEnd: canvasHeight, kind: "artboard-center" },
    { position: canvasWidth, spanStart: 0, spanEnd: canvasHeight, kind: "artboard-edge" },
  ];

  const horizontal: AxisTarget[] = [
    { position: 0, spanStart: 0, spanEnd: canvasWidth, kind: "artboard-edge" },
    { position: canvasHeight / 2, spanStart: 0, spanEnd: canvasWidth, kind: "artboard-center" },
    { position: canvasHeight, spanStart: 0, spanEnd: canvasWidth, kind: "artboard-edge" },
  ];

  for (let i = 0; i < siblingBounds.length; i++) {
    const sibling = siblingBounds[i];
    const sLeft = sibling.x;
    const sRight = sibling.x + sibling.width;
    const sCenterX = sibling.x + sibling.width / 2;
    const sTop = sibling.y;
    const sBottom = sibling.y + sibling.height;
    const sCenterY = sibling.y + sibling.height / 2;

    vertical.push(
      { position: sLeft, spanStart: sTop, spanEnd: sBottom, kind: "sibling" },
      { position: sCenterX, spanStart: sTop, spanEnd: sBottom, kind: "sibling" },
      { position: sRight, spanStart: sTop, spanEnd: sBottom, kind: "sibling" },
    );
    horizontal.push(
      { position: sTop, spanStart: sLeft, spanEnd: sRight, kind: "sibling" },
      { position: sCenterY, spanStart: sLeft, spanEnd: sRight, kind: "sibling" },
      { position: sBottom, spanStart: sLeft, spanEnd: sRight, kind: "sibling" },
    );
  }

  return { vertical, horizontal };
}

/** Hot-path snap calculation against pre-built targets (avoids O(N) object allocation per frame). */
export function computeSmartGuidesFromTargets(
  draggedBounds: BoundsRect,
  targets: PrebuiltSmartGuideTargets,
  zoom: number,
  thresholdPx = 6,
): SmartGuidesResult {
  const threshold = thresholdPx / Math.max(zoom, 0.1);

  const draggedXEdges = [
    draggedBounds.x,
    draggedBounds.x + draggedBounds.width / 2,
    draggedBounds.x + draggedBounds.width,
  ];
  const draggedYEdges = [
    draggedBounds.y,
    draggedBounds.y + draggedBounds.height / 2,
    draggedBounds.y + draggedBounds.height,
  ];

  const snapX = findBestAxisSnap(draggedXEdges, targets.vertical, threshold);
  const snapY = findBestAxisSnap(draggedYEdges, targets.horizontal, threshold);

  const snappedX = draggedBounds.x + snapX.delta;
  const snappedY = draggedBounds.y + snapY.delta;

  const guides: SnapGuideLine[] = [];

  if (snapX.snapped) {
    appendMatchedGuides(
      guides,
      "vertical",
      snappedX,
      snappedX + draggedBounds.width / 2,
      snappedX + draggedBounds.width,
      snappedY,
      snappedY + draggedBounds.height,
      targets.vertical,
    );
  }

  if (snapY.snapped) {
    appendMatchedGuides(
      guides,
      "horizontal",
      snappedY,
      snappedY + draggedBounds.height / 2,
      snappedY + draggedBounds.height,
      snappedX,
      snappedX + draggedBounds.width,
      targets.horizontal,
    );
  }

  return {
    dx: snapX.delta,
    dy: snapY.delta,
    guides,
  };
}

/**
 * Pure geometry helper computing alignment snap deltas (`dx`, `dy`) and visual guide
 * line segments against artboard bounds/center and visible sibling layers within a
 * zoom-compensated screen threshold (`thresholdPx / Math.max(zoom, 0.1)`).
 */
export function computeSmartGuides({
  draggedBounds,
  canvasWidth,
  canvasHeight,
  siblingBounds,
  zoom,
  thresholdPx = 6,
}: ComputeSmartGuidesInput): SmartGuidesResult {
  const targets = buildSmartGuideTargets(canvasWidth, canvasHeight, siblingBounds);
  return computeSmartGuidesFromTargets(draggedBounds, targets, zoom, thresholdPx);
}

/** Value equality check to skip redundant overlay updates when active guides have not changed. */
export function areSmartGuidesEqual(
  a: readonly SnapGuideLine[],
  b: readonly SnapGuideLine[],
): boolean {
  if (a === b) return true;
  if (a.length !== b.length) return false;
  for (let i = 0; i < a.length; i++) {
    const ga = a[i];
    const gb = b[i];
    if (
      ga.orientation !== gb.orientation ||
      ga.kind !== gb.kind ||
      Math.abs(ga.position - gb.position) > MATCH_EPSILON ||
      Math.abs(ga.start - gb.start) > MATCH_EPSILON ||
      Math.abs(ga.end - gb.end) > MATCH_EPSILON
    ) {
      return false;
    }
  }
  return true;
}
