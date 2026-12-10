"""Unit tests for ToolRegistry and 28 ToolSpec parameter schemas."""

from __future__ import annotations

import uuid

from pydantic import ValidationError
import pytest

from app.tools.defs import (
    AddTextLayerParams,
    AdjustColorParams,
    ApplyLayerMaskParams,
    CropCanvasParams,
    EraseSelectionParams,
    ExtractObjectParams,
    OutpaintUpscaleParams,
    RelightParams,
    ReplaceSelectionParams,
    RevertRevisionParams,
    RotateLayerParams,
    SelectRegionParams,
    SetBlendModeParams,
    UpscaleParams,
    register_all_tools,
)
from app.tools.registry import tool_registry


def setup_function() -> None:
    """Ensure all tools are registered before each test."""
    register_all_tools()


def test_registry_has_29_tools() -> None:
    """Verify that all 29 tools are registered in the global ToolRegistry."""
    all_tools = tool_registry.list_all()
    assert len(all_tools) == 29

    sync_tools = tool_registry.list_by_mode("SYNC_DOCUMENT")
    async_tools = tool_registry.list_by_mode("ASYNC_WORKER")

    assert len(sync_tools) == 17
    assert len(async_tools) == 12


def test_blend_mode_and_mask_tools_registered() -> None:
    """Verify both compositing tools are synchronous and validate their params."""
    blend_spec = tool_registry.get_required("set_blend_mode")
    mask_spec = tool_registry.get_required("apply_layer_mask")

    assert blend_spec.execution_mode == "SYNC_DOCUMENT"
    assert blend_spec.params_schema == SetBlendModeParams
    valid = blend_spec.validate_params({"layer_id": "l1", "blend_mode": "screen"})
    assert isinstance(valid, SetBlendModeParams)
    assert valid.blend_mode == "screen"
    with pytest.raises(ValidationError):
        blend_spec.validate_params({"layer_id": "l1", "blend_mode": "difference"})

    assert mask_spec.execution_mode == "SYNC_DOCUMENT"
    assert mask_spec.params_schema == ApplyLayerMaskParams
    mask_id = uuid.uuid4()
    bind = mask_spec.validate_params({"layer_id": "l1", "mask_asset_id": str(mask_id)})
    assert isinstance(bind, ApplyLayerMaskParams)
    assert bind.mask_asset_id == mask_id
    clear = mask_spec.validate_params({"layer_id": "l1", "clear": True})
    assert isinstance(clear, ApplyLayerMaskParams)
    assert clear.clear is True
    with pytest.raises(ValidationError):
        mask_spec.validate_params({"layer_id": "l1"})
    with pytest.raises(ValidationError):
        mask_spec.validate_params(
            {"layer_id": "l1", "mask_asset_id": str(mask_id), "clear": True}
        )


def test_revert_revision_registered() -> None:
    """Verify revert_revision is a synchronous layer tool with validated params."""
    spec = tool_registry.get_required("revert_revision")
    assert spec.execution_mode == "SYNC_DOCUMENT"
    assert spec.category == "layer"
    assert spec.params_schema == RevertRevisionParams

    default_params = spec.validate_params({})
    assert isinstance(default_params, RevertRevisionParams)
    assert default_params.target_revision_number is None

    explicit_params = spec.validate_params({"target_revision_number": 0})
    assert isinstance(explicit_params, RevertRevisionParams)
    assert explicit_params.target_revision_number == 0

    with pytest.raises(ValidationError):
        spec.validate_params({"target_revision_number": -1})
    with pytest.raises(ValidationError):
        spec.validate_params({"extra": True})


def test_relight_and_upscale_registered() -> None:
    """Verify relight and upscale are async tools with validated schemas."""
    for name in ("relight", "upscale"):
        spec = tool_registry.get_required(name)
        assert spec.execution_mode == "ASYNC_WORKER"
        assert spec.params_schema.model_fields
    assert tool_registry.get_required("upscale").params_schema == UpscaleParams
    assert tool_registry.get_required("relight").params_schema == RelightParams


def test_erase_selection_accepts_an_optional_prompt() -> None:
    """Erase carries the user's removal intent; the field stays optional."""
    spec = tool_registry.get_required("erase_selection")

    default_params = spec.validate_params({"layer_id": "layer_1"})
    assert isinstance(default_params, EraseSelectionParams)
    assert default_params.prompt is None

    prompted = spec.validate_params(
        {"layer_id": "layer_1", "prompt": "去掉左侧绿衣女士"}
    )
    assert isinstance(prompted, EraseSelectionParams)
    assert prompted.prompt == "去掉左侧绿衣女士"


def test_decompose_layers_exposes_include_text() -> None:
    """Decomposition accepts an opt-in OCR text extraction flag."""
    spec = tool_registry.get_required("decompose_layers")

    field = spec.params_schema.model_fields["include_text"]
    assert field.default is False
    assert "OCR" in spec.description


def test_text_tools_registered() -> None:
    """Verify both text tools are synchronous with text field schemas."""
    for name in ("add_text_layer", "update_text_layer"):
        spec = tool_registry.get_required(name)
        assert spec.execution_mode == "SYNC_DOCUMENT"
        assert spec.category == "text"
        fields = spec.params_schema.model_fields
        assert {"font_family", "font_size", "font_color"} <= set(fields)
    assert (
        "text"
        in tool_registry.get_required("add_text_layer").params_schema.model_fields
    )


def test_text_tool_param_validation() -> None:
    """Verify text tool parameters reject invalid colors, sizes, and blank fonts."""
    add_spec = tool_registry.get_required("add_text_layer")
    update_spec = tool_registry.get_required("update_text_layer")

    valid = add_spec.validate_params(
        {"text": "Hello", "font_color": "rgba(255, 0, 0, 0.5)", "font_size": 48}
    )
    assert isinstance(valid, AddTextLayerParams)
    assert valid.font_size == 48

    with pytest.raises(ValidationError):
        add_spec.validate_params({"font_color": "red"})
    with pytest.raises(ValidationError):
        add_spec.validate_params({"font_family": ""})
    with pytest.raises(ValidationError):
        add_spec.validate_params({"font_size": 0})

    with pytest.raises(ValidationError):
        update_spec.validate_params({"layer_id": "layer_1", "font_color": "#GGGGGG"})
    with pytest.raises(ValidationError):
        update_spec.validate_params({"layer_id": "layer_1", "font_size": 1001})


def test_tool_registry_lookup() -> None:
    """Verify tool lookup and get_required behavior."""
    crop_spec = tool_registry.get("crop_canvas")
    assert crop_spec is not None
    assert crop_spec.execution_mode == "SYNC_DOCUMENT"
    assert crop_spec.category == "geometry"

    gen_spec = tool_registry.get_required("generate_image")
    assert gen_spec.execution_mode == "ASYNC_WORKER"
    assert gen_spec.category == "generate"

    with pytest.raises(KeyError, match="not registered"):
        tool_registry.get_required("non_existent_tool")


def test_crop_canvas_parameter_validation() -> None:
    """Verify CropCanvasParams boundary constraints."""
    spec = tool_registry.get_required("crop_canvas")

    # Valid parameters
    valid_params = {"width": 1080, "height": 1080, "x": 0, "y": 0}
    validated = spec.validate_params(valid_params)
    assert isinstance(validated, CropCanvasParams)
    assert validated.width == 1080

    # Invalid non-positive width
    with pytest.raises(ValidationError):
        spec.validate_params({"width": 0, "height": 1080})

    # Invalid extra attributes forbidden
    with pytest.raises(ValidationError):
        spec.validate_params({"width": 500, "height": 500, "extra": "invalid"})


def test_adjust_color_parameter_validation() -> None:
    """Verify AdjustColorParams clamped boundaries."""
    spec = tool_registry.get_required("adjust_color")

    # Valid values
    valid_params = {
        "layer_id": "layer_01",
        "exposure": 0.5,
        "contrast": -0.25,
        "sharpen": 0.8,
    }
    validated = spec.validate_params(valid_params)
    assert isinstance(validated, AdjustColorParams)
    assert validated.exposure == pytest.approx(0.5)

    # Out of range exposure (> 1.0)
    with pytest.raises(ValidationError):
        spec.validate_params({"layer_id": "layer_01", "exposure": 1.5})

    # Out of range sharpen (< 0.0)
    with pytest.raises(ValidationError):
        spec.validate_params({"layer_id": "layer_01", "sharpen": -0.1})


def test_rotate_layer_parameter_validation() -> None:
    """Verify RotateLayerParams degrees constraint [-180, 180]."""
    spec = tool_registry.get_required("rotate_layer")

    valid = spec.validate_params({"layer_id": "l1", "angle": -90.0})
    assert isinstance(valid, RotateLayerParams)
    assert valid.angle == pytest.approx(-90.0)

    with pytest.raises(ValidationError):
        spec.validate_params({"layer_id": "l1", "angle": 270.0})


def test_extract_and_select_params_validation() -> None:
    """Verify validation for extract_object_to_layer and select_region_by_prompt."""
    extract_spec = tool_registry.get_required("extract_object_to_layer")
    select_spec = tool_registry.get_required("select_region_by_prompt")

    # Valid extract
    extract_valid = extract_spec.validate_params(
        {"layer_id": "layer_01", "prompt": "a dog"}
    )
    assert isinstance(extract_valid, ExtractObjectParams)
    assert extract_valid.layer_id == "layer_01"

    # Extract rejects empty layer_id
    with pytest.raises(ValidationError):
        extract_spec.validate_params({"layer_id": ""})

    # Valid select
    select_valid = select_spec.validate_params({"prompt": "blue car"})
    assert isinstance(select_valid, SelectRegionParams)
    assert select_valid.prompt == "blue car"

    # Select rejects empty prompt
    with pytest.raises(ValidationError):
        select_spec.validate_params({"prompt": ""})


def test_outpaint_rejects_oversized_result() -> None:
    """Verify outpaint rejects target dimensions exceeding 8192 after scaling."""
    spec = tool_registry.get_required("outpaint_and_upscale")

    # Valid: 2048 x 2.0 = 4096 <= 8192
    valid = spec.validate_params(
        {"target_width": 2048, "target_height": 2048, "scale": 2.0}
    )
    assert isinstance(valid, OutpaintUpscaleParams)
    assert valid.target_width == 2048

    # Oversized: 5000 x 2.0 = 10000 > 8192
    with pytest.raises(ValidationError):
        spec.validate_params(
            {"target_width": 5000, "target_height": 2048, "scale": 2.0}
        )


def test_selection_edit_params_allow_optional_mask_asset_id() -> None:
    """Verify erase_selection and replace_selection accept omitted mask_asset_id."""
    erase_spec = tool_registry.get_required("erase_selection")
    replace_spec = tool_registry.get_required("replace_selection")
    mask_id = uuid.uuid4()

    erase_omitted = erase_spec.validate_params({"layer_id": "layer_01"})
    assert isinstance(erase_omitted, EraseSelectionParams)
    assert erase_omitted.mask_asset_id is None

    erase_none = erase_spec.validate_params(
        {"layer_id": "layer_01", "mask_asset_id": None}
    )
    assert isinstance(erase_none, EraseSelectionParams)
    assert erase_none.mask_asset_id is None

    erase_explicit = erase_spec.validate_params(
        {"layer_id": "layer_01", "mask_asset_id": str(mask_id)}
    )
    assert isinstance(erase_explicit, EraseSelectionParams)
    assert erase_explicit.mask_asset_id == mask_id

    replace_omitted = replace_spec.validate_params(
        {"layer_id": "layer_01", "prompt": "red flowers"}
    )
    assert isinstance(replace_omitted, ReplaceSelectionParams)
    assert replace_omitted.mask_asset_id is None

    replace_none = replace_spec.validate_params(
        {"layer_id": "layer_01", "mask_asset_id": None, "prompt": "red flowers"}
    )
    assert isinstance(replace_none, ReplaceSelectionParams)
    assert replace_none.mask_asset_id is None

    replace_explicit = replace_spec.validate_params(
        {
            "layer_id": "layer_01",
            "mask_asset_id": str(mask_id),
            "prompt": "red flowers",
        }
    )
    assert isinstance(replace_explicit, ReplaceSelectionParams)
    assert replace_explicit.mask_asset_id == mask_id

    with pytest.raises(ValidationError):
        erase_spec.validate_params({"layer_id": "layer_01", "mask_asset_id": "bad"})
