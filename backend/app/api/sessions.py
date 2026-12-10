"""Edit session management API endpoints."""

from __future__ import annotations

import asyncio
import contextlib
from datetime import UTC, datetime
import logging
import uuid

from fastapi import (
    APIRouter,
    Depends,
    File,
    Form,
    Request,
    Response,
    UploadFile,
    status,
)
from pydantic import ValidationError
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.assets import open_short_db_session, read_upload_spooled
from app.api.auth import get_current_user
from app.api.deps import get_owned_session, require_owned_session
from app.core.database import get_db_session
from app.core.errors import AppError, ErrorCode
from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.models.user import User
from app.schemas.errors import ERROR_RESPONSES
from app.schemas.layer_doc import LayerDocument, LayerNode, Transform2D
from app.schemas.session import (
    ASPECT_RATIO_DIMENSIONS,
    AssetMetadata,
    AsyncJobResponse,
    CheckoutRevisionRequest,
    CreateSessionRequest,
    ExecuteToolRequest,
    ForkBranchRequest,
    GenerateCandidatesRequest,
    RevisionDetailResponse,
    RevisionSummary,
    RevisionTreeResponse,
    SelectCandidateRequest,
    SessionDetailResponse,
    SessionListItem,
    UpdateSessionRequest,
)
from app.services import queue_svc
from app.services.asset_access_svc import (
    collect_document_asset_ids,
    get_session_allowed_asset_ids,
)
from app.services.image_svc import inspect_image_bytes
from app.services.layer_guard import LayerLockedError, validate_locked_layers
from app.services.psd_svc import (
    MAX_PSD_BYTES,
    PsdLayerLimitError,
    PsdParseError,
    parse_psd,
)
from app.services.queue_svc import (
    QueueService,
    get_cache_redis_client,
    get_redis_client,
)
from app.services.quota_svc import (
    QueueFullError,
    SessionBusyError,
    ensure_queue_slot,
    ensure_session_execution_slot,
)
from app.services.revision_svc import (
    InvalidBranchNameError,
    RevisionConflictError,
    RevisionMissingError,
    checkout_revision,
    commit_revision,
    fork_revision_branch,
    get_revision_tree,
    list_revisions,
    revert_to_revision,
)
from app.services.selection_svc import resolve_mask_asset_id
from app.services.storage_svc import storage_service
from app.tools.registry import tool_registry
from app.worker.worker import publish_revision_updated, publish_session_event

router = APIRouter(prefix="/sessions", tags=["sessions"], responses=ERROR_RESPONSES)
logger = logging.getLogger(__name__)


async def _load_original_document(
    db: AsyncSession, session_id: uuid.UUID
) -> LayerDocument | None:
    """Load the session's Revision 0 document for Compare.

    Args:
        db: Database session.
        session_id: Target session UUID.

    Returns:
        The Revision 0 document, or None when no Revision 0 exists.
    """
    result = await db.execute(
        select(Revision).where(
            Revision.session_id == session_id,
            Revision.revision_number == 0,
        )
    )
    revision = result.scalar_one_or_none()
    return LayerDocument.model_validate(revision.document) if revision else None


async def _load_asset_metadata(
    db: AsyncSession,
    user_id: uuid.UUID,
    *documents: LayerDocument | None,
) -> list[AssetMetadata]:
    """Load metadata for assets referenced by the given documents.

    Args:
        db: Database session.
        user_id: Owner making the request.
        *documents: Documents whose layer assets should be described.

    Returns:
        Metadata for every referenced asset the user owns.
    """
    asset_ids: set[uuid.UUID] = set()
    for document in documents:
        asset_ids |= collect_document_asset_ids(document)
    if not asset_ids:
        return []

    result = await db.execute(
        select(Asset).where(Asset.id.in_(asset_ids), Asset.user_id == user_id)
    )
    return [
        AssetMetadata(
            id=asset.id,
            blurhash=asset.blurhash,
            width=asset.width,
            height=asset.height,
        )
        for asset in result.scalars().all()
    ]


async def _validate_document_asset_references(
    db: AsyncSession,
    session: EditSession,
    document: LayerDocument,
    *,
    base_revision_id: uuid.UUID | None,
) -> None:
    """Verify every newly referenced asset is owned by the session owner.

    Assets already reachable through the session (source, candidates, current or
    base revision documents) are trusted; only new references are loaded.

    Args:
        db: Database session.
        session: Session receiving the document.
        document: Submitted layer document.
        base_revision_id: Revision the document was derived from.

    Raises:
        AppError: A referenced asset is missing or owned by another user.
    """
    allowed = await get_session_allowed_asset_ids(
        db, session, revision_id=base_revision_id
    )
    for layer in document.layers:
        for asset_id in (layer.asset_id, layer.mask_asset_id):
            if asset_id is None or asset_id in allowed:
                continue
            asset = await db.get(Asset, asset_id)
            if asset is None or asset.user_id != session.user_id:
                raise AppError(
                    status_code=status.HTTP_404_NOT_FOUND,
                    error_code=ErrorCode.ASSET_NOT_FOUND,
                    detail="Asset not found",
                )


async def _candidate_insert_document(
    db: AsyncSession,
    session: EditSession,
    asset: Asset,
) -> LayerDocument:
    """Append a candidate asset above the active document's existing layers.

    Args:
        db: Database session.
        session: Session receiving the candidate.
        asset: Candidate image asset.

    Returns:
        Document with the candidate appended as the active top raster layer.
    """
    document = LayerDocument(
        canvas_width=asset.width,
        canvas_height=asset.height,
    )
    if session.current_revision_id is not None:
        current_rev = await db.get(Revision, session.current_revision_id)
        if current_rev is not None:
            document = LayerDocument.model_validate(current_rev.document).model_copy(
                deep=True
            )

    top_z = max((layer.z_index for layer in document.layers), default=-1)
    layer = LayerNode(
        name="Candidate Image",
        kind="raster",
        role="object",
        asset_id=asset.id,
        z_index=top_z + 1,
        transform=Transform2D(
            x=round((document.canvas_width - asset.width) / 2),
            y=round((document.canvas_height - asset.height) / 2),
        ),
    )
    document.layers.append(layer)
    document.active_layer_id = layer.id
    return document


async def _reserve_queue_slot(db: AsyncSession, user_id: uuid.UUID) -> None:
    """Reserve a per-user queue slot or reject the request.

    Args:
        db: Active database session.
        user_id: Owner submitting the asynchronous work.

    Raises:
        AppError: The user's queued-run quota is exhausted.
    """
    try:
        await ensure_queue_slot(db, user_id)
    except QueueFullError as exc:
        raise AppError(
            status_code=status.HTTP_429_TOO_MANY_REQUESTS,
            error_code=ErrorCode.JOB_QUEUE_FULL,
            detail=str(exc),
            params={"limit": exc.limit},
        ) from exc


async def _reserve_session_execution_slot(
    db: AsyncSession, session_id: uuid.UUID
) -> None:
    """Reserve the session's single execution slot or reject the request.

    Args:
        db: Active database session.
        session_id: Session receiving the asynchronous run.

    Raises:
        AppError: Another run already holds the session.
    """
    try:
        await ensure_session_execution_slot(db, session_id)
    except SessionBusyError as exc:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ErrorCode.SESSION_EXECUTION_IN_PROGRESS,
            detail=str(exc),
            params={
                "active_run_id": str(exc.active_run_id),
                "tool_name": exc.tool_name,
            },
        ) from exc


async def _publish_run_queued(
    session_id: uuid.UUID, run_id: uuid.UUID, tool_name: str
) -> None:
    """Announce an admitted run before the worker can claim it.

    Args:
        session_id: Session that owns the run.
        run_id: Newly committed run UUID.
        tool_name: Tool the run will execute.
    """
    try:
        await publish_session_event(
            get_redis_client(),
            str(session_id),
            {
                "event_type": "run_queued",
                "session_id": str(session_id),
                "tool_run_id": str(run_id),
                "tool_name": tool_name,
                "progress": 0,
                "status": "queued",
            },
        )
    except Exception:
        logger.exception("Failed to publish queued announcement for run %s", run_id)


@router.post(
    "",
    response_model=SessionDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create a new editing session with initial Revision 0",
)
async def create_session(
    payload: CreateSessionRequest,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> SessionDetailResponse:
    """Create a new editing session initialized with Revision 0.

    Args:
        payload: Parameters for initializing the canvas session.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Created session details including initial document tree.

    Raises:
        AppError: If the specified source asset is not found.
    """
    source_asset: Asset | None = None
    if payload.source_asset_id is not None:
        source_asset = await db.get(Asset, payload.source_asset_id)
        if source_asset is None or source_asset.user_id != current_user.id:
            raise AppError(
                status_code=status.HTTP_404_NOT_FOUND,
                error_code=ErrorCode.SESSION_SOURCE_ASSET_NOT_FOUND,
                detail="Source asset not found or access denied",
            )

    layers: list[LayerNode] = []
    if source_asset is not None:
        base_layer = LayerNode(
            name="Base Image",
            kind="raster",
            role="base",
            asset_id=source_asset.id,
            z_index=0,
        )
        layers.append(base_layer)

    doc = LayerDocument(
        canvas_width=source_asset.width if source_asset else payload.canvas_width,
        canvas_height=source_asset.height if source_asset else payload.canvas_height,
        active_layer_id=layers[0].id if layers else None,
        layers=layers,
    )

    session = EditSession(
        user_id=current_user.id,
        title=payload.title,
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
        action_summary="Canvas initialized",
    )
    db.add(rev0)
    await db.flush()

    session.current_revision_id = rev0.id
    await db.commit()
    await db.refresh(session)
    await db.refresh(rev0)

    return SessionDetailResponse.from_state(
        session,
        document=doc,
        original_document=doc,
        current_revision=rev0,
        asset_metadata=await _load_asset_metadata(db, session.user_id, doc),
    )


@router.post(
    "/import-psd",
    response_model=SessionDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Create an editing session from a layered Photoshop document",
)
async def import_psd_session(
    request: Request,
    file: UploadFile = File(...),
    title: str | None = Form(default=None),
    current_user: User = Depends(get_current_user),
) -> SessionDetailResponse:
    """Parse a PSD upload into raster assets, text layers, and Revision 0.

    Streams the upload in 256 KB chunks into a spooled buffer and performs PSD
    parsing, image inspection, and object storage writes completely outside any
    database transaction, opening a short DB session only for metadata commit.

    Args:
        request: Incoming FastAPI request.
        file: Multipart PSD upload (maximum 50MB and 50 layers).
        title: Optional session title; defaults to the filename stem.
        current_user: Authenticated owner.

    Returns:
        Created session details with the parsed document tree.

    Raises:
        AppError: The upload is oversized (413), corrupt, too complex, or fails.
    """
    data = await read_upload_spooled(
        file,
        max_bytes=MAX_PSD_BYTES,
        too_large_detail="PSD file exceeds the maximum allowed limit of 50MB.",
    )
    try:
        parsed = await asyncio.to_thread(parse_psd, data)
    except PsdLayerLimitError as exc:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_PSD_LAYER_LIMIT,
            detail=str(exc),
            params={"limit": 50},
        ) from exc
    except PsdParseError as exc:
        raise AppError(
            status_code=status.HTTP_400_BAD_REQUEST,
            error_code=ErrorCode.UPLOAD_INVALID_PSD,
            detail=str(exc),
        ) from exc

    saved_keys: list[str] = []
    pending_assets: list[Asset] = []
    layers: list[LayerNode] = []
    try:
        for index, parsed_layer in enumerate(parsed.layers):
            asset_id: uuid.UUID | None = None
            if parsed_layer.image_png is not None:
                asset_id = uuid.uuid4()
                key = f"users/{current_user.id}/assets/{asset_id}.png"
                await storage_service.save_file_bytes(
                    key, parsed_layer.image_png, "image/png"
                )
                saved_keys.append(key)
                meta, blurhash = await asyncio.to_thread(
                    inspect_image_bytes, parsed_layer.image_png
                )
                pending_assets.append(
                    Asset(
                        id=asset_id,
                        user_id=current_user.id,
                        storage_key=key,
                        mime_type="image/png",
                        width=meta.width,
                        height=meta.height,
                        file_size=len(parsed_layer.image_png),
                        has_alpha=meta.has_alpha,
                        blurhash=blurhash,
                    )
                )
            layers.append(
                LayerNode(
                    name=parsed_layer.name,
                    kind=parsed_layer.kind,
                    role=(
                        "text"
                        if parsed_layer.kind == "text"
                        else ("base" if index == 0 else "object")
                    ),
                    asset_id=asset_id,
                    text_content=parsed_layer.text_content,
                    font_family=parsed_layer.font_family,
                    font_size=parsed_layer.font_size,
                    font_color=parsed_layer.font_color,
                    opacity=parsed_layer.opacity,
                    visible=parsed_layer.visible,
                    blend_mode=parsed_layer.blend_mode,
                    z_index=index,
                    transform=Transform2D(x=parsed_layer.x, y=parsed_layer.y),
                )
            )

        doc = LayerDocument(
            canvas_width=parsed.width,
            canvas_height=parsed.height,
            active_layer_id=layers[-1].id if layers else None,
            layers=layers,
        )
        session = EditSession(
            user_id=current_user.id,
            title=(title or (file.filename or "").rsplit(".", 1)[0] or "Imported PSD"),
            source_asset_id=None,
            candidate_asset_ids=[],
        )
        async with open_short_db_session(request) as db:
            for asset in pending_assets:
                db.add(asset)
            db.add(session)
            await db.flush()
            rev0 = Revision(
                session_id=session.id,
                revision_number=0,
                parent_revision_id=None,
                document=doc.model_dump(mode="json"),
                action_summary="Imported layered PSD",
            )
            db.add(rev0)
            await db.flush()
            session.current_revision_id = rev0.id
            await db.commit()
            await db.refresh(session)
            await db.refresh(rev0)
            asset_metadata = await _load_asset_metadata(db, session.user_id, doc)
    except BaseException:
        for key in saved_keys:
            with contextlib.suppress(Exception):
                await storage_service.delete_file(key)
        raise

    return SessionDetailResponse.from_state(
        session,
        document=doc,
        original_document=doc,
        current_revision=rev0,
        asset_metadata=asset_metadata,
    )


@router.get(
    "",
    response_model=list[SessionListItem],
    summary="List all editing sessions owned by the current user",
)
async def list_sessions(
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[SessionListItem]:
    """Retrieve all editing sessions for the authenticated user ordered by updated_at.

    Args:
        current_user: Authenticated user.
        db: Database session.

    Returns:
        List of session summary items.
    """
    query = (
        select(EditSession)
        .where(EditSession.user_id == current_user.id)
        .order_by(EditSession.updated_at.desc())
    )
    result = await db.execute(query)
    sessions = result.scalars().all()
    items: list[SessionListItem] = []
    for s in sessions:
        preview_url = None
        blurhash = None
        if s.source_asset_id:
            asset = await db.get(Asset, s.source_asset_id)
            if asset:
                blurhash = asset.blurhash
                preview_url = f"/api/sessions/{s.id}/assets/{asset.id}"
        items.append(
            SessionListItem(
                id=s.id,
                title=s.title,
                source_asset_id=s.source_asset_id,
                current_revision_id=s.current_revision_id,
                preview_url=preview_url,
                blurhash=blurhash,
                created_at=s.created_at,
                updated_at=s.updated_at,
            )
        )
    return items


@router.get(
    "/{session_id}",
    response_model=SessionDetailResponse,
    summary="Get session details and active revision document tree",
)
async def get_session(
    session_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> SessionDetailResponse:
    """Retrieve full session state including active revision document tree.

    Args:
        session_id: Unique identifier of the session.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Full session details with active LayerDocument snapshot.
    """
    current_revision: Revision | None = None
    doc: LayerDocument | None = None
    if session.current_revision_id is not None:
        current_revision = await db.get(Revision, session.current_revision_id)
        if current_revision is not None:
            doc = LayerDocument.model_validate(current_revision.document)

    original_doc = await _load_original_document(db, session.id)
    return SessionDetailResponse.from_state(
        session,
        document=doc,
        original_document=original_doc,
        current_revision=current_revision,
        asset_metadata=await _load_asset_metadata(
            db, session.user_id, doc, original_doc
        ),
    )


@router.get(
    "/{session_id}/revisions",
    response_model=list[RevisionSummary],
    summary="List all revisions for an editing session, newest first",
)
async def list_session_revisions(
    session_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> list[RevisionSummary]:
    """List persisted revisions for an owned session ordered newest first.

    Args:
        session_id: Target session UUID.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Revision summaries ordered from newest to oldest.
    """
    revisions = await list_revisions(db, session.id)
    return [RevisionSummary.model_validate(rev) for rev in revisions]


@router.get(
    "/{session_id}/revisions/tree",
    response_model=RevisionTreeResponse,
    summary="Get the full version tree DAG and branch metadata for a session",
)
async def get_session_revision_tree(
    session_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> RevisionTreeResponse:
    """Return all revision nodes with parent/child links and branch summaries.

    Args:
        session_id: Target session UUID.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Structured version tree DAG for the session.
    """
    return await get_revision_tree(db, session)


@router.get(
    "/{session_id}/revisions/{revision_id}",
    response_model=RevisionDetailResponse,
    summary="Read a saved revision snapshot for comparison",
)
async def get_session_revision(
    session_id: uuid.UUID,
    revision_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> RevisionDetailResponse:
    """Read one revision of an owned session without mutating session state.

    Args:
        session_id: Target session UUID.
        revision_id: Revision UUID to read.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Revision summary, document snapshot, and owned asset metadata.

    Raises:
        AppError: If the revision is missing or belongs to another session.
    """
    revision = await db.get(Revision, revision_id)
    if revision is None or revision.session_id != session.id:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.SESSION_REVISION_MISSING,
            detail="Revision not found for this session",
        )
    document = LayerDocument.model_validate(revision.document)
    return RevisionDetailResponse(
        revision=RevisionSummary.model_validate(revision),
        document=document,
        asset_metadata=await _load_asset_metadata(db, current_user.id, document),
    )


@router.post(
    "/{session_id}/revisions/{revision_id}/revert",
    response_model=SessionDetailResponse,
    summary="Revert session canvas to a prior revision by appending a forward revision",
)
async def revert_session_revision(
    session_id: uuid.UUID,
    revision_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> SessionDetailResponse:
    """Restore a prior revision's document by appending a new forward revision.

    Args:
        session_id: Target session UUID.
        revision_id: Target revision UUID to restore.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Updated session details with the newly committed forward revision.

    Raises:
        AppError: If the target revision is missing or a concurrent write occurred.
    """
    try:
        new_rev = await revert_to_revision(
            db,
            session_id=session.id,
            target_revision_id=revision_id,
        )
    except RevisionMissingError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.SESSION_REVISION_MISSING,
            detail="Target revision not found for this session",
        ) from exc
    except RevisionConflictError as exc:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ErrorCode.SESSION_REVISION_CONFLICT,
            detail="Session document changed while reverting revision",
            params={
                "expected_revision_id": (
                    str(exc.expected_revision_id)
                    if exc.expected_revision_id is not None
                    else None
                ),
                "current_revision_id": (
                    str(exc.current_revision_id)
                    if exc.current_revision_id is not None
                    else None
                ),
            },
        ) from exc

    await db.commit()
    await db.refresh(session)
    await db.refresh(new_rev)
    await publish_revision_updated(get_redis_client(), session.id, new_rev)

    doc = LayerDocument.model_validate(new_rev.document)
    original_doc = await _load_original_document(db, session.id)
    return SessionDetailResponse.from_state(
        session,
        document=doc,
        original_document=original_doc,
        current_revision=new_rev,
        asset_metadata=await _load_asset_metadata(
            db, session.user_id, doc, original_doc
        ),
    )


@router.post(
    "/{session_id}/revisions/{revision_id}/branch",
    response_model=SessionDetailResponse,
    status_code=status.HTTP_201_CREATED,
    summary="Fork a new named branch from a historical revision",
)
async def fork_session_revision_branch(
    session_id: uuid.UUID,
    revision_id: uuid.UUID,
    payload: ForkBranchRequest,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> SessionDetailResponse:
    """Fork a named branch rooted at a clone of ``revision_id`` and switch to it.

    Args:
        session_id: Target session UUID.
        revision_id: Source revision UUID to fork from.
        payload: Branch name and optional summary.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Updated session details pointing to the newly forked branch root.

    Raises:
        AppError: If the branch name is invalid, revision is missing, or a
            conflict occurs.
    """
    try:
        new_rev = await fork_revision_branch(
            db,
            session_id=session.id,
            source_revision_id=revision_id,
            branch_name=payload.branch_name,
            action_summary=payload.action_summary,
        )
    except InvalidBranchNameError as exc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=ErrorCode.REVISION_BRANCH_INVALID,
            detail=str(exc),
        ) from exc
    except RevisionMissingError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.SESSION_REVISION_MISSING,
            detail="Source revision not found for this session",
        ) from exc
    except RevisionConflictError as exc:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ErrorCode.SESSION_REVISION_CONFLICT,
            detail="Session document changed while forking branch",
            params={
                "expected_revision_id": (
                    str(exc.expected_revision_id)
                    if exc.expected_revision_id is not None
                    else None
                ),
                "current_revision_id": (
                    str(exc.current_revision_id)
                    if exc.current_revision_id is not None
                    else None
                ),
            },
        ) from exc

    await db.commit()
    await db.refresh(session)
    await db.refresh(new_rev)
    await publish_revision_updated(get_redis_client(), session.id, new_rev)

    doc = LayerDocument.model_validate(new_rev.document)
    original_doc = await _load_original_document(db, session.id)
    return SessionDetailResponse.from_state(
        session,
        document=doc,
        original_document=original_doc,
        current_revision=new_rev,
        asset_metadata=await _load_asset_metadata(
            db, session.user_id, doc, original_doc
        ),
    )


@router.post(
    "/{session_id}/revisions/{revision_id}/checkout",
    response_model=SessionDetailResponse,
    summary="Checkout a revision or branch without deleting any existing revisions",
)
async def checkout_session_revision(
    session_id: uuid.UUID,
    revision_id: uuid.UUID,
    payload: CheckoutRevisionRequest | None = None,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> SessionDetailResponse:
    """Switch the session's active revision pointer to ``revision_id``.

    Args:
        session_id: Target session UUID.
        revision_id: Target revision UUID to activate.
        payload: Optional optimistic concurrency guard.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Updated session details pointing to the checked-out revision.

    Raises:
        AppError: If the target revision is missing or an optimistic guard fails.
    """
    try:
        checked_out = await checkout_revision(
            db,
            session_id=session.id,
            target_revision_id=revision_id,
            expected_revision_id=(
                payload.expected_revision_id if payload is not None else None
            ),
        )
    except RevisionMissingError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.SESSION_REVISION_MISSING,
            detail="Target revision not found for this session",
        ) from exc
    except RevisionConflictError as exc:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ErrorCode.SESSION_REVISION_CONFLICT,
            detail="Session document changed before checkout could complete",
            params={
                "expected_revision_id": (
                    str(exc.expected_revision_id)
                    if exc.expected_revision_id is not None
                    else None
                ),
                "current_revision_id": (
                    str(exc.current_revision_id)
                    if exc.current_revision_id is not None
                    else None
                ),
            },
        ) from exc

    await db.commit()
    await db.refresh(session)
    await db.refresh(checked_out)
    await publish_revision_updated(get_redis_client(), session.id, checked_out)

    doc = LayerDocument.model_validate(checked_out.document)
    original_doc = await _load_original_document(db, session.id)
    return SessionDetailResponse.from_state(
        session,
        document=doc,
        original_document=original_doc,
        current_revision=checked_out,
        asset_metadata=await _load_asset_metadata(
            db, session.user_id, doc, original_doc
        ),
    )


@router.get("/{session_id}/assets/{asset_id}", response_class=Response)
async def get_session_asset(
    session_id: uuid.UUID,
    asset_id: uuid.UUID,
    revision_id: uuid.UUID | None = None,
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    """Return an owned asset associated with the editing session.

    Args:
        session_id: Target session UUID.
        asset_id: Asset UUID to read.
        revision_id: Optional historical revision whose document applies.
        current_user: Authenticated user.
        db: Database session.

    Raises:
        AppError: If the session or asset is unavailable.
    """
    session = await require_owned_session(
        db, session_id, current_user.id, detail="Session not found"
    )
    allowed_asset_ids = await get_session_allowed_asset_ids(
        db, session, revision_id=revision_id
    )
    if asset_id not in allowed_asset_ids:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Asset not found",
        )
    asset = await db.get(Asset, asset_id)
    if asset is None or asset.user_id != current_user.id:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_NOT_FOUND,
            detail="Asset not found",
        )
    try:
        contents = await storage_service.read_file_bytes(asset.storage_key)
    except FileNotFoundError as exc:
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.ASSET_FILE_MISSING,
            detail="Asset not found",
        ) from exc
    return Response(content=contents, media_type=asset.mime_type)


@router.post(
    "/{session_id}/generate",
    response_model=AsyncJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Trigger asynchronous candidate image generation",
)
async def generate_candidates(
    session_id: uuid.UUID,
    payload: GenerateCandidatesRequest,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> AsyncJobResponse:
    """Enqueue background text-to-image candidate generation job.

    Args:
        session_id: Target session UUID.
        payload: Prompt and count parameters.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Initial queued job metadata and tracking identifier.
    """
    run_id = uuid.uuid4()
    width, height = (
        (payload.width, payload.height)
        if payload.width is not None and payload.height is not None
        else ASPECT_RATIO_DIMENSIONS[payload.aspect_ratio]
    )
    await _reserve_session_execution_slot(db, session.id)
    await _reserve_queue_slot(db, current_user.id)
    tool_run = ToolRun(
        id=run_id,
        session_id=session.id,
        tool_name="generate_image",
        input_params={
            "prompt": payload.prompt,
            "count": payload.count,
            "aspect_ratio": payload.aspect_ratio,
            "width": width,
            "height": height,
            "reference_layer_ids": payload.reference_layer_ids,
        },
        status="queued",
        progress=0,
    )
    db.add(tool_run)
    await db.commit()
    await _publish_run_queued(session.id, run_id, "generate_image")

    job_id = await QueueService.enqueue_tool_job(
        session_id=session.id,
        tool_run_id=run_id,
        tool_name="generate_image",
        input_params=tool_run.input_params or {},
    )

    return AsyncJobResponse(
        tool_run_id=run_id,
        job_id=job_id,
        status="queued",
        message="Candidate image generation task queued",
    )


@router.post(
    "/{session_id}/execute-tool",
    response_model=AsyncJobResponse,
    status_code=status.HTTP_202_ACCEPTED,
    summary="Enqueue an asynchronous vision AI tool execution",
)
async def execute_tool(
    session_id: uuid.UUID,
    payload: ExecuteToolRequest,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> AsyncJobResponse:
    """Enqueue background execution of an AI vision tool.

    Args:
        session_id: Target session UUID.
        payload: Tool name and input parameter dictionary.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Initial queued job response.

    Raises:
        AppError: If the session is not found or not owned by user.
    """
    spec = tool_registry.get(payload.tool_name)
    if spec is None or spec.execution_mode != "ASYNC_WORKER":
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=ErrorCode.REQUEST_VALIDATION_FAILED,
            detail=f"Tool '{payload.tool_name}' is not an asynchronous worker tool",
        )

    try:
        spec.validate_params(payload.input_params)
    except ValidationError as exc:
        raise AppError(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            error_code=ErrorCode.REQUEST_VALIDATION_FAILED,
            detail=f"Invalid parameters for tool '{payload.tool_name}': {exc}",
        ) from exc

    effective_params = dict(payload.input_params)
    if payload.tool_name in {"erase_selection", "replace_selection"} and not (
        effective_params.get("mask_asset_id")
    ):
        selection_redis = (
            get_redis_client()
            if get_redis_client is not queue_svc.get_redis_client
            else get_cache_redis_client()
        )
        mask_id = await resolve_mask_asset_id(
            selection_redis,
            session.id,
            session.current_revision_id,
        )
        if mask_id is None:
            raise AppError(
                status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
                error_code=ErrorCode.SELECTION_REQUIRED,
                detail="An active selection or mask_asset_id is required for this tool",
            )
        effective_params["mask_asset_id"] = str(mask_id)

    run_id = uuid.uuid4()
    await _reserve_session_execution_slot(db, session.id)
    await _reserve_queue_slot(db, current_user.id)
    tool_run = ToolRun(
        id=run_id,
        session_id=session.id,
        tool_name=payload.tool_name,
        input_params=effective_params,
        status="queued",
        progress=0,
    )
    db.add(tool_run)
    await db.commit()
    await _publish_run_queued(session.id, run_id, payload.tool_name)

    job_id = await QueueService.enqueue_tool_job(
        session_id=session.id,
        tool_run_id=run_id,
        tool_name=payload.tool_name,
        input_params=effective_params,
    )

    return AsyncJobResponse(
        tool_run_id=run_id,
        job_id=job_id,
        status="queued",
        message=f"Tool {payload.tool_name} execution queued",
    )


@router.post(
    "/{session_id}/select-candidate",
    response_model=SessionDetailResponse,
    summary="Select a candidate image and mount it as a new canvas revision",
)
async def select_candidate(
    session_id: uuid.UUID,
    payload: SelectCandidateRequest,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> SessionDetailResponse:
    """Select candidate asset and create a new revision mounting the asset.

    Args:
        session_id: Target session UUID.
        payload: Selected asset UUID.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Updated session details with new Revision and Document snapshot.

    Raises:
        AppError: If the session or candidate asset is not found.
    """
    asset = await db.get(Asset, payload.asset_id)
    if (
        asset is None
        or asset.user_id != current_user.id
        or payload.asset_id not in (session.candidate_asset_ids or [])
    ):
        raise AppError(
            status_code=status.HTTP_404_NOT_FOUND,
            error_code=ErrorCode.SESSION_CANDIDATE_NOT_FOUND,
            detail="Selected candidate asset not found",
        )

    # Build new document tree
    if payload.mode == "insert_layer":
        new_doc = await _candidate_insert_document(db, session, asset)
        action_summary = "Inserted candidate image as layer"
        session_asset_id: uuid.UUID | None = None
    else:
        base_layer = LayerNode(
            name="Candidate Image",
            kind="raster",
            role="base",
            asset_id=asset.id,
            z_index=0,
        )
        new_doc = LayerDocument(
            canvas_width=asset.width,
            canvas_height=asset.height,
            active_layer_id=base_layer.id,
            layers=[base_layer],
        )
        action_summary = "Selected candidate image"
        session_asset_id = asset.id

    try:
        new_rev = await commit_revision(
            db,
            session_id=session.id,
            base_revision_id=session.current_revision_id,
            document=new_doc,
            action_summary=action_summary,
        )
    except RevisionConflictError as exc:
        raise AppError(
            status_code=status.HTTP_409_CONFLICT,
            error_code=ErrorCode.SESSION_REVISION_CONFLICT,
            detail="Session document changed while selecting the candidate",
            params={
                "expected_revision_id": (
                    str(exc.expected_revision_id)
                    if exc.expected_revision_id is not None
                    else None
                ),
                "current_revision_id": (
                    str(exc.current_revision_id)
                    if exc.current_revision_id is not None
                    else None
                ),
            },
        ) from exc

    session.source_asset_id = session_asset_id or session.source_asset_id
    await db.commit()
    await db.refresh(session)
    await db.refresh(new_rev)
    await publish_revision_updated(get_redis_client(), session.id, new_rev)

    original_doc = await _load_original_document(db, session.id)
    return SessionDetailResponse.from_state(
        session,
        document=new_doc,
        original_document=original_doc,
        current_revision=new_rev,
        asset_metadata=await _load_asset_metadata(
            db, session.user_id, new_doc, original_doc
        ),
    )


@router.patch(
    "/{session_id}",
    response_model=SessionDetailResponse,
    summary="Update session title or commit updated LayerDocument as a new Revision",
)
async def update_session(
    session_id: uuid.UUID,
    payload: UpdateSessionRequest,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> SessionDetailResponse:
    """Update session title or append a new Revision with updated LayerDocument.

    Args:
        session_id: Target session UUID.
        payload: Update parameters (title, document snapshot, action summary).
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Updated session details with active Revision.

    Raises:
        AppError: If session is not found or not owned by user.
    """
    if payload.title is not None:
        session.title = payload.title

    current_revision: Revision | None = None
    doc: LayerDocument | None = None

    if payload.document is not None:
        base_revision = (
            payload.base_revision_id
            if payload.base_revision_id is not None
            else session.current_revision_id
        )
        if base_revision is not None:
            base_rev = await db.get(Revision, base_revision)
            if base_rev is not None:
                try:
                    validate_locked_layers(
                        LayerDocument.model_validate(base_rev.document),
                        payload.document,
                    )
                except LayerLockedError as exc:
                    raise AppError(
                        status_code=status.HTTP_409_CONFLICT,
                        error_code=ErrorCode.LAYER_LOCKED,
                        detail=str(exc),
                        params={"layer_id": exc.layer_id},
                    ) from exc
        await _validate_document_asset_references(
            db,
            session,
            payload.document,
            base_revision_id=payload.base_revision_id,
        )
        try:
            new_rev = await commit_revision(
                db,
                session_id=session.id,
                base_revision_id=payload.base_revision_id,
                document=payload.document,
                action_summary=payload.action_summary or "Updated document snapshot",
            )
        except RevisionConflictError as exc:
            raise AppError(
                status_code=status.HTTP_409_CONFLICT,
                error_code=ErrorCode.SESSION_REVISION_CONFLICT,
                detail="Session document changed since it was loaded",
                params={
                    "expected_revision_id": (
                        str(exc.expected_revision_id)
                        if exc.expected_revision_id is not None
                        else None
                    ),
                    "current_revision_id": (
                        str(exc.current_revision_id)
                        if exc.current_revision_id is not None
                        else None
                    ),
                },
            ) from exc
        current_revision = new_rev
        doc = payload.document
    elif session.current_revision_id:
        current_revision = await db.get(Revision, session.current_revision_id)
        if current_revision:
            doc = LayerDocument.model_validate(current_revision.document)

    session.updated_at = datetime.now(UTC)
    await db.commit()
    await db.refresh(session)
    if current_revision:
        await db.refresh(current_revision)
        if payload.document is not None:
            await publish_revision_updated(
                get_redis_client(), session.id, current_revision
            )

    original_doc = await _load_original_document(db, session.id)
    return SessionDetailResponse.from_state(
        session,
        document=doc,
        original_document=original_doc,
        current_revision=current_revision,
        asset_metadata=await _load_asset_metadata(
            db, session.user_id, doc, original_doc
        ),
    )


@router.delete(
    "/{session_id}",
    status_code=status.HTTP_204_NO_CONTENT,
    summary="Delete an editing session and all associated revisions",
)
async def delete_session(
    session_id: uuid.UUID,
    session: EditSession = Depends(get_owned_session),
    current_user: User = Depends(get_current_user),
    db: AsyncSession = Depends(get_db_session),
) -> Response:
    """Delete an owned editing session and cascade-remove its revisions.

    Args:
        session_id: Target session UUID.
        session: Owned session resolved from the path.
        current_user: Authenticated user.
        db: Database session.

    Returns:
        Empty HTTP 204 No Content response.
    """
    await db.delete(session)
    await db.commit()
    return Response(status_code=status.HTTP_204_NO_CONTENT)
