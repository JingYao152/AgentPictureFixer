import { useCallback, useEffect, useRef, useState } from "react";
import { updateSessionApiSessionsSessionIdPatch } from "../../api/generated/sdk.gen";
import type {
  ColorAdjustments,
  CropBox,
  LayerDocument,
  LayerNode,
  SessionDetailResponse,
  Transform2D,
} from "../../api/generated/types.gen";
import type { LayerBlendMode } from "./layerCompositing";

export interface UseDocumentHistoryOptions {
  initialDocument: LayerDocument;
  maxHistory?: number;
  sessionId?: string | null;
  debounceMs?: number;
  serverRevisionId?: string | null;
  serverDocument?: LayerDocument | null;
  suspended?: boolean;
  onPersistSuccess?: (session: SessionDetailResponse) => void;
  onPersistError?: (error: Error) => void;
}

export interface RevisionConflict {
  serverDocument: LayerDocument;
  serverRevisionId: string | null;
}

export interface TextLayerInput {
  x: number;
  y: number;
  name: string;
  text?: string;
  fontFamily?: string;
  fontSize?: number;
  fontColor?: string;
}

export type TextLayerPatch = Partial<
  Pick<LayerNode, "text_content" | "font_family" | "font_size" | "font_color" | "name">
>;

export interface RasterLayerInput {
  assetId: string;
  name: string;
  assetWidth?: number;
  assetHeight?: number;
}

const makeLayerId = (): string => `layer_${Math.random().toString(16).slice(2, 10)}`;

/** Replace one layer through an immutable copier, leaving others untouched. */
const patchLayer = (
  doc: LayerDocument,
  layerId: string,
  updater: (layer: LayerNode) => LayerNode,
): LayerDocument => ({
  ...doc,
  layers: (doc.layers || []).map((layer) => (layer.id === layerId ? updater(layer) : layer)),
});

/** Swap the rendered document for Compare without touching history. */
export const resolveCompareDocument = (
  current: LayerDocument,
  original: LayerDocument | null | undefined,
  isComparing: boolean,
): LayerDocument => (isComparing && original ? original : current);

export function useDocumentHistory({
  initialDocument,
  maxHistory = 50,
  sessionId = null,
  debounceMs = 500,
  serverRevisionId = null,
  serverDocument = null,
  suspended = false,
  onPersistSuccess,
  onPersistError,
}: UseDocumentHistoryOptions) {
  const [historyState, setHistoryState] = useState<{
    entries: LayerDocument[];
    versions: number[];
    index: number;
  }>({ entries: [initialDocument], versions: [0], index: 0 });
  const [preview, setPreview] = useState<LayerDocument | null>(null);
  const [isPersisting, setIsPersisting] = useState(false);
  const [persistError, setPersistError] = useState<Error | null>(null);
  const [revisionConflict, setRevisionConflict] = useState<RevisionConflict | null>(null);
  const nextVersionRef = useRef(1);
  const [lastPersistedVersion, setLastPersistedVersion] = useState(0);
  const lastPersistedVersionRef = useRef(0);
  const serverRevisionIdRef = useRef<string | null>(serverRevisionId);
  const lastSavedRevisionIdRef = useRef<string | null>(serverRevisionId);
  const branchEpochRef = useRef(0);
  const inFlightRef = useRef(false);
  const inFlightPromiseRef = useRef<Promise<void> | null>(null);
  const persistAbortRef = useRef<AbortController | null>(null);
  const pendingDocumentRef = useRef<{ doc: LayerDocument; version: number } | null>(null);
  const pendingServerRevisionRef = useRef<string | null>(null);
  const [revisionTick, setRevisionTick] = useState(0);

  // Refs mirror the latest state so consecutive preview updates within one
  // render pass compound instead of overwriting each other.
  const historyStateRef = useRef(historyState);
  historyStateRef.current = historyState;
  const previewRef = useRef(preview);
  previewRef.current = preview;

  const committedDocument = historyState.entries[historyState.index] ?? initialDocument;
  const committedVersion = historyState.versions[historyState.index] ?? 0;
  const currentDocument = preview ?? committedDocument;
  const displayRef = useRef(currentDocument);
  displayRef.current = currentDocument;
  const originalDocument = historyState.entries[0] || initialDocument;

  const canUndo = historyState.index > 0;
  const canRedo = historyState.index < historyState.entries.length - 1;

  // Abort any in-flight auto-save PATCH on session change or unmount
  useEffect(() => {
    void sessionId;
    return () => {
      persistAbortRef.current?.abort();
      persistAbortRef.current = null;
    };
  }, [sessionId]);

  // Adopt a revision created by a worker, plan, or another client. A revision
  // written by this hook's own save is already reflected locally and is skipped.
  useEffect(() => {
    // Re-run after a deferred announcement once the in-flight save settles.
    void revisionTick;
    const incoming = serverRevisionId ?? null;
    if (!incoming || incoming === serverRevisionIdRef.current) return;
    if (incoming === lastSavedRevisionIdRef.current) {
      serverRevisionIdRef.current = incoming;
      return;
    }
    // An announcement that arrives while this editor's save is in flight may
    // be that save's own revision; wait for its response before deciding.
    if (inFlightRef.current) {
      pendingServerRevisionRef.current = incoming;
      return;
    }
    serverRevisionIdRef.current = incoming;
    if (!serverDocument) return;

    const latestCommittedVersion =
      historyStateRef.current.versions[historyStateRef.current.index] ?? 0;
    const isCleanLocally =
      previewRef.current === null && latestCommittedVersion === lastPersistedVersionRef.current;

    if (isCleanLocally) {
      const nextVer = nextVersionRef.current++;
      setHistoryState({ entries: [serverDocument], versions: [nextVer], index: 0 });
      previewRef.current = null;
      setPreview(null);
      lastPersistedVersionRef.current = nextVer;
      setLastPersistedVersion(nextVer);
      lastSavedRevisionIdRef.current = incoming;
      setRevisionConflict(null);
      return;
    }

    setRevisionConflict({ serverDocument, serverRevisionId: incoming });
  }, [serverRevisionId, serverDocument, revisionTick]);

  const resolveRevisionConflict = useCallback(
    (choice: "load" | "overwrite") => {
      if (!revisionConflict) return;
      if (choice === "load") {
        const nextVer = nextVersionRef.current++;
        setHistoryState({
          entries: [revisionConflict.serverDocument],
          versions: [nextVer],
          index: 0,
        });
        previewRef.current = null;
        setPreview(null);
        lastPersistedVersionRef.current = nextVer;
        setLastPersistedVersion(nextVer);
      } else {
        // Explicitly accept the remote revision as the new base and resubmit
        // the local document; sentinel version -1 forces the save effect to run.
        lastPersistedVersionRef.current = -1;
        setLastPersistedVersion(-1);
      }
      lastSavedRevisionIdRef.current = revisionConflict.serverRevisionId;
      serverRevisionIdRef.current = revisionConflict.serverRevisionId;
      setRevisionConflict(null);
    },
    [revisionConflict],
  );

  /** Reset local undo/redo history after switching or forking a revision branch. */
  const resetHistoryForBranchSwitch = useCallback(
    (nextDoc: LayerDocument, nextRevisionId: string | null) => {
      branchEpochRef.current += 1;
      persistAbortRef.current?.abort();
      persistAbortRef.current = null;
      inFlightRef.current = false;
      inFlightPromiseRef.current = null;
      setIsPersisting(false);
      const nextVer = nextVersionRef.current++;
      setHistoryState({ entries: [nextDoc], versions: [nextVer], index: 0 });
      previewRef.current = null;
      setPreview(null);
      pendingDocumentRef.current = null;
      pendingServerRevisionRef.current = null;
      lastPersistedVersionRef.current = nextVer;
      setLastPersistedVersion(nextVer);
      lastSavedRevisionIdRef.current = nextRevisionId;
      serverRevisionIdRef.current = nextRevisionId;
      setRevisionConflict(null);
      setPersistError(null);
    },
    [],
  );

  const appendEntry = useCallback(
    (entries: LayerDocument[], versions: number[], nextDoc: LayerDocument) => {
      const nextVer = nextVersionRef.current++;
      let nextEntries = [...entries, nextDoc];
      let nextVersions = [...versions, nextVer];
      if (nextEntries.length > maxHistory) {
        const drop = nextEntries.length - maxHistory;
        nextEntries = nextEntries.slice(drop);
        nextVersions = nextVersions.slice(drop);
      }
      return { entries: nextEntries, versions: nextVersions, index: nextEntries.length - 1 };
    },
    [maxHistory],
  );

  const pushDocument = useCallback(
    (newDocOrUpdater: LayerDocument | ((prev: LayerDocument) => LayerDocument)) => {
      if (suspended) return;
      setHistoryState((prev) => {
        const baseDoc = prev.entries[prev.index] ?? initialDocument;
        const nextDoc =
          typeof newDocOrUpdater === "function" ? newDocOrUpdater(baseDoc) : newDocOrUpdater;
        return appendEntry(
          prev.entries.slice(0, prev.index + 1),
          prev.versions.slice(0, prev.index + 1),
          nextDoc,
        );
      });
      previewRef.current = null;
      setPreview(null);
    },
    [appendEntry, initialDocument, suspended],
  );

  const updatePreview = useCallback(
    (newDocOrUpdater: LayerDocument | ((prev: LayerDocument) => LayerDocument)) => {
      if (suspended) return;
      const currentState = historyStateRef.current;
      const baseDoc =
        previewRef.current ?? currentState.entries[currentState.index] ?? initialDocument;
      const nextDoc =
        typeof newDocOrUpdater === "function" ? newDocOrUpdater(baseDoc) : newDocOrUpdater;
      previewRef.current = nextDoc;
      setPreview(nextDoc);
    },
    [initialDocument, suspended],
  );

  const commitPreview = useCallback(() => {
    if (suspended) return;
    const pending = previewRef.current;
    if (!pending) return;
    previewRef.current = null;
    setPreview(null);
    setHistoryState((prev) =>
      appendEntry(
        prev.entries.slice(0, prev.index + 1),
        prev.versions.slice(0, prev.index + 1),
        pending,
      ),
    );
  }, [appendEntry, suspended]);

  const discardPreview = useCallback(() => {
    previewRef.current = null;
    setPreview(null);
  }, []);

  const undo = useCallback(() => {
    if (suspended || !canUndo) return;
    previewRef.current = null;
    setPreview(null);
    setHistoryState((prev) => ({ ...prev, index: Math.max(0, prev.index - 1) }));
  }, [canUndo, suspended]);

  const redo = useCallback(() => {
    if (suspended || !canRedo) return;
    previewRef.current = null;
    setPreview(null);
    setHistoryState((prev) => ({
      ...prev,
      index: Math.min(prev.entries.length - 1, prev.index + 1),
    }));
  }, [canRedo, suspended]);

  // Keyboard shortcut listener for ⌘Z / ⇧⌘Z
  useEffect(() => {
    const handleKeyDown = (e: KeyboardEvent) => {
      if (suspended || e.defaultPrevented || e.isComposing || e.keyCode === 229) return;
      const target = e.target;
      if (target instanceof HTMLInputElement || target instanceof HTMLTextAreaElement) {
        return;
      }
      if (target instanceof Element) {
        if (
          (target instanceof HTMLElement && target.isContentEditable) ||
          target.closest('[contenteditable="true"], [role="dialog"], dialog')
        ) {
          return;
        }
      }
      if (
        document.querySelector(
          'dialog[open][aria-modal="true"], [role="dialog"][aria-modal="true"]',
        )
      ) {
        return;
      }

      const cmdKey = e.metaKey || e.ctrlKey;

      if (cmdKey && !e.altKey && e.key.toLowerCase() === "z") {
        e.preventDefault();
        if (e.shiftKey) {
          redo();
        } else {
          undo();
        }
      } else if (e.ctrlKey && !e.altKey && e.key.toLowerCase() === "y") {
        e.preventDefault();
        redo();
      }
    };

    window.addEventListener("keydown", handleKeyDown);
    return () => window.removeEventListener("keydown", handleKeyDown);
  }, [undo, redo, suspended]);

  // Single-flight persistence: at most one document save is in flight. Edits
  // committed while it runs coalesce into one trailing save that uses the
  // revision id returned by the previous request as its base.
  const persistCommittedDocument = useCallback(
    async (firstDocument: LayerDocument, firstVersion: number) => {
      if (!sessionId) return;
      const run = async () => {
        inFlightRef.current = true;
        setIsPersisting(true);
        setPersistError(null);
        const startEpoch = branchEpochRef.current;
        let currentItem: { doc: LayerDocument; version: number } | null = {
          doc: firstDocument,
          version: firstVersion,
        };
        let retriedOwnConflict = false;
        while (currentItem) {
          if (branchEpochRef.current !== startEpoch) break;
          pendingDocumentRef.current = null;
          if (currentItem.version === lastPersistedVersionRef.current) break;
          const controller = new AbortController();
          persistAbortRef.current = controller;
          try {
            const res = await updateSessionApiSessionsSessionIdPatch({
              path: { session_id: sessionId },
              body: {
                document: currentItem.doc,
                base_revision_id: lastSavedRevisionIdRef.current ?? undefined,
                action_summary: "Canvas changes synchronized",
              },
              signal: controller.signal,
            });
            if (controller.signal.aborted || branchEpochRef.current !== startEpoch) break;
            if (res.error) {
              const body = res.error as
                | { error_code?: string; params?: Record<string, unknown> }
                | undefined;
              const serverRevision =
                typeof body?.params?.current_revision_id === "string"
                  ? body.params.current_revision_id
                  : null;
              // A conflict whose current revision is this editor's own last save
              // only means the base was stale; adopt it and resend silently.
              if (
                body?.error_code === "session.revision_conflict" &&
                !retriedOwnConflict &&
                serverRevision !== null &&
                serverRevision === lastSavedRevisionIdRef.current
              ) {
                retriedOwnConflict = true;
                lastSavedRevisionIdRef.current = serverRevision;
                continue;
              }
              throw new Error(body?.error_code ?? "Failed to persist document changes");
            }
            const persisted = res.data as unknown as SessionDetailResponse;
            lastSavedRevisionIdRef.current =
              persisted.current_revision_id ?? lastSavedRevisionIdRef.current;
            lastPersistedVersionRef.current = currentItem.version;
            setLastPersistedVersion(currentItem.version);
            retriedOwnConflict = false;
            if (onPersistSuccess && persisted) {
              onPersistSuccess(persisted);
            }
          } catch (err: unknown) {
            if (controller.signal.aborted || branchEpochRef.current !== startEpoch) break;
            setPersistError(err instanceof Error ? err : new Error(String(err)));
            if (onPersistError && err instanceof Error) {
              onPersistError(err);
            }
            break;
          } finally {
            if (persistAbortRef.current === controller) {
              persistAbortRef.current = null;
            }
          }
          currentItem = pendingDocumentRef.current;
        }
        if (branchEpochRef.current !== startEpoch) {
          return;
        }
        inFlightRef.current = false;
        inFlightPromiseRef.current = null;
        setIsPersisting(false);
        const deferredRevision = pendingServerRevisionRef.current;
        pendingServerRevisionRef.current = null;
        if (deferredRevision) {
          if (deferredRevision === lastSavedRevisionIdRef.current) {
            serverRevisionIdRef.current = deferredRevision;
          } else {
            setRevisionTick((tick) => tick + 1);
          }
        }
      };
      const promise = run();
      inFlightPromiseRef.current = promise;
      await promise;
    },
    [sessionId, onPersistSuccess, onPersistError],
  );

  // Debounced auto-save for committed states only; previews never persist.
  useEffect(() => {
    if (!sessionId || revisionConflict || suspended) return;
    if (committedVersion === lastPersistedVersion) return;
    if (inFlightRef.current) {
      pendingDocumentRef.current = { doc: committedDocument, version: committedVersion };
      return;
    }

    const handler = setTimeout(() => {
      void persistCommittedDocument(committedDocument, committedVersion);
    }, debounceMs);

    return () => clearTimeout(handler);
  }, [
    committedDocument,
    committedVersion,
    lastPersistedVersion,
    sessionId,
    debounceMs,
    revisionConflict,
    suspended,
    persistCommittedDocument,
  ]);

  /** Retry the last failed save with the current committed document. */
  const retryPersist = useCallback(() => {
    if (!sessionId) return;
    void persistCommittedDocument(committedDocument, committedVersion);
  }, [committedDocument, committedVersion, persistCommittedDocument, sessionId]);

  /** Flush any in-flight or pending committed changes before branch switches. */
  const flushNow = useCallback(async (): Promise<{
    flushed: boolean;
    revisionId: string | null;
  }> => {
    if (!sessionId) {
      return { flushed: true, revisionId: lastSavedRevisionIdRef.current };
    }
    if (inFlightPromiseRef.current) {
      await inFlightPromiseRef.current;
    }
    const latestCommitted =
      historyStateRef.current.entries[historyStateRef.current.index] ?? initialDocument;
    const latestVersion = historyStateRef.current.versions[historyStateRef.current.index] ?? 0;
    if (latestVersion !== lastPersistedVersionRef.current) {
      await persistCommittedDocument(latestCommitted, latestVersion);
    }
    const finalVersion = historyStateRef.current.versions[historyStateRef.current.index] ?? 0;
    return {
      flushed: previewRef.current === null && finalVersion === lastPersistedVersionRef.current,
      revisionId: lastSavedRevisionIdRef.current,
    };
  }, [initialDocument, persistCommittedDocument, sessionId]);

  const getLastSavedRevisionId = useCallback(() => lastSavedRevisionIdRef.current, []);

  const isDirty = preview !== null || committedVersion !== lastPersistedVersion;

  // SYNC_DOCUMENT Operations
  const updateLayerTransform = useCallback(
    (layerId: string, transform: Transform2D) => {
      pushDocument((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          transform: { ...layer.transform, ...transform },
        })),
      );
    },
    [pushDocument],
  );

  const previewLayerTransform = useCallback(
    (layerId: string, transform: Transform2D) => {
      updatePreview((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          transform: { ...layer.transform, ...transform },
        })),
      );
    },
    [updatePreview],
  );

  const adjustColor = useCallback(
    (layerId: string, adjustments: ColorAdjustments) => {
      pushDocument((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          adjustments: { ...(layer.adjustments || {}), ...adjustments },
        })),
      );
    },
    [pushDocument],
  );

  const previewColor = useCallback(
    (layerId: string, adjustments: ColorAdjustments) => {
      updatePreview((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          adjustments: { ...(layer.adjustments || {}), ...adjustments },
        })),
      );
    },
    [updatePreview],
  );

  const resetColor = useCallback(
    (layerId: string) => {
      pushDocument((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          adjustments: {
            exposure: 0,
            contrast: 0,
            highlights: 0,
            shadows: 0,
            temperature: 0,
            tint: 0,
            saturation: 0,
            vibrance: 0,
            sharpen: 0,
            clarity: 0,
            vignette: 0,
          },
        })),
      );
    },
    [pushDocument],
  );

  const setLayerOpacity = useCallback(
    (layerId: string, opacity: number) => {
      pushDocument((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          opacity: Math.max(0, Math.min(1, opacity)),
        })),
      );
    },
    [pushDocument],
  );

  const previewLayerOpacity = useCallback(
    (layerId: string, opacity: number) => {
      updatePreview((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          opacity: Math.max(0, Math.min(1, opacity)),
        })),
      );
    },
    [updatePreview],
  );

  const toggleLayerVisibility = useCallback(
    (layerId: string) => {
      pushDocument((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          visible: !(layer.visible ?? true),
        })),
      );
    },
    [pushDocument],
  );

  const setLayerLocked = useCallback(
    (layerId: string, locked: boolean) => {
      pushDocument((doc) => patchLayer(doc, layerId, (layer) => ({ ...layer, locked })));
    },
    [pushDocument],
  );

  const setLayerBlendMode = useCallback(
    (layerId: string, blendMode: LayerBlendMode) => {
      pushDocument((doc) =>
        patchLayer(doc, layerId, (layer) => ({ ...layer, blend_mode: blendMode })),
      );
    },
    [pushDocument],
  );

  const setLayerMask = useCallback(
    (layerId: string, maskAssetId: string | null, inverted = false) => {
      pushDocument((doc) =>
        patchLayer(doc, layerId, (layer) => ({
          ...layer,
          mask_asset_id: maskAssetId,
          mask_inverted: maskAssetId ? inverted : false,
        })),
      );
    },
    [pushDocument],
  );

  const addRasterLayer = useCallback(
    (input: RasterLayerInput): string => {
      const id = makeLayerId();
      pushDocument((doc) => {
        const layers = doc.layers || [];
        const topZ = layers.reduce((max, layer) => Math.max(max, layer.z_index ?? 0), -1);
        const rasterLayer: LayerNode = {
          id,
          name: input.name,
          kind: "raster",
          role: "object",
          asset_id: input.assetId,
          z_index: topZ + 1,
          transform: {
            x: Math.round(((doc.canvas_width ?? 0) - (input.assetWidth ?? 0)) / 2),
            y: Math.round(((doc.canvas_height ?? 0) - (input.assetHeight ?? 0)) / 2),
            scale_x: 1,
            scale_y: 1,
            rotation: 0,
            flip_x: false,
            flip_y: false,
          },
        };
        return { ...doc, layers: [...layers, rasterLayer], active_layer_id: id };
      });
      return id;
    },
    [pushDocument],
  );

  const reorderLayer = useCallback(
    (layerId: string, directionOrIndex: "up" | "down" | "top" | "bottom" | number) => {
      pushDocument((doc) => {
        const layers = [...(doc.layers || [])].sort((a, b) => (a.z_index ?? 0) - (b.z_index ?? 0));
        const index = layers.findIndex((l) => l.id === layerId);
        if (index === -1) return doc;

        const target = layers[index];
        layers.splice(index, 1);

        if (typeof directionOrIndex === "number") {
          const targetIndex = Math.max(0, Math.min(layers.length, directionOrIndex));
          layers.splice(targetIndex, 0, target);
        } else if (directionOrIndex === "up") {
          const newIdx = Math.min(layers.length, index + 1);
          layers.splice(newIdx, 0, target);
        } else if (directionOrIndex === "down") {
          const newIdx = Math.max(0, index - 1);
          layers.splice(newIdx, 0, target);
        } else if (directionOrIndex === "top") {
          layers.push(target);
        } else if (directionOrIndex === "bottom") {
          layers.unshift(target);
        }

        // Re-assign consecutive z-indices
        const normalized = layers.map((l, i) => ({ ...l, z_index: i }));
        return { ...doc, layers: normalized };
      });
    },
    [pushDocument],
  );

  const deleteLayer = useCallback(
    (layerId: string) => {
      pushDocument((doc) => ({
        ...doc,
        layers: (doc.layers || []).filter((l) => l.id !== layerId),
      }));
    },
    [pushDocument],
  );

  const flipHorizontal = useCallback(
    (layerId?: string) => {
      const flip = (layer: LayerNode): LayerNode => ({
        ...layer,
        transform: {
          ...(layer.transform || {}),
          flip_x: !(layer.transform?.flip_x ?? false),
        },
      });
      pushDocument((doc) =>
        layerId ? patchLayer(doc, layerId, flip) : { ...doc, layers: (doc.layers || []).map(flip) },
      );
    },
    [pushDocument],
  );

  const flipVertical = useCallback(
    (layerId?: string) => {
      const flip = (layer: LayerNode): LayerNode => ({
        ...layer,
        transform: {
          ...(layer.transform || {}),
          flip_y: !(layer.transform?.flip_y ?? false),
        },
      });
      pushDocument((doc) =>
        layerId ? patchLayer(doc, layerId, flip) : { ...doc, layers: (doc.layers || []).map(flip) },
      );
    },
    [pushDocument],
  );

  const addTextLayer = useCallback(
    (input: TextLayerInput): string => {
      const id = makeLayerId();
      updatePreview((doc) => {
        const layers = doc.layers || [];
        const topZ = layers.reduce((max, layer) => Math.max(max, layer.z_index ?? 0), -1);
        const textLayer: LayerNode = {
          id,
          name: input.name,
          kind: "text",
          role: "text",
          text_content: input.text ?? "",
          font_family: input.fontFamily ?? "Inter",
          font_size: input.fontSize ?? 32,
          font_color: input.fontColor ?? "#FFFFFF",
          z_index: topZ + 1,
          transform: {
            x: input.x,
            y: input.y,
            scale_x: 1,
            scale_y: 1,
            rotation: 0,
            flip_x: false,
            flip_y: false,
          },
        };
        return { ...doc, layers: [...layers, textLayer], active_layer_id: id };
      });
      return id;
    },
    [updatePreview],
  );

  const updateTextLayer = useCallback(
    (layerId: string, patch: TextLayerPatch, preview = false) => {
      const applyPatch = (doc: LayerDocument): LayerDocument =>
        patchLayer(doc, layerId, (layer) =>
          layer.kind === "text" ? { ...layer, ...patch } : layer,
        );
      if (preview) {
        updatePreview(applyPatch);
      } else {
        pushDocument(applyPatch);
      }
    },
    [pushDocument, updatePreview],
  );

  const removeEmptyTextLayer = useCallback(
    (layerId: string): boolean => {
      const layer = (displayRef.current.layers || []).find((item) => item.id === layerId);
      if (!layer || layer.kind !== "text" || (layer.text_content ?? "").trim() !== "") {
        return false;
      }
      updatePreview((doc) => {
        const layers = (doc.layers || []).filter((item) => item.id !== layerId);
        return {
          ...doc,
          layers,
          active_layer_id:
            doc.active_layer_id === layerId
              ? (layers[layers.length - 1]?.id ?? null)
              : (doc.active_layer_id ?? null),
        };
      });
      return true;
    },
    [updatePreview],
  );

  const cropCanvas = useCallback(
    (box: CropBox) => {
      const x = Math.round(box.x ?? 0);
      const y = Math.round(box.y ?? 0);
      const width = Math.round(box.width);
      const height = Math.round(box.height);
      const doc = displayRef.current;
      const canvasWidth = doc.canvas_width ?? 0;
      const canvasHeight = doc.canvas_height ?? 0;

      if (
        width < 1 ||
        height < 1 ||
        x >= canvasWidth ||
        y >= canvasHeight ||
        x + width <= 0 ||
        y + height <= 0
      ) {
        return;
      }

      // One gesture, one history entry: shrink the canvas, then move every
      // layer into the new origin so its content stays visually in place.
      pushDocument((current) => ({
        ...current,
        canvas_width: width,
        canvas_height: height,
        layers: (current.layers || []).map((l) => ({
          ...l,
          transform: {
            ...(l.transform || {}),
            x: (l.transform?.x ?? 0) - x,
            y: (l.transform?.y ?? 0) - y,
          },
        })),
      }));
    },
    [pushDocument],
  );

  return {
    document: currentDocument,
    originalDocument,
    canUndo,
    canRedo,
    isPersisting,
    persistError,
    retryPersist,
    flushNow,
    getLastSavedRevisionId,
    isDirty,
    revisionConflict,
    resolveRevisionConflict,
    resetHistoryForBranchSwitch,
    undo,
    redo,
    pushDocument,
    updatePreview,
    commitPreview,
    discardPreview,
    previewColor,
    previewLayerOpacity,
    previewLayerTransform,
    updateLayerTransform,
    adjustColor,
    resetColor,
    setLayerOpacity,
    toggleLayerVisibility,
    setLayerLocked,
    setLayerBlendMode,
    setLayerMask,
    addRasterLayer,
    reorderLayer,
    deleteLayer,
    flipHorizontal,
    flipVertical,
    cropCanvas,
    addTextLayer,
    updateTextLayer,
    removeEmptyTextLayer,
  };
}

/**
 * Ask the browser to confirm leaving while the document has unsaved changes.
 *
 * The standard `beforeunload` prompt is used; no custom copy is shown.
 */
export function useBeforeUnloadGuard(enabled: boolean): void {
  useEffect(() => {
    if (!enabled) return;
    const handleBeforeUnload = (event: BeforeUnloadEvent) => {
      event.preventDefault();
      event.returnValue = "";
    };
    window.addEventListener("beforeunload", handleBeforeUnload);
    return () => window.removeEventListener("beforeunload", handleBeforeUnload);
  }, [enabled]);
}

export default useDocumentHistory;
