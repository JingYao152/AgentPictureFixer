"""Asset authorization helpers shared by session, export, and worker paths."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any
import uuid

from app.models.asset import Asset
from app.models.revision import Revision
from app.schemas.layer_doc import LayerDocument

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

    from app.models.session import EditSession


def _parse_asset_uuid(raw: object) -> uuid.UUID | None:
    """Parse a raw UUID or UUID string without raising on malformed values.

    Args:
        raw: Candidate asset identifier from a JSONB dict.

    Returns:
        Parsed UUID, or None when absent or malformed.
    """
    if isinstance(raw, uuid.UUID):
        return raw
    if isinstance(raw, str):
        try:
            return uuid.UUID(raw)
        except ValueError:
            return None
    return None


def collect_document_asset_ids(
    document: dict[str, Any] | LayerDocument | None,
) -> set[uuid.UUID]:
    """Collect every raster asset referenced by a document snapshot.

    Traverses raw JSONB mappings directly without instantiating Pydantic models.

    Args:
        document: LayerDocument instance or raw JSONB mapping.

    Returns:
        Referenced asset identifiers; empty for an invalid or empty document.
    """
    if document is None:
        return set()
    if isinstance(document, LayerDocument):
        return {
            asset_id
            for layer in document.layers
            for asset_id in (layer.asset_id, layer.mask_asset_id)
            if asset_id is not None
        }
    if not isinstance(document, dict):
        return set()
    layers = document.get("layers")
    if not isinstance(layers, list):
        return set()
    asset_ids: set[uuid.UUID] = set()
    for layer in layers:
        if not isinstance(layer, dict):
            continue
        for key in ("asset_id", "mask_asset_id"):
            parsed_id = _parse_asset_uuid(layer.get(key))
            if parsed_id is not None:
                asset_ids.add(parsed_id)
    return asset_ids


async def get_session_allowed_asset_ids(
    db: AsyncSession,
    session: EditSession,
    *,
    revision_id: uuid.UUID | None = None,
) -> set[uuid.UUID]:
    """Return assets the session owner may read for this session.

    Args:
        db: Active database session.
        session: Session whose source, candidates, and current document apply.
        revision_id: Optional historical revision whose document also applies.

    Returns:
        Allowed asset identifiers.
    """
    allowed: set[uuid.UUID] = set(session.candidate_asset_ids or [])
    if session.source_asset_id is not None:
        allowed.add(session.source_asset_id)
    if session.current_revision_id is not None:
        revision = await db.get(Revision, session.current_revision_id)
        if revision is not None:
            allowed |= collect_document_asset_ids(revision.document)
    if revision_id is not None:
        revision = await db.get(Revision, revision_id)
        if revision is not None and revision.session_id == session.id:
            allowed |= collect_document_asset_ids(revision.document)
    return allowed


async def get_owned_asset(
    db: AsyncSession,
    asset_id: uuid.UUID,
    user_id: uuid.UUID,
) -> Asset | None:
    """Load an asset only when it belongs to the given user.

    Args:
        db: Active database session.
        asset_id: Asset identifier.
        user_id: Expected owner identifier.

    Returns:
        The asset when it exists and is owned by ``user_id``, else None.
    """
    asset = await db.get(Asset, asset_id)
    if asset is None or asset.user_id != user_id:
        return None
    return asset
