"""Guards that keep locked layers immutable."""

from __future__ import annotations

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from app.schemas.layer_doc import LayerDocument

LOCKED_MUTATION_TOOLS = frozenset(
    {
        "delete_layer",
        "reorder_layer",
        "toggle_layer_visibility",
        "set_layer_opacity",
        "set_blend_mode",
        "apply_layer_mask",
    }
)


class LayerLockedError(ValueError):
    """A mutation targeted a locked layer."""

    def __init__(self, layer_id: str) -> None:
        """Initialize the error with the locked layer id.

        Args:
            layer_id: Identifier of the locked layer.
        """
        super().__init__(f"Layer '{layer_id}' is locked")
        self.layer_id = layer_id


def ensure_layer_unlocked(doc: LayerDocument, layer_id: str) -> None:
    """Raise when the target layer is locked.

    Args:
        doc: Document containing the layer.
        layer_id: Layer the mutation targets.

    Raises:
        LayerLockedError: If the layer exists and is locked.
    """
    layer = next((item for item in doc.layers or [] if item.id == layer_id), None)
    if layer is not None and layer.locked:
        raise LayerLockedError(layer_id)


def validate_locked_layers(current: LayerDocument, updated: LayerDocument) -> None:
    """Reject document patches that delete, move, hide, or fade locked layers.

    Args:
        current: Document before the patch.
        updated: Document submitted by the client.

    Raises:
        LayerLockedError: If a locked layer was mutated by the patch.
    """
    updated_by_id = {layer.id: layer for layer in updated.layers or []}
    for layer in current.layers or []:
        if not layer.locked:
            continue
        candidate = updated_by_id.get(layer.id)
        if candidate is None:
            raise LayerLockedError(layer.id)
        if (
            candidate.z_index != layer.z_index
            or candidate.visible != layer.visible
            or candidate.opacity != layer.opacity
        ):
            raise LayerLockedError(layer.id)
