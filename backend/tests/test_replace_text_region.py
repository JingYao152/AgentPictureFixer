"""Schema contract and geometry regression tests for replace_text_region."""

from __future__ import annotations

from datetime import UTC, datetime
from unittest.mock import AsyncMock, MagicMock, patch
import uuid

from pydantic import ValidationError
import pytest
import pyvips

from app.models.asset import Asset
from app.models.revision import Revision
from app.models.session import EditSession
from app.models.tool_run import ToolRun
from app.providers.base import TaskResult
from app.providers.mock_provider import MockVisionProvider
from app.providers.tasks import VisionTask
from app.schemas.layer_doc import LayerDocument, LayerNode, Transform2D
from app.services.storage_svc import StorageService
from app.tools.defs import ReplaceTextRegionParams
from app.tools.registry import tool_registry
from app.worker.worker import _execute_replace_text_region, _WorkerContext


def test_replace_text_region_forbids_unknown_fields() -> None:
    """Extra unknown parameters are rejected by ConfigDict(extra='forbid')."""
    with pytest.raises(ValidationError) as exc_info:
        ReplaceTextRegionParams.model_validate(
            {
                "target_text": "SALE",
                "replacement_text": "NEW",
                "unexpected_param": True,
            }
        )
    assert "extra_forbidden" in str(exc_info.value)


def test_replace_text_region_mask_asset_id_must_be_uuid() -> None:
    """mask_asset_id requires a valid UUID and accepts UUID strings."""
    with pytest.raises(ValidationError):
        ReplaceTextRegionParams.model_validate(
            {
                "mask_asset_id": "not-a-valid-uuid",
                "replacement_text": "NEW",
            }
        )

    valid_id = uuid.uuid4()
    parsed = ReplaceTextRegionParams.model_validate(
        {
            "mask_asset_id": str(valid_id),
            "replacement_text": "NEW",
        }
    )
    assert parsed.mask_asset_id == valid_id


def test_replace_text_region_rejects_blank_font_family() -> None:
    """Whitespace-only font_family is rejected while padded names are trimmed."""
    with pytest.raises(ValidationError):
        ReplaceTextRegionParams.model_validate(
            {
                "target_text": "SALE",
                "replacement_text": "NEW",
                "font_family": "   ",
            }
        )

    parsed = ReplaceTextRegionParams.model_validate(
        {
            "target_text": "SALE",
            "replacement_text": "  SUMMER DROP  ",
            "font_family": "  Inter  ",
        }
    )
    assert parsed.font_family == "Inter"
    assert parsed.replacement_text == "SUMMER DROP"


def test_replace_text_region_registry_spec_enforces_schema() -> None:
    """Registered ToolSpec for replace_text_region enforces strict schema rules."""
    spec = tool_registry.get_required("replace_text_region")
    assert spec.execution_mode == "ASYNC_WORKER"
    with pytest.raises(ValidationError):
        spec.validate_params(
            {
                "bbox": [10, 10, 100, 40],
                "replacement_text": "OK",
                "bogus": 123,
            }
        )
    validated = spec.validate_params(
        {
            "bbox": [10, 10, 100, 40],
            "replacement_text": "OK",
            "font_family": "Helvetica",
        }
    )
    assert isinstance(validated, ReplaceTextRegionParams)
    assert validated.font_family == "Helvetica"


@pytest.mark.asyncio
async def test_replace_text_region_single_scale_when_src_differs_from_canvas() -> None:
    """Targeting a raster layer smaller than canvas avoids double-scaling."""
    user_id = uuid.uuid4()
    sess_id = uuid.uuid4()
    asset_id = uuid.uuid4()
    run_id = uuid.uuid4()
    rev_id = uuid.uuid4()
    storage_key = f"sessions/{sess_id}/assets/{asset_id}.png"

    base_png = bytes(
        pyvips.Image.black(600, 400)
        .new_from_image([30, 40, 60, 255])
        .write_to_buffer(".png")
    )

    class _MemStorage(StorageService):
        def __init__(self) -> None:
            self.files: dict[str, bytes] = {storage_key: base_png}

        async def save_file_bytes(
            self,
            storage_key: str,
            data: bytes,
            content_type: str = "application/octet-stream",
        ) -> None:
            _ = content_type
            self.files[storage_key] = data

        async def read_file_bytes(self, storage_key: str) -> bytes:
            return self.files[storage_key]

    class _OcrBoxProvider(MockVisionProvider):
        async def run_task(self, task: VisionTask, **kwargs: object) -> TaskResult:
            if task is VisionTask.OCR:
                return TaskResult(
                    output=[
                        {
                            "text": "SALE",
                            "x": 40,
                            "y": 20,
                            "width": 120,
                            "height": 40,
                            "confidence": 0.98,
                        }
                    ],
                    source="ocr-test",
                )
            return await super().run_task(task, **kwargs)  # type: ignore[arg-type]

    asset = Asset(
        id=asset_id,
        user_id=user_id,
        storage_key=storage_key,
        mime_type="image/png",
        width=600,
        height=400,
        file_size=len(base_png),
        has_alpha=True,
    )
    doc = LayerDocument(
        canvas_width=1200,
        canvas_height=800,
        layers=[
            LayerNode(
                id="small_layer",
                name="Product Card",
                kind="raster",
                role="object",
                asset_id=asset_id,
                transform=Transform2D(x=100.0, y=50.0, scale_x=1.0, scale_y=1.0),
                z_index=0,
            )
        ],
    )
    session = EditSession(
        id=sess_id,
        user_id=user_id,
        title="Small Layer Text Replace",
        source_asset_id=asset_id,
        current_revision_id=rev_id,
    )
    curr_rev = Revision(
        id=rev_id,
        session_id=sess_id,
        revision_number=0,
        document=doc.model_dump(mode="json"),
    )
    input_params: dict[str, object] = {
        "layer_id": "small_layer",
        "target_text": "SALE",
        "replacement_text": "NEW",
    }
    tool_run = ToolRun(
        id=run_id,
        session_id=sess_id,
        tool_name="replace_text_region",
        input_params=input_params,
        status="running",
        progress=10,
    )
    mock_db = AsyncMock()
    mock_db.get = AsyncMock(
        side_effect=lambda cls, pk: asset if cls is Asset and pk == asset_id else None
    )
    mock_db.add = MagicMock()
    mock_db.commit = AsyncMock()
    mock_db.flush = AsyncMock()
    mock_redis = MagicMock()
    mock_redis.publish = AsyncMock()

    ctx = _WorkerContext(
        db=mock_db,
        redis=mock_redis,
        storage=_MemStorage(),
        provider=_OcrBoxProvider(step_delay=0.0),
        session=session,
        tool_run=tool_run,
        current_rev=curr_rev,
        doc=doc,
        session_id=str(sess_id),
        tool_run_id=str(run_id),
        run_uuid=run_id,
        tool_name="replace_text_region",
        input_params=input_params,
        started_at=datetime.now(UTC),
    )

    with (
        patch("app.worker.worker._lock_running_run", AsyncMock()),
        patch(
            "app.worker.worker._commit_new_revision",
            AsyncMock(return_value=uuid.uuid4()),
        ),
    ):
        await _execute_replace_text_region(ctx)

    text_layers = [layer for layer in ctx.doc.layers if layer.kind == "text"]
    assert len(text_layers) == 1
    assert text_layers[0].transform.x == pytest.approx(140.0)
    assert text_layers[0].transform.y == pytest.approx(70.0)
    assert text_layers[0].font_size == round(40 * 0.78)
