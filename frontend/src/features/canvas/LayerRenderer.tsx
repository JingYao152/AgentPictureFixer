import type Konva from "konva";
import React, { useCallback, useEffect, useMemo, useRef } from "react";
import { Layer } from "react-konva";
import type { AssetMetadata, LayerNode, Transform2D } from "../../api/generated/types.gen";
import { useViewportStore } from "../../stores/useViewportStore";
import { LayerTransformer } from "./LayerTransformer";
import { RasterLayerNode } from "./RasterLayerNode";
import { SmartGuidesOverlay, type SmartGuidesOverlayHandle } from "./SmartGuidesOverlay";
import { TextLayerNode } from "./TextLayerNode";
import {
  type BoundsRect,
  type PrebuiltSmartGuideTargets,
  type SiblingBounds,
  buildSmartGuideTargets,
  computeSmartGuidesFromTargets,
} from "./smartGuides";

export interface LayerRendererProps {
  layers: LayerNode[];
  canvasWidth?: number;
  canvasHeight?: number;
  assetUrlMap?: Record<string, string>;
  assetMetadataMap?: Record<string, AssetMetadata>;
  editingLayerId?: string | null;
  clipRect?: { x: number; y: number; width: number; height: number } | null;
  interactive?: boolean;
  onUpdateLayerTransform?: (layerId: string, transform: Transform2D) => void;
  onEditTextLayer?: (layerId: string) => void;
}

interface ActiveDragSession {
  layerId: string;
  node: Konva.Node;
  konvaLayer: Konva.Layer;
  targets: PrebuiltSmartGuideTargets;
  startNodeX: number;
  startNodeY: number;
  startBounds: BoundsRect;
  committedX: number;
  committedY: number;
}

export function LayerRenderer({
  layers,
  canvasWidth = 1080,
  canvasHeight = 1080,
  assetUrlMap = {},
  assetMetadataMap = {},
  editingLayerId = null,
  clipRect = null,
  interactive = true,
  onUpdateLayerTransform,
  onEditTextLayer,
}: LayerRendererProps) {
  const selectedLayerId = useViewportStore((state) => state.selectedLayerId);
  const setSelectedLayerId = useViewportStore((state) => state.setSelectedLayerId);
  const activeTool = useViewportStore((state) => state.activeTool);
  const isSpacePressed = useViewportStore((state) => state.isSpacePressed);

  // Sort layers from lowest z_index to highest z_index for rendering order
  const sortedLayers = useMemo(() => {
    return [...layers].sort((a, b) => (a.z_index ?? 0) - (b.z_index ?? 0));
  }, [layers]);

  // Track node refs for transformer attachment and Smart Guides sibling bounds
  const [selectedNode, setSelectedNode] = React.useState<Konva.Node | null>(null);
  const nodeRefsMap = useRef<Map<string, Konva.Node>>(new Map());
  const refCallbacksMap = useRef<Map<string, (node: Konva.Node | null) => void>>(new Map());
  const guidesOverlayRef = useRef<SmartGuidesOverlayHandle>(null);
  const dragSessionRef = useRef<ActiveDragSession | null>(null);

  const selectedLayerIdRef = useRef(selectedLayerId);
  selectedLayerIdRef.current = selectedLayerId;
  const interactiveRef = useRef(interactive);
  interactiveRef.current = interactive;

  const getStableNodeRef = useCallback((layerId: string | undefined) => {
    if (!layerId) return undefined;
    let cb = refCallbacksMap.current.get(layerId);
    if (!cb) {
      cb = (node: Konva.Node | null) => {
        if (node) {
          nodeRefsMap.current.set(layerId, node);
          if (interactiveRef.current && selectedLayerIdRef.current === layerId) {
            setSelectedNode(node);
          }
        } else {
          nodeRefsMap.current.delete(layerId);
          setSelectedNode((prev) => (prev && prev.id() === layerId ? null : prev));
        }
      };
      refCallbacksMap.current.set(layerId, cb);
    }
    return cb;
  }, []);

  // Keep selectedNode cleanly synced with selectedLayerId, layer list, and interactive mode
  useEffect(() => {
    if (!interactive || !selectedLayerId) {
      setSelectedNode(null);
      return;
    }
    const stillExists = sortedLayers.some((layer) => layer.id === selectedLayerId);
    if (!stillExists) {
      setSelectedNode(null);
      return;
    }
    const current = nodeRefsMap.current.get(selectedLayerId) ?? null;
    setSelectedNode(current);
  }, [interactive, selectedLayerId, sortedLayers]);

  const abortActiveDrag = useCallback((resetUncommittedPosition: boolean) => {
    const session = dragSessionRef.current;
    dragSessionRef.current = null;
    guidesOverlayRef.current?.clear();
    if (resetUncommittedPosition && session) {
      session.node.x(session.committedX);
      session.node.y(session.committedY);
      session.konvaLayer.batchDraw();
    }
  }, []);

  // Clear guides and revert any interrupted drag when leaving interactive Select mode
  useEffect(() => {
    if (!interactive || isSpacePressed || activeTool !== "select") {
      abortActiveDrag(true);
    }
  }, [abortActiveDrag, activeTool, interactive, isSpacePressed]);

  // Clear lingering guides if the browser window loses focus mid-drag
  useEffect(() => {
    const handleBlur = () => {
      abortActiveDrag(false);
    };
    window.addEventListener("blur", handleBlur);
    return () => window.removeEventListener("blur", handleBlur);
  }, [abortActiveDrag]);

  const buildDragSession = useCallback(
    (layerId: string, node: Konva.Node): ActiveDragSession | null => {
      const konvaLayer = node.getLayer();
      if (!konvaLayer) return null;

      const siblingBounds: SiblingBounds[] = [];
      for (const other of sortedLayers) {
        if (!other.id || other.id === layerId) continue;
        if (other.visible === false || editingLayerId === other.id) continue;
        const siblingNode = nodeRefsMap.current.get(other.id);
        if (!siblingNode || !siblingNode.visible() || siblingNode.getLayer() !== konvaLayer) {
          continue;
        }
        const rect = siblingNode.getClientRect({ relativeTo: konvaLayer });
        if (rect.width <= 0 && rect.height <= 0) continue;
        siblingBounds.push({
          id: other.id,
          x: rect.x,
          y: rect.y,
          width: rect.width,
          height: rect.height,
        });
      }

      const layerRecord = sortedLayers.find((l) => l.id === layerId);
      const committedX = layerRecord?.transform?.x ?? node.x();
      const committedY = layerRecord?.transform?.y ?? node.y();

      return {
        layerId,
        node,
        konvaLayer,
        targets: buildSmartGuideTargets(canvasWidth, canvasHeight, siblingBounds),
        startNodeX: node.x(),
        startNodeY: node.y(),
        startBounds: node.getClientRect({ relativeTo: konvaLayer }),
        committedX,
        committedY,
      };
    },
    [canvasHeight, canvasWidth, editingLayerId, sortedLayers],
  );

  const handleLayerDragStart = useCallback(
    (layerId: string, e: Konva.KonvaEventObject<DragEvent>) => {
      if (!interactive || useViewportStore.getState().isSpacePressed) return;
      dragSessionRef.current = buildDragSession(layerId, e.target);
    },
    [buildDragSession, interactive],
  );

  const handleLayerDragMove = useCallback(
    (layerId: string, e: Konva.KonvaEventObject<DragEvent>) => {
      const { isSpacePressed: spaceDown, zoom } = useViewportStore.getState();
      if (!interactive || spaceDown || e.evt.altKey) {
        guidesOverlayRef.current?.clear();
        return;
      }

      const node = e.target;
      let session = dragSessionRef.current;
      if (!session || session.layerId !== layerId || session.node !== node) {
        session = buildDragSession(layerId, node);
        dragSessionRef.current = session;
      }
      if (!session) return;

      const draggedBounds: BoundsRect = {
        x: session.startBounds.x + (node.x() - session.startNodeX),
        y: session.startBounds.y + (node.y() - session.startNodeY),
        width: session.startBounds.width,
        height: session.startBounds.height,
      };

      const { dx, dy, guides } = computeSmartGuidesFromTargets(
        draggedBounds,
        session.targets,
        zoom,
      );

      if (dx !== 0) {
        node.x(node.x() + dx);
      }
      if (dy !== 0) {
        node.y(node.y() + dy);
      }
      guidesOverlayRef.current?.setGuides(guides);
    },
    [buildDragSession, interactive],
  );

  const handleDragEndCleanup = useCallback(() => {
    dragSessionRef.current = null;
    guidesOverlayRef.current?.clear();
  }, []);

  // Only clip when explicitly requested (e.g., split comparison half-planes).
  // Normal editing uses an unbounded infinite canvas so dragged layers are never cut off.
  if (clipRect && (clipRect.width <= 0 || clipRect.height <= 0)) return null;

  return (
    <Layer id="content-layer" clip={clipRect ?? undefined}>
      {sortedLayers.map((layer) => {
        const layerId = layer.id;
        const imageUrl = layer.asset_id ? assetUrlMap[layer.asset_id] : null;
        const metadata = layer.asset_id ? assetMetadataMap[layer.asset_id] : null;

        const handleSelect = () => {
          if (interactive && layerId && !layer.locked) {
            setSelectedLayerId(layerId);
          }
        };

        const handleTransformChange = (transform: Transform2D) => {
          if (layerId) {
            onUpdateLayerTransform?.(layerId, transform);
          }
        };

        const handleDragStart =
          interactive && layerId
            ? (e: Konva.KonvaEventObject<DragEvent>) => handleLayerDragStart(layerId, e)
            : undefined;

        const handleDragMove =
          interactive && layerId
            ? (e: Konva.KonvaEventObject<DragEvent>) => handleLayerDragMove(layerId, e)
            : undefined;

        if (layer.kind === "text") {
          return (
            <TextLayerNode
              key={layerId}
              ref={getStableNodeRef(layerId)}
              layer={layer}
              maskUrl={layer.mask_asset_id ? assetUrlMap[layer.mask_asset_id] : null}
              hidden={editingLayerId === layerId}
              interactive={interactive}
              onSelect={handleSelect}
              onEdit={() => layerId && onEditTextLayer?.(layerId)}
              onDragStart={handleDragStart}
              onDragMove={handleDragMove}
              onDragEndCleanup={handleDragEndCleanup}
              onTransformChange={handleTransformChange}
            />
          );
        }

        return (
          <RasterLayerNode
            key={layerId}
            ref={getStableNodeRef(layerId)}
            layer={layer}
            imageUrl={imageUrl}
            maskUrl={layer.mask_asset_id ? assetUrlMap[layer.mask_asset_id] : null}
            blurhash={metadata?.blurhash ?? null}
            assetWidth={metadata?.width ?? null}
            assetHeight={metadata?.height ?? null}
            interactive={interactive}
            onSelect={handleSelect}
            onDragStart={handleDragStart}
            onDragMove={handleDragMove}
            onDragEndCleanup={handleDragEndCleanup}
            onTransformChange={handleTransformChange}
          />
        );
      })}

      {/* Smart Guides Alignment Overlay (imperatively updated to keep 60fps drag at 0 LayerRenderer re-renders) */}
      {interactive && <SmartGuidesOverlay ref={guidesOverlayRef} />}

      {/* Selection Bounding Box & Handles */}
      {interactive && (
        <LayerTransformer selectedNode={selectedNode} onTransformCommit={onUpdateLayerTransform} />
      )}
    </Layer>
  );
}

export default LayerRenderer;
