"""Offline contract tests for `scripts/remote_sam_service.py` inpaint & relight."""

from __future__ import annotations

import base64
import importlib.util
import io
from pathlib import Path
import sys
import types

import httpx
import numpy as np
from PIL import Image
import pytest

_SERVICE_PATH = (
    Path(__file__).resolve().parents[2] / "scripts" / "remote_sam_service.py"
)


def _build_cv2_stub() -> types.ModuleType:
    """Create a pure-NumPy/Pillow cv2 stub for lite environments without opencv.

    Returns:
        Synthetic `cv2` module implementing the subset used by `_inpaint_sync`.
    """
    mod = types.ModuleType("cv2")
    mod.MORPH_ELLIPSE = 2  # type: ignore[attr-defined]
    mod.INPAINT_TELEA = 1  # type: ignore[attr-defined]
    mod.INTER_AREA = 3  # type: ignore[attr-defined]
    mod.INTER_NEAREST = 0  # type: ignore[attr-defined]
    mod.INTER_LINEAR = 1  # type: ignore[attr-defined]
    mod.BORDER_CONSTANT = 0  # type: ignore[attr-defined]

    def get_structuring_element(_shape: int, ksize: tuple[int, int]) -> np.ndarray:
        return np.ones((ksize[1], ksize[0]), dtype=np.uint8)

    def dilate(src: np.ndarray, kernel: np.ndarray, iterations: int = 1) -> np.ndarray:
        out = src.copy()
        kh, kw = kernel.shape[:2]
        pad_y, pad_x = kh // 2, kw // 2
        for _ in range(max(1, iterations)):
            padded = np.pad(out, ((pad_y, pad_y), (pad_x, pad_x)), mode="edge")
            acc = np.zeros_like(out)
            for dy in range(kh):
                for dx in range(kw):
                    acc = np.maximum(
                        acc, padded[dy : dy + out.shape[0], dx : dx + out.shape[1]]
                    )
            out = acc
        return out

    def resize(
        src: np.ndarray, dsize: tuple[int, int], interpolation: int = 1
    ) -> np.ndarray:
        resample = (
            Image.Resampling.NEAREST
            if interpolation == 0
            else Image.Resampling.BILINEAR
        )
        mode = "L" if src.ndim == 2 else "RGB"
        img = Image.fromarray(src, mode=mode).resize(dsize, resample=resample)
        return np.asarray(img, dtype=np.uint8)

    def inpaint(
        src: np.ndarray, mask: np.ndarray, _radius: float, _flags: int
    ) -> np.ndarray:
        out = src.copy()
        unmasked = mask == 0
        if np.any(unmasked):
            fill = np.mean(src[unmasked], axis=0).astype(np.uint8)
        else:
            fill = np.zeros(src.shape[-1], dtype=np.uint8)
        out[mask > 0] = fill
        return out

    def gaussian_blur(
        src: np.ndarray, _ksize: tuple[int, int], **kwargs: float
    ) -> np.ndarray:
        _ = kwargs
        return src.copy()

    mod.getStructuringElement = get_structuring_element  # type: ignore[attr-defined]
    mod.dilate = dilate  # type: ignore[attr-defined]
    mod.resize = resize  # type: ignore[attr-defined]
    mod.inpaint = inpaint  # type: ignore[attr-defined]
    mod.GaussianBlur = gaussian_blur  # type: ignore[attr-defined]
    return mod


def _load_service_module() -> types.ModuleType:
    """Import `scripts/remote_sam_service.py` with optional cv2/ort stubs.

    Returns:
        Loaded `remote_sam_service` module object.
    """
    injected: list[str] = []
    if "cv2" not in sys.modules and importlib.util.find_spec("cv2") is None:
        sys.modules["cv2"] = _build_cv2_stub()
        injected.append("cv2")
    if (
        "onnxruntime" not in sys.modules
        and importlib.util.find_spec("onnxruntime") is None
    ):
        ort_stub = types.ModuleType("onnxruntime")
        ort_stub.InferenceSession = object  # type: ignore[attr-defined]
        ort_stub.SessionOptions = object  # type: ignore[attr-defined]
        sys.modules["onnxruntime"] = ort_stub
        injected.append("onnxruntime")

    spec = importlib.util.spec_from_file_location(
        "remote_sam_service_test", _SERVICE_PATH
    )
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    try:
        spec.loader.exec_module(module)
    finally:
        for name in injected:
            sys.modules.pop(name, None)
    return module


def _encode_png(img: Image.Image) -> str:
    """Encode a Pillow image as a PNG data URI.

    Args:
        img: Source Pillow image.

    Returns:
        Base64 PNG data URI string.
    """
    buf = io.BytesIO()
    img.save(buf, format="PNG")
    return "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")


def _decode_b64_image(b64_str: str) -> Image.Image:
    """Decode a base64 PNG string into a Pillow image.

    Args:
        b64_str: Base64-encoded PNG payload.

    Returns:
        Decoded Pillow image.
    """
    raw = base64.b64decode(b64_str)
    return Image.open(io.BytesIO(raw))


@pytest.mark.asyncio
async def test_health_advertises_inpaint_and_relight() -> None:
    """GET /health must advertise inpaint_available and relight_available."""
    svc = _load_service_module()
    transport = httpx.ASGITransport(app=svc.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        response = await client.get("/health")

    assert response.status_code == 200
    body = response.json()
    assert body["status"] == "ok"
    assert body["inpaint_available"] is True
    assert body["relight_available"] is True


@pytest.mark.asyncio
async def test_inpaint_endpoint_handles_grayscale_and_white_rgb_alpha_masks(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /images/edits repairs masked regions for L and white-RGB RGBA masks."""
    svc = _load_service_module()
    monkeypatch.setattr(svc, "API_KEY", "test-sam-key")

    # Blue background with a bright red square in the center.
    arr = np.full((64, 64, 3), [30, 60, 210], dtype=np.uint8)
    arr[24:40, 24:40] = [240, 20, 20]
    source_uri = _encode_png(Image.fromarray(arr, mode="RGB"))

    # 1. White-RGB RGBA mask where selection lives strictly in the alpha channel.
    rgba_mask = np.zeros((64, 64, 4), dtype=np.uint8)
    rgba_mask[:, :, :3] = 255
    rgba_mask[24:40, 24:40, 3] = 255
    rgba_mask_uri = _encode_png(Image.fromarray(rgba_mask, mode="RGBA"))

    # 2. Grayscale L mask.
    l_mask = np.zeros((64, 64), dtype=np.uint8)
    l_mask[24:40, 24:40] = 255
    l_mask_uri = _encode_png(Image.fromarray(l_mask, mode="L"))

    transport = httpx.ASGITransport(app=svc.app)
    headers = {"Authorization": "Bearer test-sam-key"}
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        unauth = await client.post(
            "/images/edits",
            json={"image": source_uri, "mask": l_mask_uri, "prompt": "remove red box"},
        )
        assert unauth.status_code == 401

        for mask_uri in (rgba_mask_uri, l_mask_uri):
            resp = await client.post(
                "/images/edits",
                headers=headers,
                json={
                    "image": source_uri,
                    "mask": mask_uri,
                    "prompt": "remove red box",
                },
            )
            assert resp.status_code == 200
            out_img = _decode_b64_image(resp.json()["image"])
            assert out_img.size == (64, 64)
            out_arr = np.asarray(out_img.convert("RGB"), dtype=np.uint8)
            # Center red pixels should be replaced closer to the blue background.
            assert int(out_arr[32, 32, 0]) < 120
            assert int(out_arr[32, 32, 2]) > 150
            # Distant corner pixels must remain unchanged.
            assert np.array_equal(
                out_arr[2, 2], np.array([30, 60, 210], dtype=np.uint8)
            )


@pytest.mark.asyncio
async def test_inpaint_endpoint_preserves_rgba_and_empty_mask_passthrough(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /images/edits preserves RGBA alpha and handles empty masks cleanly."""
    svc = _load_service_module()
    monkeypatch.setattr(svc, "API_KEY", "")

    rgba = np.full((32, 48, 4), [80, 120, 160, 180], dtype=np.uint8)
    source_uri = _encode_png(Image.fromarray(rgba, mode="RGBA"))
    empty_mask_uri = _encode_png(Image.new("L", (48, 32), 0))

    transport = httpx.ASGITransport(app=svc.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        resp = await client.post(
            "/images/edits",
            json={"image": source_uri, "mask": empty_mask_uri, "prompt": ""},
        )
        bad = await client.post(
            "/images/edits",
            json={"image": "not-valid-base64!!!", "mask": empty_mask_uri, "prompt": ""},
        )

    assert resp.status_code == 200
    out_img = _decode_b64_image(resp.json()["image"])
    assert out_img.size == (48, 32)
    assert out_img.mode == "RGBA"
    assert int(np.asarray(out_img.getchannel("A")).mean()) == 180
    assert bad.status_code == 400


@pytest.mark.asyncio
async def test_relight_endpoint_directional_and_temperature_cues(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """POST /images/relight applies directional gradients, color temp, and RGBA."""
    svc = _load_service_module()
    monkeypatch.setattr(svc, "API_KEY", "")

    # Uniform mid-gray RGBA image so directional & color shifts are directly measurable.
    rgba = np.full((40, 60, 4), [128, 128, 128, 200], dtype=np.uint8)
    source_uri = _encode_png(Image.fromarray(rgba, mode="RGBA"))

    transport = httpx.ASGITransport(app=svc.app)
    async with httpx.AsyncClient(transport=transport, base_url="http://test") as client:
        left_resp = await client.post(
            "/images/relight",
            json={"image": source_uri, "prompt": "warm golden sunset light from left"},
        )
        right_resp = await client.post(
            "/images/relight",
            json={"image": source_uri, "prompt": "冷色调月光 右侧打光"},
        )
        moody_resp = await client.post(
            "/images/relight",
            json={"image": source_uri, "prompt": "dark moody dramatic shadow"},
        )
        bad_resp = await client.post(
            "/images/relight",
            json={"image": "%%%invalid%%%", "prompt": "warm"},
        )

    assert left_resp.status_code == 200
    assert right_resp.status_code == 200
    assert moody_resp.status_code == 200
    assert bad_resp.status_code == 400

    left_img = _decode_b64_image(left_resp.json()["image"])
    right_img = _decode_b64_image(right_resp.json()["image"])
    moody_img = _decode_b64_image(moody_resp.json()["image"])

    assert left_img.size == (60, 40)
    assert left_img.mode == "RGBA"
    assert int(np.asarray(left_img.getchannel("A")).mean()) == 200

    left_rgb = np.asarray(left_img.convert("RGB"), dtype=np.float32)
    right_rgb = np.asarray(right_img.convert("RGB"), dtype=np.float32)
    moody_rgb = np.asarray(moody_img.convert("RGB"), dtype=np.float32)

    # Left-lit image must be brighter on the left half than the right half.
    assert left_rgb[:, :20, :].mean() > left_rgb[:, 40:, :].mean()
    # Right-lit image must be brighter on the right half than the left half.
    assert right_rgb[:, 40:, :].mean() > right_rgb[:, :20, :].mean()
    # Warm image has R > B; cool image has B > R.
    assert left_rgb[:, :, 0].mean() > left_rgb[:, :, 2].mean()
    assert right_rgb[:, :, 2].mean() > right_rgb[:, :, 0].mean()
    # Moody/dark image has lower overall brightness than warm neutral-exposure image.
    assert moody_rgb.mean() < left_rgb.mean()
