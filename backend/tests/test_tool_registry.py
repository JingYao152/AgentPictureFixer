"""Tool parameter tests for reference-conditioned generative tools."""

from __future__ import annotations

from pydantic import ValidationError
import pytest

from app.agent.validator import PlanValidationError, validate_dag_plan
from app.schemas.plan import DAGStep
from app.tools import tool_registry


@pytest.mark.parametrize(
    ("tool_name", "params"),
    [
        ("generate_image", {"prompt": "catalog scene"}),
        ("replace_selection", {"layer_id": "layer_1", "prompt": "hand"}),
        ("replace_background", {"layer_id": "layer_1", "prompt": "beach"}),
    ],
)
def test_generative_tools_accept_four_reference_layers(
    tool_name: str, params: dict[str, object]
) -> None:
    """Every reference-capable tool validates up to four layer ids."""
    spec = tool_registry.get_required(tool_name)

    validated = spec.validate_params(
        {**params, "reference_layer_ids": ["a", "b", "c", "d"]}
    )

    assert validated.model_dump()["reference_layer_ids"] == ["a", "b", "c", "d"]


@pytest.mark.parametrize(
    ("tool_name", "params"),
    [
        ("generate_image", {"prompt": "catalog scene"}),
        ("replace_selection", {"layer_id": "layer_1", "prompt": "hand"}),
        ("replace_background", {"layer_id": "layer_1", "prompt": "beach"}),
    ],
)
def test_generative_tools_reject_more_than_four_references(
    tool_name: str, params: dict[str, object]
) -> None:
    """A fifth reference layer is rejected before a job is enqueued."""
    spec = tool_registry.get_required(tool_name)

    with pytest.raises(ValidationError):
        spec.validate_params(
            {**params, "reference_layer_ids": ["a", "b", "c", "d", "e"]}
        )


def test_plan_validation_rejects_unknown_reference_layer() -> None:
    """Unknown reference ids fail plan validation without touching a session."""
    step = DAGStep(
        step_id="step_1",
        tool_name="generate_image",
        input_params={"prompt": "scene", "reference_layer_ids": ["missing"]},
    )

    with pytest.raises(PlanValidationError):
        validate_dag_plan([step], layer_ids={"layer_1"})


def test_tool_registry_total_count_includes_replace_text_region() -> None:
    """Global tool registry exposes all 29 tools including replace_text_region."""
    all_tools = tool_registry.list_all()
    assert len(all_tools) == 29
    spec = tool_registry.get_required("replace_text_region")
    assert spec.category == "text"
    assert spec.execution_mode == "ASYNC_WORKER"
