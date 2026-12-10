"""Unit tests for SQLAlchemy 2.0 ORM models and schema relationships."""

from __future__ import annotations

import uuid

from sqlalchemy import UniqueConstraint, inspect

from app.models import (
    AgentMessage,
    Asset,
    Base,
    EditSession,
    ExecutionPlan,
    Revision,
    ToolRun,
    User,
)


def test_models_metadata_registered() -> None:
    """Verify that all 7 models are registered under Base.metadata."""
    tables = Base.metadata.tables.keys()
    expected_tables = {
        "users",
        "assets",
        "edit_sessions",
        "revisions",
        "execution_plans",
        "tool_runs",
        "agent_messages",
    }
    assert expected_tables.issubset(tables)


def test_user_asset_session_instantiation() -> None:
    """Verify in-memory model instantiation and defaults."""
    user_id = uuid.uuid4()
    user = User(
        id=user_id,
        email="creator@apple.com",
        password_hash="mock_bcrypt_hash",
    )
    assert user.id == user_id

    asset = Asset(
        user_id=user.id,
        storage_key="users/123/canvas.png",
        mime_type="image/png",
        width=1920,
        height=1080,
        file_size=2048500,
        has_alpha=True,
        blurhash="L6PZfSi_.AyE_3t7t7R**0o#DgR4",
    )
    assert asset.blurhash == "L6PZfSi_.AyE_3t7t7R**0o#DgR4"
    assert asset.has_alpha is True

    session = EditSession(
        user_id=user.id,
        title="Portrait Retouching",
        source_asset_id=asset.id,
        candidate_asset_ids=[],
    )
    assert session.title == "Portrait Retouching"
    assert session.candidate_asset_ids == []


def test_revision_and_plan_relationships() -> None:
    """Verify Revision and ExecutionPlan metadata definitions."""
    session_id = uuid.uuid4()
    parent_rev_id = uuid.uuid4()

    rev = Revision(
        session_id=session_id,
        revision_number=1,
        parent_revision_id=parent_rev_id,
        document={"canvas_width": 1920, "canvas_height": 1080, "layers": []},
        action_summary="Remove background + Auto tone",
    )
    assert rev.revision_number == 1
    assert rev.parent_revision_id == parent_rev_id
    assert rev.document["canvas_width"] == 1920

    plan = ExecutionPlan(
        session_id=session_id,
        base_revision_id=rev.id,
        started_revision_id=rev.id,
        completed_revision_id=None,
        user_prompt="Remove background, rotate 90 degrees",
        status="pending_confirm",
        verify_status="none",
        verify_round=0,
        dag_steps=[
            {"step_id": 1, "tool": "remove_background", "depends_on": []},
            {"step_id": 2, "tool": "rotate_layer", "depends_on": [1]},
        ],
    )
    assert plan.status == "pending_confirm"
    assert plan.started_revision_id == rev.id
    assert plan.verify_status == "none"
    assert plan.verify_round == 0
    assert len(plan.dag_steps) == 2

    message = AgentMessage(
        session_id=session_id,
        role="assistant",
        content="Planned 2 steps.",
        plan_id=plan.id,
        revision_id=rev.id,
        meta={"mode": "plan"},
    )
    assert message.role == "assistant"
    assert message.plan_id == plan.id
    assert message.revision_id == rev.id
    assert message.meta == {"mode": "plan"}

    tool_run = ToolRun(
        id=uuid.uuid4(),
        plan_id=plan.id,
        session_id=session_id,
        tool_name="remove_background",
        input_params={"layer_id": "layer_01"},
        status="queued",
        progress=0,
    )
    assert tool_run.tool_name == "remove_background"
    assert tool_run.progress == 0


def test_orm_relationship_definitions() -> None:
    """Inspect SQLAlchemy mapper relationships to ensure integrity."""
    session_mapper = inspect(EditSession)
    assert "user" in session_mapper.relationships
    assert "revisions" in session_mapper.relationships
    assert "source_asset" in session_mapper.relationships
    assert "current_revision" in session_mapper.relationships
    assert "plans" in session_mapper.relationships
    assert "tool_runs" in session_mapper.relationships
    assert "messages" in session_mapper.relationships

    message_mapper = inspect(AgentMessage)
    assert "session" in message_mapper.relationships
    assert "plan" in message_mapper.relationships
    assert "revision" in message_mapper.relationships

    user_mapper = inspect(User)
    assert "assets" in user_mapper.relationships
    assert "sessions" in user_mapper.relationships


def test_scale_indexes_and_revision_constraints_aligned() -> None:
    """ORM metadata reflects all 6 scale index groups and Revision unique constraint."""
    tables = Base.metadata.tables

    rev_table = tables["revisions"]
    unique_names = {
        constraint.name
        for constraint in rev_table.constraints
        if isinstance(constraint, UniqueConstraint)
    }
    assert "uq_revisions_session_revision_number" in unique_names
    rev_indexes = {idx.name for idx in rev_table.indexes}
    assert "ix_revisions_session_branch" in rev_indexes
    assert "ix_revisions_session_id" not in rev_indexes

    session_indexes = {idx.name for idx in tables["edit_sessions"].indexes}
    assert "ix_edit_sessions_user_updated_desc" in session_indexes

    tool_run_table = tables["tool_runs"]
    tool_run_indexes = {idx.name for idx in tool_run_table.indexes}
    assert "ix_tool_runs_session_active_created" in tool_run_indexes
    assert "ix_tool_runs_user_created_desc" in tool_run_indexes
    for col_name in ("user_id", "estimated_cost", "duration_ms", "provider_source"):
        assert col_name in tool_run_table.columns

    plan_indexes = {idx.name for idx in tables["execution_plans"].indexes}
    assert "ix_execution_plans_session_created_id_desc" in plan_indexes

    batch_job_indexes = {idx.name for idx in tables["batch_jobs"].indexes}
    assert "ix_batch_jobs_user_created_desc" in batch_job_indexes
    assert "ix_batch_jobs_user_active" in batch_job_indexes

    batch_item_indexes = {
        str(idx.name): idx for idx in tables["batch_job_items"].indexes
    }
    assert "uq_batch_job_items_job_item_index" in batch_item_indexes
    assert batch_item_indexes["uq_batch_job_items_job_item_index"].unique is True
