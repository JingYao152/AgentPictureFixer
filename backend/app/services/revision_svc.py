"""Atomic revision commits, history listing, branching, checkout, and reverts."""

from __future__ import annotations

from datetime import UTC, datetime
from typing import TYPE_CHECKING
import uuid

from sqlalchemy import func, literal, select
from sqlalchemy.orm import defer

from app.models.revision import Revision
from app.models.session import EditSession
from app.schemas.layer_doc import LayerDocument
from app.schemas.session import BranchSummary, RevisionTreeNode, RevisionTreeResponse

if TYPE_CHECKING:
    from sqlalchemy.ext.asyncio import AsyncSession

REVERT_SUMMARY_PREFIX = "Reverted to revision #"
MAX_BRANCH_NAME_LENGTH = 80


class RevisionConflictError(Exception):
    """Raised when a revision write is based on a stale session revision."""

    def __init__(
        self,
        expected_revision_id: uuid.UUID | None,
        current_revision_id: uuid.UUID | None,
    ) -> None:
        """Initialize the conflict.

        Args:
            expected_revision_id: Base revision supplied by the writer.
            current_revision_id: Revision currently stored on the session.
        """
        super().__init__("Session revision changed before the write was applied")
        self.expected_revision_id = expected_revision_id
        self.current_revision_id = current_revision_id


class RevisionMissingError(LookupError):
    """Raised when a requested revision does not exist in the target session."""


class NoPriorRevisionError(ValueError):
    """Raised when attempting to undo past the initial revision or branch root."""


class InvalidBranchNameError(ValueError):
    """Raised when a requested branch name is blank or exceeds length limits."""


def normalize_branch_name(branch_name: str) -> str:
    """Validate and normalize a user-supplied revision branch name.

    Args:
        branch_name: Raw branch name string.

    Returns:
        Trimmed, validated branch name.

    Raises:
        InvalidBranchNameError: If the name contains control characters, is
            blank, or exceeds 80 characters.
    """
    if any(ord(ch) < 32 or ord(ch) == 127 for ch in branch_name):
        raise InvalidBranchNameError("Branch name must not contain control characters")
    cleaned = branch_name.strip()
    if not cleaned:
        raise InvalidBranchNameError("Branch name must not be empty or whitespace")
    if len(cleaned) > MAX_BRANCH_NAME_LENGTH:
        raise InvalidBranchNameError(
            f"Branch name must not exceed {MAX_BRANCH_NAME_LENGTH} characters"
        )
    return cleaned


async def list_revisions(db: AsyncSession, session_id: uuid.UUID) -> list[Revision]:
    """List all revisions for a session ordered newest first.

    Args:
        db: Active database session.
        session_id: Target session UUID.

    Returns:
        Revisions ordered by descending revision number and creation time.
    """
    result = await db.execute(
        select(Revision)
        .where(Revision.session_id == session_id)
        .order_by(Revision.revision_number.desc(), Revision.created_at.desc())
    )
    return list(result.scalars().all())


async def list_revisions_metadata(
    db: AsyncSession, session_id: uuid.UUID
) -> list[Revision]:
    """List all revisions for a session without loading JSONB document payloads.

    Args:
        db: Active database session.
        session_id: Target session UUID.

    Returns:
        Revisions with ``Revision.document`` deferred, ordered newest first.
    """
    result = await db.execute(
        select(Revision)
        .options(defer(Revision.document))
        .where(Revision.session_id == session_id)
        .order_by(Revision.revision_number.desc(), Revision.created_at.desc())
    )
    return list(result.scalars().all())


async def list_recent_revision_summaries(
    db: AsyncSession,
    session_id: uuid.UUID,
    *,
    limit: int = 5,
) -> list[Revision]:
    """List the most recent revision metadata rows without JSONB documents.

    Args:
        db: Active database session.
        session_id: Target session UUID.
        limit: Maximum number of recent revisions to return.

    Returns:
        Up to ``limit`` revisions with ``Revision.document`` deferred.
    """
    result = await db.execute(
        select(Revision)
        .options(defer(Revision.document))
        .where(Revision.session_id == session_id)
        .order_by(Revision.revision_number.desc(), Revision.created_at.desc())
        .limit(max(1, limit))
    )
    return list(result.scalars().all())


def _parse_reverted_revision_number(action_summary: str | None) -> int | None:
    """Extract the target revision number from a revert action summary.

    Args:
        action_summary: Revision action summary string.

    Returns:
        Parsed revision number, or None when not a revert summary.
    """
    if not action_summary or not action_summary.startswith(REVERT_SUMMARY_PREFIX):
        return None
    suffix = action_summary[len(REVERT_SUMMARY_PREFIX) :].strip()
    digits: list[str] = []
    for ch in suffix:
        if ch.isdigit():
            digits.append(ch)
        else:
            break
    return int("".join(digits)) if digits else None


def _effective_revision(
    revision: Revision,
    by_number: dict[int, Revision],
    *,
    active_branch: str | None = None,
) -> Revision:
    """Follow revert summaries back to the underlying non-revert revision.

    Stays within ``active_branch`` when provided so implicit undo never jumps
    across branch boundaries, and stops at ``is_branch_root`` nodes.

    Args:
        revision: Starting revision node.
        by_number: Mapping of revision numbers to Revision rows in the session.
        active_branch: Optional branch name confining traversal.

    Returns:
        The resolved effective revision node.
    """
    visited: set[uuid.UUID] = set()
    current = revision
    branch_scope = active_branch or (revision.branch_name or "main")
    while current.id not in visited:
        visited.add(current.id)
        if current.is_branch_root:
            break
        target_number = _parse_reverted_revision_number(current.action_summary)
        if target_number is None:
            break
        target = by_number.get(target_number)
        if target is None:
            break
        if (target.branch_name or "main") != branch_scope:
            break
        current = target
    return current


async def revert_to_revision(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    target_revision_id: uuid.UUID | None = None,
    target_revision_number: int | None = None,
) -> Revision:
    """Restore a prior revision's document by appending a new forward revision.

    When neither ``target_revision_id`` nor ``target_revision_number`` is
    supplied, resolves the parent of the current effective revision within the
    active branch, stopping cleanly at ``is_branch_root=True`` so implicit undo
    never crosses branches. Explicit target reverts clone the target document
    as a new forward revision appended to the currently active branch.

    Args:
        db: Active database session.
        session_id: Session receiving the forward revert revision.
        target_revision_id: Explicit revision UUID to restore.
        target_revision_number: Explicit revision number to restore.

    Returns:
        The newly committed forward revision.

    Raises:
        LookupError: The session does not exist.
        RevisionMissingError: The target or current revision is missing or
            belongs to another session.
        NoPriorRevisionError: The session is already at its initial revision or
            active branch root.
    """
    session = await db.get(
        EditSession,
        session_id,
        with_for_update=True,
        populate_existing=True,
    )
    if session is None:
        raise LookupError(f"Session {session_id} not found")

    target: Revision | None = None
    if target_revision_id is not None:
        candidate = await db.get(Revision, target_revision_id)
        if candidate is None or candidate.session_id != session_id:
            raise RevisionMissingError(
                f"Revision {target_revision_id} not found for session {session_id}"
            )
        target = candidate
    else:
        revisions = await list_revisions_metadata(db, session_id)
        by_id = {rev.id: rev for rev in revisions}
        by_number = {rev.revision_number: rev for rev in revisions}

        target_meta: Revision | None
        if target_revision_number is not None:
            target_meta = by_number.get(target_revision_number)
            if target_meta is None:
                raise RevisionMissingError(
                    f"Revision #{target_revision_number} not found "
                    f"for session {session_id}"
                )
        else:
            if session.current_revision_id is None:
                raise NoPriorRevisionError("Session has no active revision to revert")
            current_rev = by_id.get(session.current_revision_id)
            if current_rev is None:
                raise RevisionMissingError(
                    f"Current revision {session.current_revision_id} not found "
                    f"for session {session_id}"
                )
            active_branch = current_rev.branch_name or "main"
            effective = _effective_revision(
                current_rev, by_number, active_branch=active_branch
            )
            if effective.is_branch_root:
                raise NoPriorRevisionError(
                    "Already at branch root; use checkout or explicit revert "
                    "to switch branches"
                )
            if effective.parent_revision_id is None:
                raise NoPriorRevisionError(
                    "Already at initial revision; nothing to revert"
                )
            parent = by_id.get(effective.parent_revision_id)
            if parent is None:
                raise RevisionMissingError(
                    f"Parent revision {effective.parent_revision_id} not found "
                    f"for session {session_id}"
                )
            if (parent.branch_name or "main") != active_branch:
                raise NoPriorRevisionError(
                    "Reached branch boundary; use checkout or explicit revert "
                    "to switch branches"
                )
            target_meta = _effective_revision(
                parent, by_number, active_branch=active_branch
            )

        loaded_target = await db.get(
            Revision,
            target_meta.id,
            populate_existing=True,
        )
        if loaded_target is None or loaded_target.session_id != session_id:
            raise RevisionMissingError(
                f"Revision {target_meta.id} not found for session {session_id}"
            )
        target = loaded_target

    target_doc = LayerDocument.model_validate(target.document)
    return await commit_revision(
        db,
        session_id=session_id,
        base_revision_id=session.current_revision_id,
        document=target_doc,
        action_summary=f"{REVERT_SUMMARY_PREFIX}{target.revision_number}",
    )


async def commit_revision(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    base_revision_id: uuid.UUID | None,
    document: LayerDocument,
    action_summary: str,
    branch_name: str | None = None,
    is_branch_root: bool = False,
    parent_revision_id_override: uuid.UUID | None = None,
) -> Revision:
    """Persist a new revision only when the session is still at the base revision.

    The session row is locked for the duration of the write, and the next
    monotonic revision number is allocated via ``MAX(revision_number) + 1``
    across the entire session so edits after checking out a historical revision
    never collide with ``uq_revisions_session_revision_number``.

    Args:
        db: Active database session.
        session_id: Session receiving the revision.
        base_revision_id: Revision the new document was derived from.
        document: New document snapshot.
        action_summary: Human-readable summary of the change.
        branch_name: Optional explicit branch name; defaults to current branch.
        is_branch_root: Whether this revision marks the root of a forked branch.
        parent_revision_id_override: Optional parent revision UUID when forking.

    Returns:
        The newly created revision.

    Raises:
        RevisionConflictError: The session advanced past ``base_revision_id``.
        LookupError: The session does not exist.
    """
    session = await db.get(
        EditSession,
        session_id,
        with_for_update=True,
        populate_existing=True,
    )
    if session is None:
        raise LookupError(f"Session {session_id} not found")

    current_revision_id = session.current_revision_id
    if current_revision_id != base_revision_id:
        raise RevisionConflictError(base_revision_id, current_revision_id)

    current_revision: Revision | None = None
    if current_revision_id is not None:
        current_revision = await db.get(Revision, current_revision_id)
        if current_revision is None:
            raise LookupError(
                f"Current revision {current_revision_id} not found "
                f"for session {session_id}"
            )

    max_result = await db.execute(
        select(func.coalesce(func.max(Revision.revision_number), -1)).where(
            Revision.session_id == session.id
        )
    )
    next_number = int(max_result.scalar_one()) + 1

    resolved_branch = (
        branch_name
        if branch_name is not None
        else (
            current_revision.branch_name
            if current_revision is not None and current_revision.branch_name
            else "main"
        )
    )
    resolved_parent = (
        parent_revision_id_override
        if parent_revision_id_override is not None
        else current_revision_id
    )

    new_revision = Revision(
        id=uuid.uuid4(),
        session_id=session.id,
        revision_number=next_number,
        parent_revision_id=resolved_parent,
        branch_name=resolved_branch,
        is_branch_root=is_branch_root,
        document=document.model_dump(mode="json"),
        action_summary=action_summary,
        created_at=datetime.now(UTC),
    )
    db.add(new_revision)
    await db.flush()

    session.current_revision_id = new_revision.id
    session.updated_at = datetime.now(UTC)
    return new_revision


async def fork_revision_branch(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    source_revision_id: uuid.UUID,
    branch_name: str,
    action_summary: str | None = None,
) -> Revision:
    """Fork a new named branch from an existing revision in the session.

    Clones the source revision's document into a new branch-root revision
    with ``parent_revision_id = source_revision_id`` and switches
    ``session.current_revision_id`` to the newly created branch root.

    Args:
        db: Active database session.
        session_id: Target session UUID.
        source_revision_id: Revision UUID to fork from.
        branch_name: Name for the new branch.
        action_summary: Optional summary override.

    Returns:
        The newly created branch-root revision.

    Raises:
        InvalidBranchNameError: If the branch name is invalid, reserved, or
            already exists in the session.
        LookupError: If the session does not exist.
        RevisionMissingError: If ``source_revision_id`` is not in the session.
    """
    clean_name = normalize_branch_name(branch_name)
    if clean_name == "main":
        raise InvalidBranchNameError("Cannot fork a new branch named 'main'")
    session = await db.get(
        EditSession,
        session_id,
        with_for_update=True,
        populate_existing=True,
    )
    if session is None:
        raise LookupError(f"Session {session_id} not found")

    duplicate_stmt = (
        select(literal(1))
        .select_from(Revision)
        .where(
            Revision.session_id == session_id,
            Revision.branch_name == clean_name,
        )
        .limit(1)
    )
    if await db.scalar(duplicate_stmt) is not None:
        raise InvalidBranchNameError(
            f"Branch '{clean_name}' already exists in this session"
        )

    source_revision = await db.get(Revision, source_revision_id)
    if source_revision is None or source_revision.session_id != session_id:
        raise RevisionMissingError(
            f"Revision {source_revision_id} not found for session {session_id}"
        )

    cloned_doc = LayerDocument.model_validate(source_revision.document)
    summary = (
        action_summary.strip()
        if action_summary and action_summary.strip()
        else f"Branched '{clean_name}' from revision #{source_revision.revision_number}"
    )
    return await commit_revision(
        db,
        session_id=session_id,
        base_revision_id=session.current_revision_id,
        document=cloned_doc,
        action_summary=summary,
        branch_name=clean_name,
        is_branch_root=True,
        parent_revision_id_override=source_revision.id,
    )


async def checkout_revision(
    db: AsyncSession,
    *,
    session_id: uuid.UUID,
    target_revision_id: uuid.UUID,
    expected_revision_id: uuid.UUID | None = None,
) -> Revision:
    """Switch the session's active revision pointer without deleting any revisions.

    Args:
        db: Active database session.
        session_id: Target session UUID.
        target_revision_id: Revision UUID to make active.
        expected_revision_id: Optional optimistic concurrency check.

    Returns:
        The checked-out revision.

    Raises:
        LookupError: If the session does not exist.
        RevisionConflictError: If ``expected_revision_id`` is stale.
        RevisionMissingError: If ``target_revision_id`` is not in the session.
    """
    session = await db.get(
        EditSession,
        session_id,
        with_for_update=True,
        populate_existing=True,
    )
    if session is None:
        raise LookupError(f"Session {session_id} not found")

    if (
        expected_revision_id is not None
        and session.current_revision_id != expected_revision_id
    ):
        raise RevisionConflictError(expected_revision_id, session.current_revision_id)

    target = await db.get(Revision, target_revision_id)
    if target is None or target.session_id != session_id:
        raise RevisionMissingError(
            f"Revision {target_revision_id} not found for session {session_id}"
        )

    session.current_revision_id = target.id
    session.updated_at = datetime.now(UTC)
    return target


async def get_revision_tree(
    db: AsyncSession,
    session: EditSession,
) -> RevisionTreeResponse:
    """Build the full DAG representation of revisions and branches for a session.

    Args:
        db: Active database session.
        session: Owned edit session.

    Returns:
        Structured version tree with branch summaries and child links.
    """
    revisions = await list_revisions_metadata(db, session.id)
    ordered = sorted(revisions, key=lambda rev: (rev.revision_number, rev.created_at))

    children_map: dict[uuid.UUID, list[uuid.UUID]] = {rev.id: [] for rev in ordered}
    by_id: dict[uuid.UUID, Revision] = {rev.id: rev for rev in ordered}
    for rev in ordered:
        parent_id = rev.parent_revision_id
        if parent_id is not None and parent_id in children_map:
            children_map[parent_id].append(rev.id)

    active_rev = (
        by_id.get(session.current_revision_id)
        if session.current_revision_id is not None
        else None
    )
    active_branch = (
        active_rev.branch_name
        if active_rev is not None and active_rev.branch_name
        else "main"
    )

    branch_groups: dict[str, list[Revision]] = {}
    for rev in ordered:
        bname = rev.branch_name or "main"
        branch_groups.setdefault(bname, []).append(rev)

    branches: list[BranchSummary] = []
    for bname, revs in branch_groups.items():
        root_rev = next((r for r in revs if r.is_branch_root), revs[0])
        head_rev = revs[-1]
        branches.append(
            BranchSummary(
                name=bname,
                head_revision_id=head_rev.id,
                head_revision_number=head_rev.revision_number,
                root_revision_id=root_rev.id,
                revision_count=len(revs),
                is_active=(bname == active_branch),
            )
        )

    nodes = [
        RevisionTreeNode(
            id=rev.id,
            revision_number=rev.revision_number,
            parent_revision_id=rev.parent_revision_id,
            branch_name=rev.branch_name or "main",
            is_branch_root=bool(rev.is_branch_root),
            action_summary=rev.action_summary,
            preview_asset_id=rev.preview_asset_id,
            created_at=rev.created_at,
            children_ids=children_map[rev.id],
        )
        for rev in ordered
    ]

    return RevisionTreeResponse(
        active_revision_id=session.current_revision_id,
        active_branch=active_branch,
        branches=branches,
        nodes=nodes,
    )
