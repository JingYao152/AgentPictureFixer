"""Local computer-vision adapter for the budget provider profile."""

from __future__ import annotations

import asyncio
import importlib
import importlib.util
import io
import os
from threading import Lock
from typing import Any, cast

import pyvips

from app.core.config import settings
from app.providers.adapters import SERVICE_ERROR, AdapterError, PromptUnsupportedError
from app.providers.tasks import VisionTask
from app.services.image_svc import normalize_mask_bytes
from app.services.ocr_svc import normalize_text_boxes

LOCAL_CV_MISSING = "Local CV dependencies are not installed"

_CV_MODULES = ("rembg", "rapidocr_onnxruntime", "cv2", "numpy", "PIL")
_EMBEDDING_CACHE_LIMIT = 4

_sam_lock = Lock()
_sam_session: Any = None
_rembg_lock = Lock()
_rembg_session: Any = None
_ocr_lock = Lock()
_ocr_engine: Any = None
_embeddings: dict[str, Any] = {}
_embedding_order: list[str] = []


def local_cv_available() -> bool:
    """Return whether every optional local-CV dependency is importable.

    Returns:
        True when rembg, RapidOCR, OpenCV, NumPy, and Pillow are installed.
    """
    return all(importlib.util.find_spec(name) is not None for name in _CV_MODULES)


def _cv_module(name: str) -> Any:  # ruff: ignore[any-type] - optional dependency
    """Import one optional CV module or raise a safe adapter error.

    Args:
        name: Importable module name.

    Returns:
        Imported module object.

    Raises:
        AdapterError: When the optional dependency is not installed.
    """
    try:
        return importlib.import_module(name)
    except ImportError as exc:
        raise AdapterError(LOCAL_CV_MISSING) from exc


def _pil_image() -> Any:  # ruff: ignore[any-type] - optional dependency
    """Return the Pillow Image module.

    Returns:
        Imported `PIL.Image` module.
    """
    return _cv_module("PIL.Image")


def _png(image: Any) -> bytes:  # ruff: ignore[any-type] - optional dependency
    """Encode a Pillow image as PNG bytes.

    Args:
        image: Pillow image instance.

    Returns:
        PNG bytes.
    """
    buffer = io.BytesIO()
    image.save(buffer, format="PNG")
    return buffer.getvalue()


def _onnx_intra_op_threads() -> int:
    """Return the bounded ONNX Runtime intra-op thread count (2-4, default 2).

    Returns:
        Clamped integer thread limit for local CV ONNX sessions.
    """
    raw = getattr(settings, "local_cv_onnx_threads", None)
    if raw is None:
        raw = os.environ.get("LOCAL_CV_ONNX_THREADS", "2")
    try:
        parsed = int(raw)
    except (TypeError, ValueError):
        parsed = 2
    return max(2, min(4, parsed))


def _build_onnx_session_options() -> Any:  # ruff: ignore[any-type] - optional dependency
    """Build ONNX Runtime SessionOptions capping intra-op and inter-op threads.

    Returns:
        Configured `onnxruntime.SessionOptions` instance, or None if unavailable.
    """
    try:
        ort = importlib.import_module("onnxruntime")
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = _onnx_intra_op_threads()
        opts.inter_op_num_threads = 1
        return opts
    except Exception:
        return None


def _rembg_session_instance() -> Any:  # ruff: ignore[any-type] - optional dependency
    """Return the process-wide u2net session with capped ONNX threads.

    Returns:
        rembg u2net session.
    """
    global _rembg_session
    with _rembg_lock:
        if _rembg_session is None:
            factory = _cv_module("rembg.session_factory")
            sess_options = _build_onnx_session_options()
            if sess_options is not None:
                try:
                    _rembg_session = factory.new_session(
                        "u2net", sess_options=sess_options
                    )
                except TypeError:
                    _rembg_session = factory.new_session("u2net")
            else:
                _rembg_session = factory.new_session("u2net")
        return _rembg_session


def _remove_background_sync(image_data: bytes) -> bytes:
    """Remove the background with rembg's u2net session.

    Args:
        image_data: Encoded source image.

    Returns:
        RGBA PNG bytes.
    """
    rembg = _cv_module("rembg")
    return bytes(rembg.remove(image_data, session=_rembg_session_instance()))


def _ocr_engine_instance() -> Any:  # ruff: ignore[any-type] - optional dependency
    """Return the process-wide RapidOCR engine with capped ONNX threads.

    Returns:
        RapidOCR instance.
    """
    global _ocr_engine
    with _ocr_lock:
        if _ocr_engine is None:
            module = _cv_module("rapidocr_onnxruntime")
            threads = _onnx_intra_op_threads()
            try:
                _ocr_engine = module.RapidOCR(
                    intra_op_num_threads=threads,
                    inter_op_num_threads=1,
                )
            except TypeError:
                try:
                    _ocr_engine = module.RapidOCR(intra_op_num_threads=threads)
                except TypeError:
                    _ocr_engine = module.RapidOCR()
        return _ocr_engine


def _ocr_sync(image_data: bytes) -> list[dict[str, Any]]:
    """Extract text boxes with RapidOCR.

    Args:
        image_data: Encoded source image.

    Returns:
        Normalized text boxes at source resolution.
    """
    image_module = _pil_image()
    numpy = _cv_module("numpy")
    image = image_module.open(io.BytesIO(image_data)).convert("RGB")
    result, _ = _ocr_engine_instance()(numpy.array(image))
    if not result:
        return []

    raw_boxes: list[dict[str, Any]] = []
    for item in cast("list[Any]", result):
        quad, text, score = item[0], item[1], item[2]
        xs = [float(point[0]) for point in quad]
        ys = [float(point[1]) for point in quad]
        left, top = min(xs), min(ys)
        raw_boxes.append(
            {
                "text": str(text).strip(),
                "x": left,
                "y": top,
                "width": max(1.0, max(xs) - left),
                "height": max(1.0, max(ys) - top),
                "confidence": float(score),
            }
        )
    return normalize_text_boxes(raw_boxes, image.width, image.height)


def _sam_session_instance() -> Any:  # ruff: ignore[any-type] - optional dependency
    """Return the process-wide quantized SAM session with capped ONNX threads.

    Returns:
        rembg SAM session.
    """
    global _sam_session
    with _sam_lock:
        if _sam_session is None:
            factory = _cv_module("rembg.session_factory")
            sess_options = _build_onnx_session_options()
            if sess_options is not None:
                try:
                    _sam_session = factory.new_session(
                        "sam", sam_quant=True, sess_options=sess_options
                    )
                except TypeError:
                    _sam_session = factory.new_session("sam", sam_quant=True)
            else:
                _sam_session = factory.new_session("sam", sam_quant=True)
        return _sam_session


def _encode_embedding(session: Any, image: Any) -> dict[str, Any]:  # ruff: ignore[any-type] - optional dependency
    """Encode one image into a SAM embedding.

    Args:
        session: rembg SAM session.
        image: Pillow RGB image.

    Returns:
        Embedding payload consumed by the decoder.
    """
    numpy = _cv_module("numpy")
    sam_helpers = _cv_module("rembg.sessions.sam")
    target = (684, 1024)
    cv_image = numpy.array(image.convert("RGB"))
    original_size = cv_image.shape[:2]
    scale = min(target[1] / cv_image.shape[1], target[0] / cv_image.shape[0])
    transform = numpy.array([[scale, 0, 0], [0, scale, 0], [0, 0, 1]])
    warped = sam_helpers.warp_affine(cv_image, transform[:2], target)
    name = session.encoder.get_inputs()[0].name
    embedding = session.encoder.run(None, {name: warped.astype(numpy.float32)})[0]
    return {
        "image_embedding": embedding,
        "original_size": original_size,
        "transform_matrix": transform,
        "input_size": target,
    }


def _embedding_for(session: Any, image: Any, image_data: bytes) -> dict[str, Any]:  # ruff: ignore[any-type] - optional dependency
    """Return a cached or freshly computed SAM embedding.

    Args:
        session: rembg SAM session.
        image: Pillow RGB image.
        image_data: Encoded source image used as the cache key.

    Returns:
        Embedding payload.
    """
    import hashlib

    key = hashlib.sha256(image_data).hexdigest()
    with _sam_lock:
        cached = _embeddings.get(key)
        if cached is not None:
            return cast("dict[str, Any]", cached)
    embedding = _encode_embedding(session, image)
    with _sam_lock:
        _embeddings[key] = embedding
        _embedding_order.append(key)
        while len(_embedding_order) > _EMBEDDING_CACHE_LIMIT:
            _embeddings.pop(_embedding_order.pop(0), None)
    return embedding


def _decode_mask(
    session: Any,  # ruff: ignore[any-type] - optional dependency
    embedding: dict[str, Any],
    points: list[dict[str, Any]],
) -> Any:  # ruff: ignore[any-type] - optional dependency
    """Decode a point-prompted SAM mask.

    Args:
        session: rembg SAM session.
        embedding: Cached image embedding.
        points: Source-pixel click points.

    Returns:
        Pillow L-mode mask.
    """
    numpy = _cv_module("numpy")
    image_module = _pil_image()
    sam_helpers = _cv_module("rembg.sessions.sam")
    input_size = embedding["input_size"]
    transform = embedding["transform_matrix"]
    prompt = [
        {
            "type": "point",
            "label": 0 if str(point.get("label", "foreground")) == "background" else 1,
            "data": [int(float(point["x"])), int(float(point["y"]))],
        }
        for point in points
    ]
    input_points, input_labels = sam_helpers.get_input_points(prompt)
    onnx_coord = numpy.concatenate([input_points, numpy.array([[0.0, 0.0]])], axis=0)[
        None, :, :
    ]
    onnx_label = numpy.concatenate([input_labels, numpy.array([-1])], axis=0)[
        None, :
    ].astype(numpy.float32)
    onnx_coord = sam_helpers.apply_coords(onnx_coord, input_size, 1024).astype(
        numpy.float32
    )
    onnx_coord = numpy.concatenate(
        [onnx_coord, numpy.ones((1, onnx_coord.shape[1], 1), dtype=numpy.float32)],
        axis=2,
    )
    onnx_coord = numpy.matmul(onnx_coord, transform.T)[:, :, :2].astype(numpy.float32)
    masks, _, _ = session.decoder.run(
        None,
        {
            "image_embeddings": embedding["image_embedding"],
            "point_coords": onnx_coord,
            "point_labels": onnx_label,
            "mask_input": numpy.zeros((1, 1, 256, 256), dtype=numpy.float32),
            "has_mask_input": numpy.zeros(1, dtype=numpy.float32),
            "orig_im_size": numpy.array(input_size, dtype=numpy.float32),
        },
    )
    masks = sam_helpers.transform_masks(
        masks, embedding["original_size"], numpy.linalg.inv(transform)
    )
    packed = numpy.zeros((masks.shape[2], masks.shape[3]), dtype=numpy.uint8)
    for item in masks[0]:
        packed[item > 0.0] = 255
    return image_module.fromarray(packed, mode="L")


def _segment_sync(image_data: bytes, points: list[dict[str, Any]]) -> bytes:
    """Compute a point-prompted mask with rembg SAM.

    Args:
        image_data: Encoded source image.
        points: Source-pixel click points.

    Returns:
        RGBA PNG mask at source resolution.
    """
    image_module = _pil_image()
    source = image_module.open(io.BytesIO(image_data)).convert("RGB")
    if not points:
        empty = image_module.new("L", source.size, 0)
        return normalize_mask_bytes(_png(empty), source.width, source.height)

    session = _sam_session_instance()
    embedding = _embedding_for(session, source, image_data)
    mask = _decode_mask(session, embedding, points)
    return normalize_mask_bytes(_png(mask), source.width, source.height)


def _repair_background(source: Any, mask: Any) -> Any:  # ruff: ignore[any-type] - optional dependency
    """Fill a subject footprint with surrounding content and feather the seam.

    The mask is dilated so the repair covers the cutout edge, inpainted on a
    downscaled copy when the footprint or image is large, then blended back
    over the original with a soft boundary.

    Args:
        source: RGB uint8 source array.
        mask: Single-channel uint8 subject mask.

    Returns:
        Repaired RGB uint8 array registered to the source coordinates.
    """
    numpy = _cv_module("numpy")
    cv2 = _cv_module("cv2")
    height, width = mask.shape[:2]
    kernel_size = max(3, min(31, (min(width, height) // 100) * 2 + 1))
    kernel = cv2.getStructuringElement(cv2.MORPH_ELLIPSE, (kernel_size, kernel_size))
    dilated = cv2.dilate(mask, kernel, iterations=2)

    coverage = (
        float(numpy.count_nonzero(dilated)) / float(width * height)
        if width * height
        else 0.0
    )
    long_edge = max(width, height)
    scale = 1.0
    if long_edge > 1024:
        scale = min(scale, 1024.0 / long_edge)
    if coverage > 0.25:
        scale = min(scale, 0.5)
    scale = max(0.25, scale)

    if scale < 1.0:
        small_width = max(1, round(width * scale))
        small_height = max(1, round(height * scale))
        small = cv2.resize(
            source,
            (small_width, small_height),
            interpolation=cv2.INTER_AREA,
        )
        small_mask = cv2.resize(
            dilated,
            (small_width, small_height),
            interpolation=cv2.INTER_NEAREST,
        )
        repaired_small = cv2.inpaint(small, small_mask, 5, cv2.INPAINT_TELEA)
        repaired = cv2.resize(
            repaired_small, (width, height), interpolation=cv2.INTER_LINEAR
        )
    else:
        repaired = cv2.inpaint(source, dilated, 5, cv2.INPAINT_TELEA)

    feather = cv2.GaussianBlur(
        dilated, (0, 0), sigmaX=max(2.0, min(width, height) / 200.0)
    )
    alpha = (feather.astype(numpy.float32) / 255.0)[..., None]
    blended = repaired.astype(numpy.float32) * alpha + source.astype(numpy.float32) * (
        1.0 - alpha
    )
    return blended.astype(numpy.uint8)


def _decompose_sync(image_data: bytes) -> dict[str, bytes]:
    """Split an image into subject and repaired background.

    Args:
        image_data: Encoded source image.

    Returns:
        Mapping with `subject` and `background` PNG bytes.
    """
    image_module = _pil_image()
    numpy = _cv_module("numpy")
    subject = _remove_background_sync(image_data)
    source = image_module.open(io.BytesIO(image_data)).convert("RGB")
    subject_image = image_module.open(io.BytesIO(subject)).convert("RGBA")
    alpha = subject_image.getchannel("A")
    mask = alpha.point(lambda value: 255 if value > 16 else 0)
    repaired = _repair_background(numpy.array(source), numpy.array(mask))
    background = image_module.fromarray(repaired)
    return {"subject": _png(subject_image), "background": _png(background)}


def _upscale_sync(image_data: bytes, scale: float) -> bytes:
    """Resample an image to a larger size with libvips.

    Args:
        image_data: Encoded source image.
        scale: Magnification factor.

    Returns:
        Resampled PNG bytes preserving alpha and bit depth.
    """
    image = pyvips.Image.new_from_buffer(image_data, "")
    target_width = max(1, round(image.width * scale))
    target_height = max(1, round(image.height * scale))
    scaled = image.resize(
        target_width / image.width,
        vscale=target_height / image.height,
    )
    if image.format == "ushort":
        return bytes(scaled.pngsave_buffer(bitdepth=16))
    return bytes(scaled.pngsave_buffer())


def _relight_sync(image_data: bytes, prompt: str) -> bytes:
    """Apply a deterministic local lighting adjustment.

    Args:
        image_data: Encoded source image.
        prompt: Lighting description; keywords select the adjustment.

    Returns:
        Adjusted RGBA PNG bytes.
    """
    image_module = _pil_image()
    enhance = _cv_module("PIL.ImageEnhance")
    image = image_module.open(io.BytesIO(image_data)).convert("RGBA")
    red, green, blue, alpha = image.split()
    rgb = image_module.merge("RGB", (red, green, blue))
    text = prompt.lower()
    brightness = 1.08
    contrast = 1.05
    color = 1.0
    temperature = 0
    if any(token in text for token in ("bright", "亮", "light", "soft")):
        brightness = 1.18
    if any(token in text for token in ("dark", "暗", "moody")):
        brightness = 0.86
    if any(token in text for token in ("warm", "暖", "golden")):
        temperature = 12
    if any(token in text for token in ("cool", "冷", "blue")):
        temperature = -12
    if any(token in text for token in ("contrast", "戏剧", "dramatic")):
        contrast = 1.22
    rgb = enhance.Brightness(rgb).enhance(brightness)
    rgb = enhance.Contrast(rgb).enhance(contrast)
    rgb = enhance.Color(rgb).enhance(color)
    if temperature:
        red_band, green_band, blue_band = rgb.split()
        red_band = red_band.point(lambda value: max(0, min(255, value + temperature)))
        blue_band = blue_band.point(lambda value: max(0, min(255, value - temperature)))
        rgb = image_module.merge("RGB", (red_band, green_band, blue_band))
    result = rgb.convert("RGBA")
    result.putalpha(alpha)
    return _png(result)


class LocalCVAdapter:
    """Task adapter backed by local rembg, SAM, RapidOCR, OpenCV, and Pillow."""

    def __init__(
        self,
        name: str,
        base_url: str,
        model: str,
        api_key: str | None = None,
        *,
        tasks: frozenset[VisionTask] | None = None,
        timeout: float = 120.0,
        max_retries: int = 0,
        cost_per_call: float = 0.0,
        task_timeouts: dict[VisionTask, float] | None = None,
        task_models: dict[VisionTask, str] | None = None,
        task_paths: dict[VisionTask, str] | None = None,
    ) -> None:
        """Initialize the local CV adapter.

        Args:
            name: Short provider identifier used in provenance.
            base_url: Unused local marker kept for adapter parity.
            model: Default local model label.
            api_key: Unused; local CV requires no credentials.
            tasks: Tasks this provider declares support for.
            timeout: Default request timeout in seconds.
            max_retries: Retry count for transient failures.
            cost_per_call: Estimated cost recorded on a successful call.
            task_timeouts: Per-task timeout overrides.
            task_models: Per-task model labels.
            task_paths: Unused local path overrides kept for parity.
        """
        _ = base_url, api_key, task_paths
        self.name = name
        self.model = model
        self.supported_tasks = tasks or frozenset(
            {
                VisionTask.REMOVE_BACKGROUND,
                VisionTask.SEGMENT,
                VisionTask.OCR,
                VisionTask.DECOMPOSE_LAYERS,
                VisionTask.RELIGHT,
                VisionTask.UPSCALE,
            }
        )
        self.multi_reference_tasks: frozenset[VisionTask] = frozenset()
        self.task_models = task_models or {
            VisionTask.SEGMENT: "sam",
            VisionTask.OCR: "rapidocr",
        }
        self.max_retries = max_retries
        self.cost_per_call = cost_per_call
        self._timeout = timeout
        self._task_timeouts = task_timeouts or {}

    def timeout_for(self, task: VisionTask) -> float:
        """Return the configured timeout for one task.

        Args:
            task: Visual task being executed.

        Returns:
            Timeout in seconds.
        """
        return self._task_timeouts.get(task, self._timeout)

    async def generate(
        self,
        prompt: str,
        width: int,
        height: int,
        count: int,
        reference_images: list[bytes] | None = None,
    ) -> list[bytes]:
        """Reject generation, which the budget profile serves through NVIDIA.

        Args:
            prompt: Text prompt.
            width: Output width.
            height: Output height.
            count: Candidate count.
            reference_images: Optional condition images in reference order.

        Raises:
            AdapterError: Always.
        """
        _ = prompt, width, height, count, reference_images
        raise AdapterError(SERVICE_ERROR)

    async def remove_background(self, image_data: bytes) -> bytes:
        """Remove the background with rembg.

        Args:
            image_data: Encoded source image.

        Returns:
            RGBA PNG bytes.
        """
        return await asyncio.to_thread(_remove_background_sync, image_data)

    async def segment(
        self,
        image_data: bytes,
        points: list[dict[str, Any]],
        prompt: str | None = None,
    ) -> bytes:
        """Compute a point-prompted SAM mask.

        Args:
            image_data: Encoded source image.
            points: Source-pixel click points.
            prompt: Optional text prompt; local SAM uses points only.

        Returns:
            RGBA PNG mask at source resolution.

        Raises:
            PromptUnsupportedError: When a prompt is supplied without points;
                local SAM is point-only and must not return a placeholder mask.
        """
        if prompt and not points:
            raise PromptUnsupportedError(
                "Local SAM requires points; ground the prompt to points first"
            )
        return await asyncio.to_thread(_segment_sync, image_data, points)

    async def ocr(self, image_data: bytes) -> list[dict[str, Any]]:
        """Extract text boxes with RapidOCR.

        Args:
            image_data: Encoded source image.

        Returns:
            Normalized text boxes.
        """
        return await asyncio.to_thread(_ocr_sync, image_data)

    async def decompose_layers(self, image_data: bytes) -> dict[str, bytes]:
        """Split an image into subject and repaired background.

        Args:
            image_data: Encoded source image.

        Returns:
            Mapping with `subject` and `background` PNG bytes.
        """
        return await asyncio.to_thread(_decompose_sync, image_data)

    async def inpaint(
        self,
        image_data: bytes,
        mask_data: bytes,
        prompt: str,
        reference_images: list[bytes] | None = None,
    ) -> bytes:
        """Reject inpainting, which the budget profile serves through DashScope.

        Args:
            image_data: Encoded source image.
            mask_data: Mask bytes.
            prompt: Replacement prompt.
            reference_images: Optional condition images in reference order.

        Raises:
            AdapterError: Always.
        """
        _ = image_data, mask_data, prompt, reference_images
        raise AdapterError(SERVICE_ERROR)

    async def relight(self, image_data: bytes, prompt: str) -> bytes:
        """Apply a local color-based relight.

        Args:
            image_data: Encoded source image.
            prompt: Lighting description.

        Returns:
            Adjusted RGBA PNG bytes.
        """
        return await asyncio.to_thread(_relight_sync, image_data, prompt)

    async def upscale(self, image_data: bytes, scale: float) -> bytes:
        """Resample an image to a larger size with libvips.

        Args:
            image_data: Encoded source image.
            scale: Magnification factor.

        Returns:
            Resampled PNG bytes preserving alpha and bit depth.
        """
        return await asyncio.to_thread(_upscale_sync, image_data, scale)
