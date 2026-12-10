"""Marketing scene template catalog and one-click session launch endpoints."""

from __future__ import annotations

import logging
from typing import cast
import uuid

from fastapi import APIRouter, Depends, Query, Response, status
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.auth import get_current_user
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.asset import Asset
from app.models.marketing_template import UserMarketingTemplate
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.schemas.batch import BatchStepSpec
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.layer_doc import LayerDocument, LayerNode, Transform2D
from app.schemas.marketing_template import (
    MARKETING_ASPECT_CANVAS,
    MARKETING_GENERATION_DIMENSIONS,
    MARKETING_TEMPLATE_MAP,
    MARKETING_TEMPLATES,
    ApplyMarketingTemplateRequest,
    ApplyMarketingTemplateResponse,
    CreateMarketingTemplateRequest,
    MarketingAspectRatio,
    MarketingCategory,
    MarketingTemplate,
    MarketingTemplateCatalogResponse,
    TemplateTextLayerSpec,
    UpdateMarketingTemplateRequest,
    default_batch_steps_for_template,
    resolve_template_prompt,
)
from app.services.brand_kit_svc import (
    require_owned_brand_kit,
    resolve_runtime_brand_kit,
)
from app.services.queue_svc import QueueService, get_redis_client
from app.services.quota_svc import QueueFullError, ensure_queue_slot
from app.worker.worker import publish_session_event

router = APIRouter(
    prefix="/marketing-templates",
    tags=["Marketing Templates"],
    responses=ERROR_RESPONSES,
)
logger = logging.getLogger(__name__)


def _serialize_custom_template(row: UserMarketingTemplate) -> MarketingTemplate:
    """Convert a persisted UserMarketingTemplate row to a MarketingTemplate schema.

    Args:
        row: Owned UserMarketingTemplate ORM row.

    Returns:
        Serialized MarketingTemplate response model.
    """
    aspect_ratio = cast("MarketingAspectRatio", row.aspect_ratio)
    canvas_w, canvas_h = MARKETING_ASPECT_CANVAS.get(aspect_ratio, (1080, 1080))
    batch_steps = tuple(BatchStepSpec.model_validate(s) for s in row.batch_steps)
    text_layers = tuple(
        TemplateTextLayerSpec.model_validate(layer) for layer in row.default_text_layers
    )
    return MarketingTemplate(
        id=str(row.id),
        category=cast("MarketingCategory", row.category),
        name_en=row.name,
        name_zh=row.name,
        description_en=row.description,
        description_zh=row.description,
        aspect_ratio=aspect_ratio,
        canvas_width=canvas_w,
        canvas_height=canvas_h,
        prompt_template=row.prompt_template,
        default_subject_en=row.default_subject,
        default_subject_zh=row.default_subject,
        recommended_tools=("remove_background", "replace_background", "upscale"),
        default_text_layers=text_layers,
        batch_steps=batch_steps
        or default_batch_steps_for_template(aspect_ratio, row.prompt_template),
        is_custom=True,
        brand_kit_id=row.brand_kit_id,
        accent_gradient=row.accent_gradient,
    )


async def _require_owned_custom_template(
    db: AsyncSession, user_id: uuid.UUID, template_id: str
) -> UserMarketingTemplate:
    """Resolve an owned custom template or raise 403/404.

    Args:
        db: Active database session.
        user_id: Authenticated owner UUID.
        template_id: Template identifier from path.

    Returns:
        Owned UserMarketingTemplate ORM row.

    Raises:
        AppError: 403 if built-in template, 404 if missing or unowned.
    """
    if template_id in MARKETING_TEMPLATE_MAP:
        raise AppError(
            status_code=status.HTTP_403_FORBIDDEN,
            error_code=ErrorCode.TEMPLATE_IMMUTABLE,
            detail="Built-in marketing templates cannot be modified or deleted",
            params={"template_id": template_id},
        )
    try:
        parsed_id = uuid.UUID(template_id)
    except ValueError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.TEMPLATE_NOT_FOUND,
            detail=f"Marketing template '{template_id}' not found",
            params={"template_id": template_id},
        ) from exc

    row = await db.get(UserMarketingTemplate, parsed_id)
    if row is None or row.user_id != user_id:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.TEMPLATE_NOT_FOUND,
            detail=f"Marketing template '{template_id}' not found",
            params={"template_id": template_id},
        )
    return row


async def _resolve_template_for_user(
    db: AsyncSession, user_id: uuid.UUID, template_id: str
) -> MarketingTemplate:
    """Resolve either a built-in template or a user-owned custom template.

    Args:
        db: Active database session.
        user_id: Authenticated user UUID.
        template_id: Built-in slug or custom UUID string.

    Returns:
        Resolved MarketingTemplate model.

    Raises:
        AppError: 404 when no matching built-in or owned template exists.
    """
    built_in = MARKETING_TEMPLATE_MAP.get(template_id)
    if built_in is not None:
        return built_in
    try:
        parsed_id = uuid.UUID(template_id)
    except ValueError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.TEMPLATE_NOT_FOUND,
            detail=f"Marketing template '{template_id}' not found",
            params={"template_id": template_id},
        ) from exc

    row = await db.get(UserMarketingTemplate, parsed_id)
    if row is None or row.user_id != user_id:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.TEMPLATE_NOT_FOUND,
            detail=f"Marketing template '{template_id}' not found",
            params={"template_id": template_id},
        )
    return _serialize_custom_template(row)


@router.get(
    "",
    response_model=MarketingTemplateCatalogResponse,
    summary="List custom and built-in marketing scene templates",
)
async def list_marketing_templates(
    category: MarketingCategory | None = Query(
        default=None, description="Filter templates by marketing category"
    ),
    aspect_ratio: MarketingAspectRatio | None = Query(
        default=None, description="Filter templates by delivery aspect ratio"
    ),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> MarketingTemplateCatalogResponse:
    """Return user custom and built-in templates filtered by category or ratio.

    Args:
        category: Optional marketing category filter.
        aspect_ratio: Optional aspect ratio filter (`1:1`, `4:5`, `9:16`).
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Filtered list of custom and built-in marketing templates.
    """
    stmt = (
        select(UserMarketingTemplate)
        .where(UserMarketingTemplate.user_id == current_user.id)
        .order_by(UserMarketingTemplate.updated_at.desc())
    )
    custom_rows = list((await db.execute(stmt)).scalars().all())
    all_templates = [
        *(_serialize_custom_template(row) for row in custom_rows),
        *MARKETING_TEMPLATES,
    ]
    filtered = [
        tpl
        for tpl in all_templates
        if (category is None or tpl.category == category)
        and (aspect_ratio is None or tpl.aspect_ratio == aspect_ratio)
    ]
    return MarketingTemplateCatalogResponse(templates=filtered)


@router.post(
    "",
    response_model=MarketingTemplate,
    status_code=status.HTTP_201_CREATED,
    summary="Create a reusable custom marketing template",
)
async def create_marketing_template(
    payload: CreateMarketingTemplateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> MarketingTemplate:
    """Persist a user-authored custom marketing template.

    Args:
        payload: Custom template definition and optional batch pipeline steps.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Created custom MarketingTemplate payload.
    """
    if payload.brand_kit_id is not None:
        await require_owned_brand_kit(db, current_user.id, payload.brand_kit_id)
    steps = payload.batch_steps or list(
        default_batch_steps_for_template(payload.aspect_ratio, payload.prompt_template)
    )
    row = UserMarketingTemplate(
        user_id=current_user.id,
        name=payload.name.strip(),
        description=payload.description.strip(),
        category=payload.category,
        aspect_ratio=payload.aspect_ratio,
        prompt_template=payload.prompt_template.strip(),
        default_subject=payload.default_subject.strip(),
        batch_steps=[step.model_dump(mode="json") for step in steps],
        default_text_layers=[
            layer.model_dump(mode="json") for layer in payload.default_text_layers
        ],
        accent_gradient=payload.accent_gradient.strip(),
        brand_kit_id=payload.brand_kit_id,
    )
    db.add(row)
    await db.commit()
    await db.refresh(row)
    return _serialize_custom_template(row)


@router.patch(
    "/{template_id}",
    response_model=MarketingTemplate,
    summary="Update a user-authored custom marketing template",
)
async def update_marketing_template(
    template_id: str,
    payload: UpdateMarketingTemplateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> MarketingTemplate:
    """Update an owned custom marketing template.

    Args:
        template_id: Custom template UUID string.
        payload: Partial update fields.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Updated MarketingTemplate payload.
    """
    row = await _require_owned_custom_template(db, current_user.id, template_id)
    if payload.name is not None:
        row.name = payload.name.strip()
    if payload.description is not None:
        row.description = payload.description.strip()
    if payload.category is not None:
        row.category = payload.category
    if payload.aspect_ratio is not None:
        row.aspect_ratio = payload.aspect_ratio
    if payload.prompt_template is not None:
        row.prompt_template = payload.prompt_template.strip()
    if payload.default_subject is not None:
        row.default_subject = payload.default_subject.strip()
    if payload.batch_steps is not None:
        row.batch_steps = [step.model_dump(mode="json") for step in payload.batch_steps]
    if payload.default_text_layers is not None:
        row.default_text_layers = [
            layer.model_dump(mode="json") for layer in payload.default_text_layers
        ]
    if payload.accent_gradient is not None:
        row.accent_gradient = payload.accent_gradient.strip()
    if "brand_kit_id" in payload.model_fields_set:
        if payload.brand_kit_id is not None:
            await require_owned_brand_kit(db, current_user.id, payload.brand_kit_id)
        row.brand_kit_id = payload.brand_kit_id

    await db.commit()
    await db.refresh(row)
    return _serialize_custom_template(row)


@router.delete(
    "/{template_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete a user-authored custom marketing template",
)
async def delete_marketing_template(
    template_id: str,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    """Delete an owned custom marketing template.

    Args:
        template_id: Custom template UUID string.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Empty 204 No Content response.
    """
    row = await _require_owned_custom_template(db, current_user.id, template_id)
    await db.delete(row)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)


@router.post(
    "/{template_id}/apply",
    response_model=ApplyMarketingTemplateResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Instantiate a marketing template into a new editing session",
)
async def apply_marketing_template(
    template_id: str,
    payload: ApplyMarketingTemplateRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> ApplyMarketingTemplateResponse:
    """Create a pre-configured session from a marketing template.

    When `source_asset_id` is omitted, a `generate_image` task is queued using
    the resolved template prompt and provider-safe dimensions matching the
    template's aspect ratio.

    Args:
        template_id: Built-in marketing template identifier.
        payload: Subject prompt, optional source asset, and overlay options.
        current_user: Authenticated user identity.
        db: Active database session.

    Returns:
        Created session metadata and optional queued ToolRun ID.

    Raises:
        AppError: If the template or source asset is missing, or queue quota is full.
    """
    template = await _resolve_template_for_user(db, current_user.id, template_id)

    source_asset: Asset | None = None
    if payload.source_asset_id is not None:
        source_asset = await db.get(Asset, payload.source_asset_id)
        if source_asset is None or source_asset.user_id != current_user.id:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SESSION_SOURCE_ASSET_NOT_FOUND,
                detail="Source asset not found or access denied",
            )

    if source_asset is None:
        try:
            await ensure_queue_slot(db, current_user.id)
        except QueueFullError as exc:
            raise AppError(
                status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                error_code=ErrorCode.JOB_QUEUE_FULL,
                detail=str(exc),
                params={"limit": exc.limit},
            ) from exc

    resolved_prompt = resolve_template_prompt(
        template, payload.subject_prompt, locale=payload.locale
    )

    effective_brand_kit_id = payload.brand_kit_id or template.brand_kit_id
    resolved_brand_kit = (
        await resolve_runtime_brand_kit(db, current_user.id, effective_brand_kit_id)
        if effective_brand_kit_id is not None
        else None
    )
    if (
        payload.brand_kit_id is not None
        and resolved_brand_kit is None
    ):
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.BRAND_KIT_NOT_FOUND,
            detail="Brand kit not found",
            params={"brand_kit_id": str(payload.brand_kit_id)},
        )

    if resolved_brand_kit is not None:
        brand_style = resolved_brand_kit.brand_kit.style_prompt.strip()
        if brand_style:
            resolved_prompt = f"{resolved_prompt}, {brand_style}"

    layers: list[LayerNode] = []
    if source_asset is not None:
        layers.append(
            LayerNode(
                name="Base Image",
                kind="raster",
                role="base",
                asset_id=source_asset.id,
                z_index=0,
            )
        )

    brand_font = (
        resolved_brand_kit.brand_kit.primary_font
        if resolved_brand_kit is not None
        else None
    )
    brand_color = (
        resolved_brand_kit.brand_kit.palette[0]
        if resolved_brand_kit is not None and resolved_brand_kit.brand_kit.palette
        else None
    )

    if payload.include_text_overlay:
        for spec in template.default_text_layers:
            layers.append(
                LayerNode(
                    name=spec.name,
                    kind="text",
                    role="text",
                    text_content=(
                        spec.text_zh if payload.locale == "zh" else spec.text_en
                    ),
                    font_family=brand_font or spec.font_family,
                    font_size=spec.font_size,
                    font_color=brand_color or spec.font_color,
                    transform=Transform2D(x=spec.x, y=spec.y),
                    z_index=len(layers),
                )
            )

    if resolved_brand_kit is not None and resolved_brand_kit.logo_asset is not None:
        logo = resolved_brand_kit.logo_asset
        max_w = max(16.0, template.canvas_width * 0.12)
        max_h = max(16.0, template.canvas_height * 0.12)
        logo_scale = min(max_w / max(1, logo.width), max_h / max(1, logo.height))
        logo_w = logo.width * logo_scale
        logo_h = logo.height * logo_scale
        margin_x = template.canvas_width * 0.04
        margin_y = template.canvas_height * 0.04
        layers.append(
            LayerNode(
                name="Brand Logo",
                kind="raster",
                role="object",
                asset_id=logo.id,
                transform=Transform2D(
                    x=max(0.0, template.canvas_width - logo_w - margin_x),
                    y=max(0.0, template.canvas_height - logo_h - margin_y),
                    scale_x=logo_scale,
                    scale_y=logo_scale,
                ),
                z_index=len(layers),
            )
        )

    doc = LayerDocument(
        canvas_width=template.canvas_width,
        canvas_height=template.canvas_height,
        active_layer_id=layers[0].id if layers else None,
        layers=layers,
    )

    default_title = template.name_zh if payload.locale == "zh" else template.name_en
    session_title = (payload.title or "").strip() or default_title

    session = EditSession(
        user_id=current_user.id,
        title=session_title,
        source_asset_id=source_asset.id if source_asset else None,
        candidate_asset_ids=[],
    )
    db.add(session)
    await db.flush()

    rev0 = Revision(
        session_id=session.id,
        revision_number=0,
        parent_revision_id=None,
        document=doc.model_dump(mode="json"),
        action_summary=f"Applied marketing template: {template.id}",
    )
    db.add(rev0)
    await db.flush()
    session.current_revision_id = rev0.id

    tool_run_id: uuid.UUID | None = None
    tool_input_params: dict[str, object] | None = None
    if source_asset is None:
        gen_w, gen_h = MARKETING_GENERATION_DIMENSIONS[template.aspect_ratio]
        tool_run_id = uuid.uuid4()
        tool_input_params = {
            "prompt": resolved_prompt,
            "count": payload.candidate_count,
            "aspect_ratio": template.aspect_ratio,
            "width": gen_w,
            "height": gen_h,
            "reference_layer_ids": [],
        }
        db.add(
            ToolRun(
                id=tool_run_id,
                session_id=session.id,
                tool_name="generate_image",
                input_params=tool_input_params,
                status="queued",
                progress=0,
            )
        )

    await db.commit()

    if tool_run_id is not None and tool_input_params is not None:
        try:
            await publish_session_event(
                get_redis_client(),
                str(session.id),
                {
                    "event_type": "run_queued",
                    "session_id": str(session.id),
                    "tool_run_id": str(tool_run_id),
                    "tool_name": "generate_image",
                    "progress": 0,
                    "status": "queued",
                },
            )
        except Exception:
            logger.exception(
                "Failed to publish queued event for template run %s", tool_run_id
            )
        try:
            await QueueService.enqueue_tool_job(
                session_id=session.id,
                tool_run_id=tool_run_id,
                tool_name="generate_image",
                input_params=tool_input_params,
            )
        except Exception as exc:
            logger.exception(
                "Failed to enqueue template generation run %s", tool_run_id
            )
            failed_run = await db.get(ToolRun, tool_run_id)
            if failed_run is not None:
                failed_run.status = "failed"
                failed_run.error_code = str(ErrorCode.TASK_EXECUTION_FAILED)
                failed_run.error_message = "Failed to enqueue generation task"
                await db.commit()
            raise AppError(
                status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
                error_code=ErrorCode.TASK_EXECUTION_FAILED,
                detail="Failed to enqueue template generation task",
            ) from exc

    return ApplyMarketingTemplateResponse(
        session_id=session.id,
        template_id=template.id,
        tool_run_id=tool_run_id,
        resolved_prompt=resolved_prompt,
        canvas_width=template.canvas_width,
        canvas_height=template.canvas_height,
    )
