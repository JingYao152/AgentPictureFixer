"""Tests for in-process document tool execution."""

import uuid

from pydantic import ValidationError
import pytest

from app.schemas.layer_doc import LayerDocument, LayerNode, Transform2D
from app.services.plan_svc import apply_sync_tool_to_document
from app.tools.registry import tool_registry


@pytest.fixture
def document() -> LayerDocument:
    """Return layers whose list order differs from their stacking order."""
    return LayerDocument(
        canvas_width=100,
        canvas_height=80,
        active_layer_id="a",
        layers=[
            LayerNode(id="a", name="A", z_index=5, transform=Transform2D(x=10, y=20)),
            LayerNode(id="b", name="B", z_index=1, transform=Transform2D(x=30, y=40)),
            LayerNode(id="c", name="C", z_index=3),
        ],
    )


def apply(doc: LayerDocument, name: str, **params: object) -> LayerDocument:
    """Apply a synchronous tool with keyword parameters.

    Returns:
        Updated document.
    """
    return apply_sync_tool_to_document(doc, name, params)


def test_locked_layer_rejects_mutating_tools(document: LayerDocument) -> None:
    """Locked layers cannot be deleted, reordered, hidden, or faded."""
    locked = LayerDocument.model_validate(
        {
            **document.model_dump(),
            "layers": [
                {**layer.model_dump(), "locked": layer.id == "a"}
                for layer in document.layers
            ],
        }
    )

    for name, params in (
        ("delete_layer", {}),
        ("reorder_layer", {"direction": "up"}),
        ("toggle_layer_visibility", {}),
        ("set_layer_opacity", {"opacity": 0.5}),
        ("set_blend_mode", {"blend_mode": "screen"}),
        ("apply_layer_mask", {"clear": True}),
    ):
        with pytest.raises(ValueError, match="locked"):
            apply(locked, name, layer_id="a", **params)


def test_crop_translates_every_layer_and_preserves_source(
    document: LayerDocument,
) -> None:
    """Verify crop translates every layer and preserves source."""
    result = apply(document, "crop_canvas", x=15, y=-5, width=60, height=50)
    assert (result.canvas_width, result.canvas_height) == (60, 50)
    assert [(layer.transform.x, layer.transform.y) for layer in result.layers] == [
        (-5, 25),
        (15, 45),
        (-15, 5),
    ]
    assert (document.canvas_width, document.layers[0].transform.x) == (100, 10)
    assert apply(document, "crop_canvas", width=20, height=30).layers == document.layers


@pytest.mark.parametrize("x,y", [(100, 0), (0, 80), (-20, 0), (0, -20)])
def test_crop_outside_canvas_fails(document: LayerDocument, x: int, y: int) -> None:
    """Verify crop outside canvas fails."""
    with pytest.raises(ValueError, match="intersect"):
        apply(document, "crop_canvas", x=x, y=y, width=20, height=20)


@pytest.mark.parametrize(
    "name,field", [("flip_horizontal", "flip_x"), ("flip_vertical", "flip_y")]
)
def test_flip_targets_active_or_explicit_layer(
    document: LayerDocument, name: str, field: str
) -> None:
    """Verify flip targets active or explicit layer."""
    result = apply(document, name)
    assert getattr(result.layers[0].transform, field)
    assert not getattr(result.layers[1].transform, field)
    result = apply(document, name, layer_id="b")
    assert getattr(result.layers[1].transform, field)
    assert not getattr(result.layers[0].transform, field)
    result = apply(result, name, layer_id="b")
    assert not getattr(result.layers[1].transform, field)


def test_rotation_wraps_into_document_range(document: LayerDocument) -> None:
    """Verify rotation wraps into document range."""
    document.layers[0].transform.rotation = 170
    assert (
        apply(document, "rotate_layer", layer_id="a", angle=30)
        .layers[0]
        .transform.rotation
        == -160
    )
    document.layers[0].transform.rotation = -170
    assert (
        apply(document, "rotate_layer", layer_id="a", angle=-30)
        .layers[0]
        .transform.rotation
        == 160
    )


def test_scale_and_move_defaults_and_bounds(document: LayerDocument) -> None:
    """Verify scale and move defaults and bounds."""
    result = apply(document, "scale_layer", layer_id="a", scale_x=2)
    assert (result.layers[0].transform.scale_x, result.layers[0].transform.scale_y) == (
        2,
        1,
    )
    document.layers[0].transform.scale_x = 0.011
    document.layers[0].transform.scale_y = 19
    result = apply(document, "scale_layer", layer_id="a", scale_x=0.01, scale_y=10)
    assert 0.01 < result.layers[0].transform.scale_x < 0.011
    assert result.layers[0].transform.scale_y == 20
    result = apply(document, "move_layer", layer_id="a", dx=3)
    assert (result.layers[0].transform.x, result.layers[0].transform.y) == (13, 20)


def test_color_adjust_and_reset(document: LayerDocument) -> None:
    """Verify color adjust and reset."""
    document.layers[0].adjustments.contrast = 0.5
    result = apply(document, "adjust_color", layer_id="a", exposure=0.3)
    assert result.layers[0].adjustments.exposure == pytest.approx(0.3)
    assert result.layers[0].adjustments.contrast == pytest.approx(0.5)
    result = apply(result, "adjust_color", layer_id="a", contrast=0)
    assert result.layers[0].adjustments.contrast == 0
    result = apply(result, "reset_color", layer_id="a")
    assert all(
        value == 0 for value in result.layers[0].adjustments.model_dump().values()
    )


def test_opacity_and_visibility(document: LayerDocument) -> None:
    """Verify opacity and visibility."""
    result = apply(document, "set_layer_opacity", layer_id="a", opacity=0.25)
    assert result.layers[0].opacity == pytest.approx(0.25)
    result = apply(result, "toggle_layer_visibility", layer_id="a")
    assert not result.layers[0].visible
    result = apply(result, "toggle_layer_visibility", layer_id="a", visible=True)
    assert result.layers[0].visible
    result = apply(result, "toggle_layer_visibility", layer_id="a", visible=False)
    assert not result.layers[0].visible


@pytest.mark.parametrize(
    "direction,expected",
    [
        ("up", ["c", "b", "a"]),
        ("down", ["b", "a", "c"]),
        ("top", ["b", "c", "a"]),
        ("bottom", ["a", "b", "c"]),
    ],
)
def test_reorder(document: LayerDocument, direction: str, expected: list[str]) -> None:
    """Verify reorder."""
    result = apply(
        document,
        "reorder_layer",
        layer_id="a" if direction != "up" else "b",
        direction=direction,
    )
    assert [layer.id for layer in result.layers] == expected
    assert [layer.z_index for layer in result.layers] == [0, 1, 2]


def test_delete_updates_active_to_topmost_remaining_layer(
    document: LayerDocument,
) -> None:
    """Verify delete updates active to topmost remaining layer."""
    result = apply(document, "delete_layer", layer_id="a")
    assert [layer.id for layer in result.layers] == ["b", "c"]
    assert result.active_layer_id == "c"
    result = apply(result, "delete_layer", layer_id="b")
    assert result.active_layer_id == "c"
    result = apply(result, "delete_layer", layer_id="c")
    assert result.active_layer_id is None


@pytest.mark.parametrize(
    "name,params",
    [
        ("flip_horizontal", {}),
        ("flip_vertical", {}),
        ("rotate_layer", {"angle": 20}),
        ("scale_layer", {}),
        ("move_layer", {}),
        ("adjust_color", {}),
        ("reset_color", {}),
        ("set_layer_opacity", {"opacity": 0.5}),
        ("toggle_layer_visibility", {}),
        ("reorder_layer", {"direction": "up"}),
        ("delete_layer", {}),
        ("set_blend_mode", {"blend_mode": "multiply"}),
        ("apply_layer_mask", {"clear": True}),
    ],
)
def test_missing_target_fails(
    document: LayerDocument, name: str, params: dict[str, object]
) -> None:
    """Verify missing target fails."""
    with pytest.raises(ValueError, match="not found"):
        apply(document, name, layer_id="missing", **params)
    assert document.active_layer_id == "a"


def test_no_active_layer_and_invalid_tool_or_parameters(
    document: LayerDocument,
) -> None:
    """Verify no active layer and invalid tool or parameters."""
    document.active_layer_id = None
    with pytest.raises(ValueError, match="not found"):
        apply(document, "flip_horizontal")
    with pytest.raises(KeyError):
        apply(document, "missing_tool")
    async_tool = tool_registry.list_by_mode("ASYNC_WORKER")[0]
    with pytest.raises(ValueError, match="not a synchronous"):
        apply(document, async_tool.name)
    with pytest.raises(ValidationError):
        apply(document, "crop_canvas", width=0, height=10)


def test_add_text_layer_appends_and_selects(document: LayerDocument) -> None:
    """Verify add_text_layer creates a selected top text layer with defaults."""
    result = apply(
        document,
        "add_text_layer",
        text="Summer Sale",
        x=12.5,
        y=-4,
        font_size=48,
        font_color="#112233",
    )

    assert len(result.layers) == 4
    layer = result.layers[-1]
    assert layer.kind == "text"
    assert layer.role == "text"
    assert layer.text_content == "Summer Sale"
    assert layer.font_family == "Inter"
    assert layer.font_size == 48
    assert layer.font_color == "#112233"
    assert layer.z_index == 6
    assert (layer.transform.x, layer.transform.y) == (12.5, -4.0)
    assert result.active_layer_id == layer.id
    assert layer.asset_id is None


def test_update_text_layer_writes_only_given_fields(document: LayerDocument) -> None:
    """Verify update_text_layer leaves unspecified attributes untouched."""
    added = apply_sync_tool_to_document(
        document,
        "add_text_layer",
        {
            "text": "Draft",
            "font_family": "Georgia",
            "font_color": "#ABCDEF",
            "name": "Title",
        },
    )
    layer_id = added.active_layer_id or ""

    resized = apply(added, "update_text_layer", layer_id=layer_id, font_size=64)

    layer = next(item for item in resized.layers if item.id == layer_id)
    assert layer.font_size == 64
    assert layer.text_content == "Draft"
    assert layer.font_family == "Georgia"
    assert layer.font_color == "#ABCDEF"
    assert layer.name == "Title"

    retitled = apply(resized, "update_text_layer", layer_id=layer_id, text="Live")
    layer = next(item for item in retitled.layers if item.id == layer_id)
    assert layer.text_content == "Live"
    assert layer.font_size == 64


def test_update_text_layer_rejects_raster(document: LayerDocument) -> None:
    """Verify update_text_layer refuses a raster layer without mutating it."""
    with pytest.raises(ValueError, match="not a text layer"):
        apply(document, "update_text_layer", layer_id="a", text="nope")
    assert document.layers[0].text_content is None


def test_set_blend_mode_is_non_destructive(document: LayerDocument) -> None:
    """Blend mode changes the layer field without touching pixel references."""
    result = apply(document, "set_blend_mode", layer_id="b", blend_mode="soft_light")

    layer = next(item for item in result.layers if item.id == "b")
    assert layer.blend_mode == "soft_light"
    assert layer.asset_id is None
    assert document.layers[1].blend_mode == "normal"

    with pytest.raises(ValidationError):
        apply(document, "set_blend_mode", layer_id="b", blend_mode="difference")


def test_apply_layer_mask_binds_inverts_and_clears(document: LayerDocument) -> None:
    """Mask application keeps the source asset and supports inversion and clearing."""
    mask_id = uuid.uuid4()

    masked = apply(
        document,
        "apply_layer_mask",
        layer_id="a",
        mask_asset_id=str(mask_id),
        inverted=True,
    )
    layer = next(item for item in masked.layers if item.id == "a")
    assert layer.mask_asset_id == mask_id
    assert layer.mask_inverted is True

    cleared = apply(masked, "apply_layer_mask", layer_id="a", clear=True)
    cleared_layer = next(item for item in cleared.layers if item.id == "a")
    assert cleared_layer.mask_asset_id is None
    assert cleared_layer.mask_inverted is False

    with pytest.raises(ValidationError):
        apply(document, "apply_layer_mask", layer_id="a")
    with pytest.raises(ValidationError):
        apply(
            document,
            "apply_layer_mask",
            layer_id="a",
            mask_asset_id=str(mask_id),
            clear=True,
        )
