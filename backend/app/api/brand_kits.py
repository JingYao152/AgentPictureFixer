"""Owner-scoped Brand Kit CRUD API endpoints."""

from __future__ import annotations

import uuid

from fastapi import APIRouter, Depends, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.models.brand_kit import BrandKit
from app.models.user import User
from app.schemas.brand_kit import (
    BrandKitResponse,
    CreateBrandKitRequest,
    UpdateBrandKitRequest,
)
from app.schemas.errors import ERROR_RESPONSES
from app.services.brand_kit_svc import (
    require_owned_brand_kit,
    validate_owned_brand_kit_assets,
)

router = APIRouter(
    prefix="/brand-kits",
    tags=["Brand Kits"],
    responses=ERROR_RESPONSES,
)


def _serialize_brand_kit(kit: BrandKit) -> BrandKitResponse:
    """Convert a BrandKit ORM row into a BrandKitResponse schema.

    Args:
        kit: Persisted BrandKit row.

    Returns:
        Serialized BrandKitResponse.
    """
    ref_ids: list[uuid.UUID] = []
    for raw in kit.reference_asset_ids:
        try:
            ref_ids.append(uuid.UUID(str(raw)))
        except ValueError:
            continue
    return BrandKitResponse(
        id=kit.id,
        name=kit.name,
        description=kit.description,
        logo_asset_id=kit.logo_asset_id,
        palette=list(kit.palette),
        primary_font=kit.primary_font,
        style_prompt=kit.style_prompt,
        reference_asset_ids=ref_ids,
        created_at=kit.created_at,
        updated_at=kit.updated_at,
    )


@router.get(
    "",
    response_model=list[BrandKitResponse],
    summary="List brand kits owned by the current user",
)
async def list_brand_kits(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[BrandKitResponse]:
    """Return all brand kits owned by the authenticated user ordered newest first.

    Args:
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        List of BrandKitResponse records.
    """
    stmt = (
        select(BrandKit)
        .where(BrandKit.user_id == current_user.id)
        .order_by(BrandKit.updated_at.desc())
    )
    rows = list((await db.execute(stmt)).scalars().all())
    return [_serialize_brand_kit(row) for row in rows]


@router.post(
    "",
    response_model=BrandKitResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new brand kit",
)
async def create_brand_kit(
    payload: CreateBrandKitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BrandKitResponse:
    """Create a persistent brand kit after validating asset ownership.

    Args:
        payload: Brand kit fields and optional logo/reference asset UUIDs.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Created BrandKitResponse.
    """
    await validate_owned_brand_kit_assets(
        db,
        current_user.id,
        logo_asset_id=payload.logo_asset_id,
        reference_asset_ids=payload.reference_asset_ids,
    )
    kit = BrandKit(
        user_id=current_user.id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        logo_asset_id=payload.logo_asset_id,
        palette=payload.palette,
        primary_font=payload.primary_font.strip(),
        style_prompt=payload.style_prompt.strip(),
        reference_asset_ids=[str(ref_id) for ref_id in payload.reference_asset_ids],
    )
    db.add(kit)
    await db.commit()
    await db.refresh(kit)
    return _serialize_brand_kit(kit)


@router.get(
    "/{brand_kit_id}",
    response_model=BrandKitResponse,
    summary="Get a single brand kit by ID",
)
async def get_brand_kit(
    brand_kit_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BrandKitResponse:
    """Fetch a single owned brand kit.

    Args:
        brand_kit_id: Target BrandKit UUID.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        BrandKitResponse record.
    """
    kit = await require_owned_brand_kit(db, current_user.id, brand_kit_id)
    return _serialize_brand_kit(kit)


@router.patch(
    "/{brand_kit_id}",
    response_model=BrandKitResponse,
    summary="Update an owned brand kit",
)
async def update_brand_kit(
    brand_kit_id: uuid.UUID,
    payload: UpdateBrandKitRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> BrandKitResponse:
    """Partially update an owned brand kit after validating any changed assets.

    Args:
        brand_kit_id: Target BrandKit UUID.
        payload: Partial update payload.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Updated BrandKitResponse.
    """
    kit = await require_owned_brand_kit(db, current_user.id, brand_kit_id)

    check_logo = (
        payload.logo_asset_id
        if "logo_asset_id" in payload.model_fields_set
        else None
    )
    check_refs = (
        payload.reference_asset_ids
        if "reference_asset_ids" in payload.model_fields_set
        else None
    )
    await validate_owned_brand_kit_assets(
        db,
        current_user.id,
        logo_asset_id=check_logo,
        reference_asset_ids=check_refs,
    )

    if payload.name is not None:
        kit.name = payload.name.strip()
    if payload.description is not None:
        kit.description = payload.description.strip()
    if "logo_asset_id" in payload.model_fields_set:
        kit.logo_asset_id = payload.logo_asset_id
    if payload.palette is not None:
        kit.palette = payload.palette
    if payload.primary_font is not None:
        kit.primary_font = payload.primary_font.strip()
    if payload.style_prompt is not None:
        kit.style_prompt = payload.style_prompt.strip()
    if payload.reference_asset_ids is not None:
        kit.reference_asset_ids = [
            str(ref_id) for ref_id in payload.reference_asset_ids
        ]

    await db.commit()
    await db.refresh(kit)
    return _serialize_brand_kit(kit)


@router.delete(
    "/{brand_kit_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an owned brand kit",
)
async def delete_brand_kit(
    brand_kit_id: uuid.UUID,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    """Delete an owned brand kit; linked templates and batch jobs unbind to null.

    Args:
        brand_kit_id: Target BrandKit UUID.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Empty 204 No Content response.
    """
    kit = await require_owned_brand_kit(db, current_user.id, brand_kit_id)
    await db.delete(kit)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
