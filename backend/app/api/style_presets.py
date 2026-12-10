"""Read-only built-in style preset discovery endpoint."""

from __future__ import annotations

from fastapi import APIRouter, Depends

from app.api.auth import get_current_user
from app.models.user import User
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.style_preset import (
    STYLE_PRESETS,
    StylePresetCatalogResponse,
)

router = APIRouter(
    prefix="/style-presets", tags=["Style Presets"], responses=ERROR_RESPONSES
)


@router.get(
    "",
    response_model=StylePresetCatalogResponse,
    response_model_exclude_unset=True,
    summary="List built-in color style presets",
)
async def list_style_presets(
    _current_user: User = Depends(get_current_user),
) -> StylePresetCatalogResponse:
    """Return the built-in preset catalog with partial adjustment patches.

    Args:
        _current_user: Authenticated user; the catalog is user-independent.

    Returns:
        Catalog whose adjustments contain only the fields each recipe lists.
    """
    return StylePresetCatalogResponse(presets=list(STYLE_PRESETS))
