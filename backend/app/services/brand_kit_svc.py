"""Brand Kit ownership validation and runtime stale-asset filtering helpers."""

from __future__ import annotations

from dataclasses import dataclass
import logging
from typing import TYPE_CHECKING
import uuid

from fastapi import status
from sqlalchemy import select

from app.core.errors import AppError, ErrorCode
from app.models.asset import Asset
from app.models.brand_kit import BrandKit

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

logger = logging.getLogger(__name__)


@dataclass(frozen=True)
class ResolvedBrandKit:
    """Runtime-safe Brand Kit bundle with deleted/stale asset references filtered."""

    brand_kit: BrandKit
    logo_asset: Asset | None
    valid_reference_asset_ids: tuple[uuid.UUID, ...]


async def require_owned_brand_kit(
    db: AsyncSession,
    user_id: uuid.UUID,
    brand_kit_id: uuid.UUID,
) -> BrandKit:
    """Load an owned BrandKit or raise 404 brand_kit.not_found.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        brand_kit_id: Target BrandKit UUID.

    Returns:
        Owned BrandKit ORM row.

    Raises:
        AppError: 404 when the BrandKit does not exist or belongs to another user.
    """
    kit = await db.get(BrandKit, brand_kit_id)
    if kit is None or kit.user_id != user_id:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.BRAND_KIT_NOT_FOUND,
            detail="Brand kit not found",
            params={"brand_kit_id": str(brand_kit_id)},
        )
    return kit


async def validate_owned_brand_kit_assets(
    db: AsyncSession,
    user_id: uuid.UUID,
    *,
    logo_asset_id: uuid.UUID | None = None,
    reference_asset_ids: list[uuid.UUID] | None = None,
) -> None:
    """Ensure every referenced logo/reference asset exists and is owned by user_id.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        logo_asset_id: Optional logo asset UUID to verify.
        reference_asset_ids: Optional list of reference asset UUIDs to verify.

    Raises:
        AppError: 404 (`asset.not_found`) if any asset is missing or unowned.
    """
    candidate_ids: set[uuid.UUID] = set()
    if logo_asset_id is not None:
        candidate_ids.add(logo_asset_id)
    if reference_asset_ids:
        candidate_ids.update(reference_asset_ids)
    if not candidate_ids:
        return

    result = await db.execute(
        select(Asset.id).where(
            Asset.id.in_(candidate_ids),
            Asset.user_id == user_id,
        )
    )
    owned_ids = set(result.scalars().all())
    missing = candidate_ids - owned_ids
    if missing:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="One or more brand kit assets were not found or access denied",
        )


async def resolve_runtime_brand_kit(
    db: AsyncSession,
    user_id: uuid.UUID,
    brand_kit_id: uuid.UUID,
) -> ResolvedBrandKit | None:
    """Resolve a BrandKit for runtime execution, silently dropping stale asset IDs.

    Args:
        db: Active database session.
        user_id: Authenticated owner UUID.
        brand_kit_id: BrandKit UUID to resolve.

    Returns:
        ResolvedBrandKit with verified existing assets, or None if kit was deleted.
    """
    kit = await db.get(BrandKit, brand_kit_id)
    if kit is None or kit.user_id != user_id:
        return None

    parsed_ref_ids: list[uuid.UUID] = []
    for raw_id in kit.reference_asset_ids:
        try:
            parsed_ref_ids.append(uuid.UUID(str(raw_id)))
        except ValueError:
            logger.warning(
                "Dropping malformed reference_asset_id %r on brand kit %s",
                raw_id,
                kit.id,
            )

    ids_to_check: set[uuid.UUID] = set(parsed_ref_ids)
    if kit.logo_asset_id is not None:
        ids_to_check.add(kit.logo_asset_id)

    owned_assets: dict[uuid.UUID, Asset] = {}
    if ids_to_check:
        result = await db.execute(
            select(Asset).where(
                Asset.id.in_(ids_to_check),
                Asset.user_id == user_id,
            )
        )
        owned_assets = {asset.id: asset for asset in result.scalars().all()}

    valid_refs = tuple(ref_id for ref_id in parsed_ref_ids if ref_id in owned_assets)
    if len(valid_refs) < len(parsed_ref_ids):
        logger.info(
            "Filtered %d stale reference asset(s) from brand kit %s",
            len(parsed_ref_ids) - len(valid_refs),
            kit.id,
        )

    logo_asset = (
        owned_assets.get(kit.logo_asset_id) if kit.logo_asset_id is not None else None
    )
    return ResolvedBrandKit(
        brand_kit=kit,
        logo_asset=logo_asset,
        valid_reference_asset_ids=valid_refs,
    )
