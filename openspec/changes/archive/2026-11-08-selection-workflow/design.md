## Context

See `proposal.md` for motivation. Current constraints:

- `POST /segment-point` already validates session, revision, layer, and bounds, but synthesizes a fixed ellipse with pyvips.
- `BrushMaskLayer.tsx` exists but is not imported anywhere; `Toolbox` has no brush entry.
- The worker already accepts `mask_asset_id` for `erase_selection`, `replace_selection`, and `inpaint`.
- Redis is available and already used for SSE pub/sub, plans, and SSO state.
- The document history stack is client-side and revision-scoped.

## Goals / Non-Goals

**Goals:**

- Real point-click segmentation through the provider `segment` task.
- A mounted, usable brush selection overlay with paint, erase, clear, invert, and radius control.
- Selection state that survives refresh, is bound to a revision, and supports undo/redo.
- Automatic Agent handoff from the active selection to mask-consuming tools.

**Non-Goals:**

- Lasso, magic wand, color-range, or AI text-prompt selection.
- Multi-user collaborative selection.
- Persisting selection history in PostgreSQL.

## Decisions

### 1. Selection state lives in Redis, keyed by session and revision

Store `selection:{session_id}:{revision_id}` as a Redis hash containing the active mask asset id, a bounded history of committed mask asset ids, and an undo/redo pointer. TTL is 24 hours.

- **Alternative:** add a JSONB column to `revisions`. Rejected: selection is transient, would bloat every revision row, and needs no long-term history.
- **Alternative:** keep selection only in the client. Rejected: it cannot survive refresh and cannot be consumed by the worker.

### 2. Committed masks are assets; in-progress strokes stay client-side

Brush strokes render locally and are not uploaded per stroke. When the user applies a selection, the client uploads one mask PNG, which becomes an `Asset` and a new committed selection version. Undo/redo after commit moves the pointer and returns the corresponding mask asset; in-progress stroke undo stays in the client.

This keeps write amplification bounded and matches the existing asset pipeline.

### 3. Extend the point-click payload without breaking the existing shape

Keep `x`, `y`, and `mode` for compatibility and add an optional `points: [{x, y, label}]` array. When `points` is present, it takes precedence. The endpoint calls the provider `segment` task and persists the returned mask.

If no real segmentation provider is available, the endpoint returns a stable error instead of a geometric placeholder, as required by the spec.

### 4. Selection history is independent of document history

`useDocumentHistory` continues to own layer and color history. A separate selection store owns committed selection versions and the undo/redo pointer. Undo while a selection is active targets the selection stack; the document stack is untouched.

### 5. Agent handoff resolves the active selection server-side

Add a helper that resolves the active mask for `(session_id, revision_id)` from Redis. The worker and plan dispatcher call it when a mask-consuming tool has no explicit `mask_asset_id`. An explicit mask always wins.

### 6. Frontend wiring

- Add `brush` to `CanvasTool`.
- Mount `BrushMaskLayer` inside `CanvasStage` above the active layer.
- Add brush size and mode (`paint` / `erase`) to the Zustand viewport store.
- Add a selection toolbar with Clear, Invert, Apply, Cancel, and undo/redo.

## Risks / Trade-offs

- **Large masks consume memory and storage** → store masks at the source layer resolution, PNG-compressed, and cap history depth.
- **SAM latency feels unresponsive** → render the overlay optimistically and show a progress indicator; allow cancel.
- **Revision switch loses context** → selection is keyed by revision; switching revisions resolves that revision's selection or empty.
- **Redis loss** → selection is transient by design; an empty selection is an acceptable recovery state.
- **Brush overlay and layer transforms disagree** → convert pointer coordinates through the same canvas transform used by the layer renderer.

## Migration Plan

1. Add the Redis selection service and endpoint without changing existing callers.
2. Ship the brush overlay behind the existing tool switch.
3. Enable real segmentation via the provider `segment` task; keep the error path explicit.
4. Rollback by disabling the brush tool and reverting the endpoint to its previous behavior.

## Open Questions

- Should selection history depth be user-configurable? Deferred; start with a fixed cap.
- Should committed selections be garbage-collected with their revision? Deferred; TTL covers the common case.
