import type { AssetMetadata, LayerNode, RevisionSummary } from "../../../api/generated/types.gen";

const SPLIT_WORLD_EXTENT = 100_000;

export interface SplitClipRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export interface SplitOptionItem {
  value: string;
  label: string;
}

export function computeSplitClipRects(
  splitRatio: number,
  windowWidth: number,
  splitPanX: number,
  splitZoom: number,
): { leftClip: SplitClipRect; rightClip: SplitClipRect } {
  const dividerDocumentX = (splitRatio * (windowWidth || 1) - splitPanX) / (splitZoom || 1);
  return {
    leftClip: {
      x: dividerDocumentX - SPLIT_WORLD_EXTENT,
      y: -SPLIT_WORLD_EXTENT,
      width: SPLIT_WORLD_EXTENT,
      height: SPLIT_WORLD_EXTENT * 2,
    },
    rightClip: {
      x: dividerDocumentX,
      y: -SPLIT_WORLD_EXTENT,
      width: SPLIT_WORLD_EXTENT,
      height: SPLIT_WORLD_EXTENT * 2,
    },
  };
}

export function buildParentAssetUrlMap(
  layers: LayerNode[] | undefined,
  sessionId: string,
  activeSplitLeftRevisionId: string | null,
): Record<string, string> {
  const map: Record<string, string> = {};
  for (const layer of layers ?? []) {
    if (layer.asset_id && activeSplitLeftRevisionId) {
      map[layer.asset_id] =
        `/api/sessions/${sessionId}/assets/${layer.asset_id}?revision_id=${activeSplitLeftRevisionId}`;
    }
    if (layer.mask_asset_id && activeSplitLeftRevisionId) {
      map[layer.mask_asset_id] =
        `/api/sessions/${sessionId}/assets/${layer.mask_asset_id}?revision_id=${activeSplitLeftRevisionId}`;
    }
  }
  return map;
}

export function buildAssetMetadataMap(
  items: AssetMetadata[] | undefined,
): Record<string, AssetMetadata> {
  const map: Record<string, AssetMetadata> = {};
  for (const metadata of items ?? []) {
    map[metadata.id] = metadata;
  }
  return map;
}

export function buildSplitOptions(
  earlierRevisions: RevisionSummary[],
  fallbackLabel: string,
): SplitOptionItem[] {
  return earlierRevisions.map((rev) => ({
    value: rev.id,
    label: `#${rev.revision_number} · ${rev.action_summary || fallbackLabel}`,
  }));
}
