"""Pydantic schemas for edit session management."""

from __future__ import annotations

from datetime import datetime
from typing import TYPE_CHECKING, Any, Literal
import uuid

from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator

from app.schemas.layer_doc import LayerDocument

if TYPE_CHECKING:
    from app.models.revision import Revision
    from app.models.session import EditSession

# Provider-safe dimensions for each supported ratio (long edge 1024, multiple of 8).
ASPECT_RATIO_DIMENSIONS: dict[str, tuple[int, int]] = {
    "1:1": (1024, 1024),
    "4:3": (1024, 768),
    "3:4": (768, 1024),
    "16:9": (1024, 576),
    "9:16": (576, 1024),
    "4:5": (816, 1024),
    "5:4": (1024, 816),
}


class CreateSessionRequest(BaseModel):
    """Payload to initiate a new canvas editing session."""

    model_config = ConfigDict(extra="forbid")

    title: str = Field(
        default="Untitled Studio Session",
        max_length=255,
        description="Session title",
    )
    source_asset_id: uuid.UUID | None = Field(
        default=None, description="Optional base asset UUID to initialize canvas"
    )
    canvas_width: int = Field(
        default=1080, gt=0, le=8192, description="Initial canvas width in pixels"
    )
    canvas_height: int = Field(
        default=1080, gt=0, le=8192, description="Initial canvas height in pixels"
    )


class RevisionSummary(BaseModel):
    """Summary of a specific canvas revision node."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Unique revision UUID")
    revision_number: int = Field(description="Sequential revision sequence number")
    parent_revision_id: uuid.UUID | None = Field(
        default=None, description="Parent revision UUID"
    )
    branch_name: str = Field(
        default="main", description="Branch name this revision belongs to"
    )
    is_branch_root: bool = Field(
        default=False,
        description="Whether this revision marks the root of a forked branch",
    )
    action_summary: str | None = Field(
        default=None, description="Human readable action summary"
    )
    preview_asset_id: uuid.UUID | None = Field(
        default=None, description="Preview asset UUID"
    )
    created_at: datetime = Field(description="Revision creation timestamp")

    @field_validator("branch_name", mode="before")
    @classmethod
    def _default_branch_name(cls, value: object) -> str:
        """Normalize unset in-memory ORM defaults to 'main'.

        Returns:
            Normalized branch name string.
        """
        if value is None:
            return "main"
        return str(value)

    @field_validator("is_branch_root", mode="before")
    @classmethod
    def _default_is_branch_root(cls, value: object) -> bool:
        """Normalize unset in-memory ORM defaults to False.

        Returns:
            Normalized branch root flag.
        """
        if value is None:
            return False
        return bool(value)


class ForkBranchRequest(BaseModel):
    """Payload to fork a new named branch from a historical revision."""

    model_config = ConfigDict(extra="forbid")

    branch_name: str = Field(
        max_length=80, description="Name for the newly forked revision branch"
    )
    action_summary: str | None = Field(
        default=None,
        max_length=255,
        description="Optional human readable summary for the branch root revision",
    )


class CheckoutRevisionRequest(BaseModel):
    """Optional optimistic concurrency guard when checking out a revision."""

    model_config = ConfigDict(extra="forbid")

    expected_revision_id: uuid.UUID | None = Field(
        default=None,
        description="Optional expected active revision UUID before switching",
    )


class BranchSummary(BaseModel):
    """Summary metadata for one branch in a session's revision tree."""

    model_config = ConfigDict(extra="forbid")

    name: str = Field(description="Branch name")
    head_revision_id: uuid.UUID = Field(
        description="Latest revision UUID belonging to this branch"
    )
    head_revision_number: int = Field(
        description="Latest revision number belonging to this branch"
    )
    root_revision_id: uuid.UUID = Field(
        description="Root revision UUID of this branch"
    )
    revision_count: int = Field(
        description="Total number of revisions on this branch"
    )
    is_active: bool = Field(
        description="Whether the session's active revision belongs to this branch"
    )


class RevisionTreeNode(RevisionSummary):
    """Revision node enriched with child revision links for DAG rendering."""

    children_ids: list[uuid.UUID] = Field(
        default_factory=list,
        description="Child revision UUIDs derived from this node",
    )


class RevisionTreeResponse(BaseModel):
    """Full version tree DAG for an editing session."""

    model_config = ConfigDict(extra="forbid")

    active_revision_id: uuid.UUID | None = Field(
        default=None, description="Currently checked-out revision UUID"
    )
    active_branch: str = Field(
        default="main", description="Branch name of the active revision"
    )
    branches: list[BranchSummary] = Field(
        default_factory=list, description="All branches present in the session"
    )
    nodes: list[RevisionTreeNode] = Field(
        default_factory=list,
        description="All revision nodes ordered oldest to newest",
    )


class AssetMetadata(BaseModel):
    """Renderable metadata for an asset referenced by a document layer."""

    model_config = ConfigDict(extra="forbid")

    id: uuid.UUID = Field(description="Asset UUID")
    blurhash: str | None = Field(default=None, description="BlurHash placeholder")
    width: int | None = Field(default=None, description="Asset pixel width")
    height: int | None = Field(default=None, description="Asset pixel height")


class RevisionDetailResponse(BaseModel):
    """Read-only snapshot of one saved revision for comparison."""

    model_config = ConfigDict(extra="forbid")

    revision: RevisionSummary = Field(description="Revision summary")
    document: LayerDocument = Field(description="Revision LayerDocument snapshot")
    asset_metadata: list[AssetMetadata] = Field(
        default_factory=lambda: list[AssetMetadata](),
        description="Assets referenced by this revision's document",
    )


class SessionDetailResponse(BaseModel):
    """Detailed edit session state with current document snapshot."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Unique session UUID")
    user_id: uuid.UUID = Field(description="Owner user UUID")
    title: str = Field(description="Session title")
    source_asset_id: uuid.UUID | None = Field(
        default=None, description="Source base asset UUID"
    )
    current_revision_id: uuid.UUID | None = Field(
        default=None, description="Currently active revision UUID"
    )
    candidate_asset_ids: list[uuid.UUID] = Field(
        default_factory=lambda: list[uuid.UUID](),
        description="List of candidate generation assets",
    )
    created_at: datetime = Field(description="Session creation timestamp")
    updated_at: datetime = Field(description="Session last update timestamp")
    current_revision: RevisionSummary | None = Field(
        default=None, description="Current revision summary"
    )
    document: LayerDocument | None = Field(
        default=None, description="Active LayerDocument tree snapshot"
    )
    original_document: LayerDocument | None = Field(
        default=None,
        description="Revision 0 LayerDocument snapshot used by Compare",
    )
    asset_metadata: list[AssetMetadata] = Field(
        default_factory=lambda: list[AssetMetadata](),
        description="Assets referenced by the current and original documents",
    )

    @classmethod
    def from_state(
        cls,
        session: EditSession,
        *,
        document: LayerDocument | None,
        original_document: LayerDocument | None,
        current_revision: Revision | None,
        asset_metadata: list[AssetMetadata],
    ) -> SessionDetailResponse:
        """Build a session detail response from persisted session state.

        Args:
            session: Session ORM entity with refreshed timestamps.
            document: Active LayerDocument snapshot.
            original_document: Revision 0 document used by Compare.
            current_revision: Active Revision entity, if any.
            asset_metadata: Metadata for assets referenced by the documents.

        Returns:
            Wire-ready session detail response.
        """
        return cls(
            id=session.id,
            user_id=session.user_id,
            title=session.title,
            source_asset_id=session.source_asset_id,
            current_revision_id=session.current_revision_id,
            candidate_asset_ids=session.candidate_asset_ids,
            created_at=session.created_at,
            updated_at=session.updated_at,
            current_revision=(
                RevisionSummary.model_validate(current_revision)
                if current_revision is not None
                else None
            ),
            document=document,
            original_document=original_document,
            asset_metadata=asset_metadata,
        )


class SessionListItem(BaseModel):
    """Compact edit session item for session list view."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Unique session UUID")
    title: str = Field(description="Session title")
    source_asset_id: uuid.UUID | None = Field(
        default=None, description="Source base asset UUID"
    )
    current_revision_id: uuid.UUID | None = Field(
        default=None, description="Currently active revision UUID"
    )
    preview_url: str | None = Field(
        default=None, description="Preview URL or thumbnail link"
    )
    blurhash: str | None = Field(
        default=None, description="Blurhash placeholder string"
    )
    created_at: datetime = Field(description="Session creation timestamp")
    updated_at: datetime = Field(description="Session last update timestamp")


class AssetResponse(BaseModel):
    """Storage asset metadata for images, masks, and generated outputs."""

    model_config = ConfigDict(from_attributes=True, extra="forbid")

    id: uuid.UUID = Field(description="Unique asset UUID")
    user_id: uuid.UUID = Field(description="Owner user UUID")
    storage_key: str = Field(description="Storage key path")
    mime_type: str = Field(description="MIME media type")
    width: int = Field(description="Width in pixels")
    height: int = Field(description="Height in pixels")
    file_size: int = Field(description="File size in bytes")
    has_alpha: bool = Field(description="Whether asset has an alpha channel")
    blurhash: str | None = Field(default=None, description="Compact blurhash string")
    created_at: datetime = Field(description="Creation timestamp")


class UpdateSessionRequest(BaseModel):
    """Request payload to update session metadata or document snapshot."""

    model_config = ConfigDict(extra="forbid")

    title: str | None = Field(
        default=None, max_length=255, description="New session title"
    )
    document: LayerDocument | None = Field(
        default=None,
        description="Updated LayerDocument tree to persist as new Revision",
    )
    base_revision_id: uuid.UUID | None = Field(
        default=None,
        description="Revision the document was derived from; required with document",
    )
    action_summary: str | None = Field(
        default=None, description="Human readable summary of changes"
    )

    @model_validator(mode="after")
    def _require_base_revision_with_document(self) -> UpdateSessionRequest:
        """Require a base revision whenever a document update is submitted.

        Returns:
            The validated request.

        Raises:
            ValueError: The document is present without a base revision.
        """
        if self.document is not None and self.base_revision_id is None:
            raise ValueError("base_revision_id is required when document is provided")
        return self


class GenerateCandidatesRequest(BaseModel):
    """Request payload to trigger AI candidate image generation."""

    model_config = ConfigDict(extra="forbid")

    prompt: str = Field(
        min_length=1, max_length=1000, description="Generation text prompt"
    )
    count: int = Field(default=4, ge=1, le=8, description="Number of candidate images")
    aspect_ratio: str = Field(default="1:1", description="Target aspect ratio")
    width: int | None = Field(
        default=None, ge=64, le=2048, description="Explicit output width in pixels"
    )
    height: int | None = Field(
        default=None, ge=64, le=2048, description="Explicit output height in pixels"
    )
    reference_layer_ids: list[str] = Field(
        default_factory=list,
        max_length=4,
        description="Canvas layer IDs passed as visual references (up to 4)",
    )

    @field_validator("aspect_ratio")
    @classmethod
    def _validate_aspect_ratio(cls, value: str) -> str:
        """Reject ratios outside the supported set before enqueueing work.

        Args:
            value: Requested aspect ratio string.

        Returns:
            The validated aspect ratio.

        Raises:
            ValueError: If the ratio is not in the supported set.
        """
        if value not in ASPECT_RATIO_DIMENSIONS:
            raise ValueError(f"Unsupported aspect ratio: {value}")
        return value

    @model_validator(mode="after")
    def _require_complete_dimensions(self) -> GenerateCandidatesRequest:
        """Require explicit dimensions to be supplied together.

        Returns:
            The validated request.

        Raises:
            ValueError: If only one explicit dimension is supplied.
        """
        if (self.width is None) != (self.height is None):
            raise ValueError("width and height must be provided together")
        return self


class ExecuteToolRequest(BaseModel):
    """Request payload to dispatch an asynchronous vision tool execution."""

    model_config = ConfigDict(extra="forbid")

    tool_name: str = Field(description="Registered tool identifier string")
    input_params: dict[str, Any] = Field(
        default_factory=dict, description="Arbitrary tool input parameters"
    )


class AsyncJobResponse(BaseModel):
    """Initial response returned upon accepting an asynchronous worker task."""

    model_config = ConfigDict(extra="forbid")

    tool_run_id: uuid.UUID = Field(description="Unique tool execution run ID")
    job_id: str = Field(description="Confirmed ARQ job ID matching tool_run_id")
    status: str = Field(default="queued", description="Initial queued execution status")
    message: str = Field(
        default="Job queued successfully", description="Status message"
    )


class SelectCandidateRequest(BaseModel):
    """Payload to select an image from candidates and apply it to the session canvas."""

    model_config = ConfigDict(extra="forbid")

    asset_id: uuid.UUID = Field(description="Selected candidate asset UUID")
    mode: Literal["replace", "insert_layer"] = Field(
        default="replace",
        description="Replace the canvas base or insert the candidate as a new layer",
    )
