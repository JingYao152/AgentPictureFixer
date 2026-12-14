"""Standalone remote SAM & Local-CV ONNX inference microservice.

Deploys on a dedicated compute server (e.g. xlpr8) so development workstations
(such as macOS laptops / Mac mini) do not load 500MB-1GB+ ONNX / rembg sessions
into local RAM while preserving sub-20ms browser WebGPU hover segmentation and
OpenAI-compatible `/images/segment` & `/images/remove-background` endpoints.
"""

from __future__ import annotations

import asyncio
import base64
import binascii
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor
from contextlib import asynccontextmanager
import gzip
import hashlib
import hmac
import io
import json
import logging
import os
from pathlib import Path
import threading
import time
from typing import TYPE_CHECKING, Any, TypeVar

import cv2  # pyright: ignore[reportMissingImports]
from fastapi import Depends, FastAPI, Header, HTTPException, Request, status
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse, JSONResponse
import numpy as np
import onnxruntime as ort  # pyright: ignore[reportMissingImports]
from PIL import Image
from pydantic import BaseModel, Field

if TYPE_CHECKING:
    from collections.abc import AsyncGenerator, Callable

    from starlette.types import ASGIApp, Message, Receive, Scope, Send

logger = logging.getLogger("remote_sam_service")
_T = TypeVar("_T")

SVC_ROOT = Path(__file__).resolve().parent
ENCODER_PATH = Path(
    os.environ.get(
        "SAM_ENCODER_ONNX_PATH",
        str(SVC_ROOT / "models" / "sam_vit_b_01ec64.encoder.quant.onnx"),
    )
).expanduser()
DECODER_PATH = Path(
    os.environ.get(
        "SAM_DECODER_ONNX_PATH",
        str(SVC_ROOT / "models" / "sam_vit_b_01ec64.decoder.quant.onnx"),
    )
).expanduser()
API_KEY = os.environ.get("SAM_API_KEY", "").strip()
INTRA_THREADS = max(1, int(os.environ.get("SAM_ONNX_THREADS", "16")))
MAX_CONCURRENCY = max(1, int(os.environ.get("SAM_MAX_CONCURRENCY", "3")))
CACHE_LIMIT = max(4, int(os.environ.get("SAM_CACHE_LIMIT", "64")))
MAX_IMAGE_BYTES = 25 * 1024 * 1024
MAX_BASE64_CHARS = ((MAX_IMAGE_BYTES + 2) // 3) * 4 + 128
MAX_REQUEST_BODY_BYTES = 36 * 1024 * 1024
MAX_IMAGE_PIXELS = 64 * 1024 * 1024
TARGET_HW = (684, 1024)

Image.MAX_IMAGE_PIXELS = MAX_IMAGE_PIXELS

_lock = threading.Lock()
_rembg_lock = threading.Lock()
_encoder_sess: ort.InferenceSession | None = None
_decoder_sess: ort.InferenceSession | None = None
_rembg_sess: Any = None
_raw_cache: OrderedDict[str, dict[str, Any]] = OrderedDict()
_inflight_events: dict[str, threading.Event] = {}
_inference_executor: ThreadPoolExecutor | None = None


class _PayloadTooLargeError(Exception):
    """Internal signal raised when a streaming request body exceeds the hard cap."""


class MaxBodySizeMiddleware:
    """Pure ASGI middleware enforcing a hard request body cap before buffering."""

    def __init__(
        self,
        app: ASGIApp,
        max_body_bytes: int = MAX_REQUEST_BODY_BYTES,
    ) -> None:
        """Initialize the middleware with a byte cap.

        Args:
            app: Downstream ASGI application.
            max_body_bytes: Maximum allowed raw HTTP request body bytes.
        """
        self.app = app
        self.max_body_bytes = max_body_bytes

    async def __call__(
        self,
        scope: Scope,
        receive: Receive,
        send: Send,
    ) -> None:
        """Inspect Content-Length and streamed chunks to enforce `max_body_bytes`."""
        if scope.get("type") != "http":
            await self.app(scope, receive, send)
            return

        for raw_name, raw_val in scope.get("headers", []):
            if raw_name.lower() == b"content-length":
                try:
                    content_length = int(raw_val.decode("ascii").strip())
                except ValueError:
                    response = JSONResponse(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        content={"detail": "Invalid Content-Length header"},
                    )
                    await response(scope, receive, send)
                    return
                if content_length > self.max_body_bytes:
                    response = JSONResponse(
                        status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                        content={"detail": "Request body too large"},
                    )
                    await response(scope, receive, send)
                    return

        received_bytes = 0
        response_started = False

        async def _guarded_receive() -> Message:
            nonlocal received_bytes
            message = await receive()
            if message.get("type") == "http.request":
                body = message.get("body", b"")
                received_bytes += len(body)
                if received_bytes > self.max_body_bytes:
                    raise _PayloadTooLargeError
            return message

        async def _tracking_send(message: Message) -> None:
            nonlocal response_started
            if message.get("type") == "http.response.start":
                response_started = True
            await send(message)

        try:
            await self.app(scope, _guarded_receive, _tracking_send)
        except _PayloadTooLargeError:
            if not response_started:
                response = JSONResponse(
                    status_code=status.HTTP_413_REQUEST_ENTITY_TOO_LARGE,
                    content={"detail": "Request body too large"},
                )
                await response(scope, receive, send)


def _get_executor() -> ThreadPoolExecutor:
    """Return the bounded inference thread pool executor."""
    global _inference_executor
    with _lock:
        if _inference_executor is None:
            _inference_executor = ThreadPoolExecutor(
                max_workers=MAX_CONCURRENCY,
                thread_name_prefix="sam-ort",
            )
        return _inference_executor


async def _run_inference(  # ruff: ignore[non-pep695-generic-function]
    fn: Callable[..., _T],
    *args: object,
) -> _T:
    """Run CPU-heavy ONNX/PIL work on the bounded inference executor.

    Args:
        fn: Synchronous inference callable.
        *args: Positional arguments forwarded to `fn`.

    Returns:
        Result produced by `fn(*args)`.
    """
    loop = asyncio.get_running_loop()
    return await loop.run_in_executor(_get_executor(), fn, *args)


def verify_api_key(authorization: str | None = Header(default=None)) -> None:
    """Validate optional Bearer token authentication when `SAM_API_KEY` is set.

    Args:
        authorization: Incoming HTTP `Authorization` header value.

    Raises:
        HTTPException: 401 when `SAM_API_KEY` is configured and token mismatches.
    """
    if not API_KEY:
        return
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not hmac.compare_digest(
        token.strip().encode("utf-8"),
        API_KEY.encode("utf-8"),
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or missing Bearer token",
        )


def _get_sessions() -> tuple[ort.InferenceSession, ort.InferenceSession]:
    """Initialize and return singleton quantized SAM encoder and decoder sessions.

    Returns:
        Tuple of `(encoder_session, decoder_session)`.

    Raises:
        RuntimeError: When encoder or decoder ONNX files are missing on disk.
    """
    global _encoder_sess, _decoder_sess
    with _lock:
        if _encoder_sess is None:
            if not ENCODER_PATH.is_file():
                raise RuntimeError(f"Encoder ONNX missing: {ENCODER_PATH}")
            so = ort.SessionOptions()
            so.intra_op_num_threads = INTRA_THREADS
            so.inter_op_num_threads = 1
            _encoder_sess = ort.InferenceSession(
                str(ENCODER_PATH),
                sess_options=so,
                providers=["CPUExecutionProvider"],
            )
        if _decoder_sess is None:
            if not DECODER_PATH.is_file():
                raise RuntimeError(f"Decoder ONNX missing: {DECODER_PATH}")
            so_dec = ort.SessionOptions()
            so_dec.intra_op_num_threads = min(4, INTRA_THREADS)
            so_dec.inter_op_num_threads = 1
            _decoder_sess = ort.InferenceSession(
                str(DECODER_PATH),
                sess_options=so_dec,
                providers=["CPUExecutionProvider"],
            )
        return _encoder_sess, _decoder_sess


def _decode_image_input(raw_or_uri: bytes | str) -> bytes:
    """Decode raw bytes, base64 strings, or `data:image/...;base64,...` URIs.

    Args:
        raw_or_uri: Image payload as bytes or base64/data-URI string.

    Returns:
        Validated raw image bytes.

    Raises:
        ValueError: When payload is empty, malformed, or exceeds `MAX_IMAGE_BYTES`.
    """
    if isinstance(raw_or_uri, bytes):
        data = raw_or_uri
    else:
        cleaned = raw_or_uri.strip()
        if cleaned.startswith("data:") and "," in cleaned:
            cleaned = cleaned.split(",", 1)[1].strip()
        cleaned = "".join(cleaned.split())
        if not cleaned or len(cleaned) > MAX_BASE64_CHARS:
            raise ValueError("Encoded image length out of bounds")
        try:
            data = base64.b64decode(cleaned, validate=True)
        except (binascii.Error, ValueError) as exc:
            raise ValueError("Invalid base64 image payload") from exc
    if not data or len(data) > MAX_IMAGE_BYTES:
        raise ValueError("Decoded image byte length out of bounds")
    return data


def _extract_embedding_image_bytes(raw_body: bytes, content_type: str) -> bytes:
    """Extract and validate image bytes from raw binary or JSON request body.

    Args:
        raw_body: Raw HTTP request payload bytes.
        content_type: Lowercased HTTP `Content-Type` header.

    Returns:
        Validated raw image bytes.
    """
    if "application/json" in content_type:
        parsed = json.loads(raw_body.decode("utf-8"))
        body = EmbeddingJsonRequest.model_validate(parsed)
        return _decode_image_input(body.image)
    return _decode_image_input(raw_body)


def _open_validated_image(image_data: bytes, mode: str) -> Image.Image:
    """Open an image while enforcing pixel-count decompression bomb limits.

    Args:
        image_data: Raw encoded image bytes.
        mode: Target Pillow color mode (`"RGB"`, `"RGBA"`, `"L"`).

    Returns:
        Converted Pillow Image instance.

    Raises:
        ValueError: When dimensions are non-positive or exceed `MAX_IMAGE_PIXELS`.
    """
    try:
        with Image.open(io.BytesIO(image_data)) as pil_img:
            width, height = pil_img.size
            if width <= 0 or height <= 0 or width * height > MAX_IMAGE_PIXELS:
                raise ValueError("Image pixel dimensions exceed safety limit")
            return pil_img.convert(mode)
    except (Image.DecompressionBombError, OSError) as exc:
        raise ValueError("Invalid or unsupported image") from exc


def _get_or_encode_raw(image_data: bytes) -> tuple[dict[str, Any], bool]:
    """Compute or fetch an in-RAM LRU cached SAM image embedding with singleflight.

    Args:
        image_data: Raw encoded image bytes.

    Returns:
        Tuple of `(cache_entry_dict, cache_hit)`.
    """
    digest = hashlib.sha256(image_data).hexdigest()
    while True:
        with _lock:
            hit = _raw_cache.get(digest)
            if hit is not None:
                _raw_cache.move_to_end(digest)
                return hit, True
            inflight = _inflight_events.get(digest)
            if inflight is None:
                inflight = threading.Event()
                _inflight_events[digest] = inflight
                is_leader = True
            else:
                is_leader = False
        if is_leader:
            break
        inflight.wait()

    try:
        enc_sess, _ = _get_sessions()
        pil_img = _open_validated_image(image_data, "RGB")
        cv_img = np.asarray(pil_img, dtype=np.uint8)
        orig_h, orig_w = int(cv_img.shape[0]), int(cv_img.shape[1])
        target_h, target_w = TARGET_HW
        scale = min(target_w / orig_w, target_h / orig_h)
        transform = np.array(
            [[scale, 0.0, 0.0], [0.0, scale, 0.0], [0.0, 0.0, 1.0]],
            dtype=np.float64,
        )
        warped = cv2.warpAffine(
            cv_img,
            transform[:2],
            (target_w, target_h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        in_name = enc_sess.get_inputs()[0].name
        emb = enc_sess.run(None, {in_name: warped.astype(np.float32)})[0]

        emb_f32 = np.asarray(emb, dtype=np.float32)
        emb_f32.setflags(write=False)
        transform.setflags(write=False)

        arr_f16 = np.asarray(emb_f32, dtype=np.float16)
        shape = [int(dim) for dim in arr_f16.shape]
        compressed = gzip.compress(
            arr_f16.astype("<f2", copy=False).tobytes(),
            compresslevel=6,
        )
        emb_b64 = base64.b64encode(compressed).decode("ascii")

        entry: dict[str, Any] = {
            "image_embedding": emb_f32,
            "embedding_b64": emb_b64,
            "embedding_shape": shape,
            "original_size": (orig_h, orig_w),
            "input_size": (target_h, target_w),
            "transform_matrix": transform,
        }
        with _lock:
            _raw_cache[digest] = entry
            _raw_cache.move_to_end(digest)
            while len(_raw_cache) > CACHE_LIMIT:
                _raw_cache.popitem(last=False)
        return entry, False
    finally:
        with _lock:
            event = _inflight_events.pop(digest, None)
            if event is not None:
                event.set()


def _get_preprocess_shape(old_h: int, old_w: int, long_side: int) -> tuple[int, int]:
    """Compute proportional SAM target dimensions for a given long side.

    Args:
        old_h: Input height.
        old_w: Input width.
        long_side: Target long-edge length.

    Returns:
        Tuple of `(new_height, new_width)`.
    """
    scale = float(long_side) / max(old_h, old_w)
    return int(old_h * scale + 0.5), int(old_w * scale + 0.5)


def _segment_points_sync(image_data: bytes, points: list[dict[str, Any]]) -> bytes:
    """Decode a point-prompted foreground mask at source image resolution.

    Args:
        image_data: Raw input image bytes.
        points: Foreground/background click point dicts (`x`, `y`, `label`).

    Returns:
        Single-channel PNG mask bytes (`0` or `255`).
    """
    entry, _ = _get_or_encode_raw(image_data)
    orig_h, orig_w = entry["original_size"]
    if not points:
        empty = Image.new("L", (orig_w, orig_h), 0)
        buf = io.BytesIO()
        empty.save(buf, format="PNG")
        return buf.getvalue()

    _, dec_sess = _get_sessions()
    input_size = entry["input_size"]
    transform = entry["transform_matrix"]

    pts = np.array(
        [[float(pt["x"]), float(pt["y"])] for pt in points],
        dtype=np.float64,
    )
    lbls = np.array(
        [
            0.0 if str(pt.get("label", "foreground")) in {"background", "0"} else 1.0
            for pt in points
        ],
        dtype=np.float32,
    )
    onnx_coord = np.concatenate([pts, np.array([[0.0, 0.0]])], axis=0)[None, :, :]
    onnx_label = np.concatenate(
        [lbls, np.array([-1.0], dtype=np.float32)],
        axis=0,
    )[None, :]

    new_h, new_w = _get_preprocess_shape(input_size[0], input_size[1], 1024)
    onnx_coord[..., 0] = onnx_coord[..., 0] * (new_w / input_size[1])
    onnx_coord[..., 1] = onnx_coord[..., 1] * (new_h / input_size[0])
    onnx_coord = np.concatenate(
        [
            onnx_coord.astype(np.float32),
            np.ones((1, onnx_coord.shape[1], 1), dtype=np.float32),
        ],
        axis=2,
    )
    onnx_coord = np.matmul(
        onnx_coord,
        transform.T.astype(np.float32),
    )[:, :, :2].astype(np.float32)

    raw_masks = dec_sess.run(
        None,
        {
            "image_embeddings": entry["image_embedding"],
            "point_coords": onnx_coord,
            "point_labels": onnx_label,
            "mask_input": np.zeros((1, 1, 256, 256), dtype=np.float32),
            "has_mask_input": np.zeros(1, dtype=np.float32),
            "orig_im_size": np.array(input_size, dtype=np.float32),
        },
    )[0]
    masks = np.asarray(raw_masks, dtype=np.float32)
    inv_m = np.linalg.inv(transform)[:2]
    packed = np.zeros((orig_h, orig_w), dtype=np.uint8)
    for mask_id in range(int(masks.shape[1])):
        warped_mask = cv2.warpAffine(
            masks[0, mask_id],
            inv_m,
            (orig_w, orig_h),
            flags=cv2.INTER_LINEAR,
            borderMode=cv2.BORDER_CONSTANT,
            borderValue=0,
        )
        packed[warped_mask > 0.0] = 255

    out_img = Image.fromarray(packed, mode="L")
    buf = io.BytesIO()
    out_img.save(buf, format="PNG")
    return buf.getvalue()


def _segment_points_b64_sync(image_data: bytes, points: list[dict[str, Any]]) -> str:
    """Compute point-prompted mask and base64-encode the PNG off the event loop.

    Args:
        image_data: Raw input image bytes.
        points: Foreground/background click points.

    Returns:
        Base64-encoded single-channel PNG mask string.
    """
    mask_png = _segment_points_sync(image_data, points)
    return base64.b64encode(mask_png).decode("ascii")


def _remove_background_sync(image_data: bytes) -> bytes:
    """Remove background using `rembg` (`u2net`) when available, else SAM center mask.

    Args:
        image_data: Raw input image bytes.

    Returns:
        RGBA PNG cutout bytes.
    """
    global _rembg_sess
    rgba = _open_validated_image(image_data, "RGBA")
    try:
        import rembg  # pyright: ignore[reportMissingImports]
        from rembg import session_factory  # pyright: ignore[reportMissingImports]

        with _rembg_lock:
            if _rembg_sess is None:
                so = ort.SessionOptions()
                so.intra_op_num_threads = INTRA_THREADS
                so.inter_op_num_threads = 1
                _rembg_sess = session_factory.new_session("u2net", sess_options=so)
        cutout = rembg.remove(image_data, session=_rembg_sess)
        if isinstance(cutout, (bytes, bytearray)):
            return bytes(cutout)
        if isinstance(cutout, Image.Image):
            buf = io.BytesIO()
            cutout.save(buf, format="PNG")
            return buf.getvalue()
        out_img = Image.fromarray(np.asarray(cutout, dtype=np.uint8))
        buf = io.BytesIO()
        out_img.save(buf, format="PNG")
        return buf.getvalue()
    except ImportError:
        center_pt = [
            {"x": rgba.width // 2, "y": rgba.height // 2, "label": "foreground"}
        ]
        mask_bytes = _segment_points_sync(image_data, center_pt)
        mask_l = _open_validated_image(mask_bytes, "L")
        rgba.putalpha(mask_l)
        buf = io.BytesIO()
        rgba.save(buf, format="PNG")
        return buf.getvalue()


def _remove_background_b64_sync(image_data: bytes) -> str:
    """Remove background and base64-encode the RGBA PNG off the event loop.

    Args:
        image_data: Raw input image bytes.

    Returns:
        Base64-encoded RGBA PNG cutout string.
    """
    cutout_png = _remove_background_sync(image_data)
    return base64.b64encode(cutout_png).decode("ascii")


class SegmentPoint(BaseModel):
    """Single click point prompt for `/images/segment`."""

    x: float
    y: float
    label: str | int = "foreground"


class SegmentRequest(BaseModel):
    """OpenAI-compatible `/images/segment` request payload."""

    image: str
    points: list[SegmentPoint] = Field(default_factory=list)
    prompt: str | None = None
    model: str | None = None


class RemoveBackgroundRequest(BaseModel):
    """OpenAI-compatible `/images/remove-background` request payload."""

    image: str
    model: str | None = None


class EmbeddingJsonRequest(BaseModel):
    """JSON wrapper for `/v1/sam/embedding`."""

    image: str


@asynccontextmanager
async def _lifespan(_app: FastAPI) -> AsyncGenerator[None]:
    """Pre-warm ONNX sessions at service startup and shut down the thread pool.

    Args:
        _app: FastAPI application instance.

    Yields:
        None during active application lifetime.
    """
    global _inference_executor
    await _run_inference(_get_sessions)
    try:
        yield
    finally:
        with _lock:
            executor = _inference_executor
            _inference_executor = None
        if executor is not None:
            executor.shutdown(wait=False, cancel_futures=True)


app = FastAPI(
    title="Remote SAM ONNX Inference Service",
    version="1.0.0",
    lifespan=_lifespan,
)
app.add_middleware(
    CORSMiddleware,
    allow_origins=[
        "http://localhost:5173",
        "http://127.0.0.1:5173",
        "http://localhost:3000",
        "http://127.0.0.1:3000",
    ],
    allow_methods=["GET", "POST", "OPTIONS"],
    allow_headers=["*"],
)
app.add_middleware(MaxBodySizeMiddleware, max_body_bytes=MAX_REQUEST_BODY_BYTES)


@app.get("/health")
async def health() -> dict[str, Any]:
    """Return remote SAM service readiness and cache telemetry.

    Returns:
        Dictionary describing loaded models, threads, and cached embeddings.
    """
    return {
        "status": "ok",
        "encoder_loaded": _encoder_sess is not None,
        "decoder_loaded": _decoder_sess is not None,
        "onnx_threads": INTRA_THREADS,
        "max_concurrency": MAX_CONCURRENCY,
        "cached_embeddings": len(_raw_cache),
        "decoder_bytes": DECODER_PATH.stat().st_size if DECODER_PATH.is_file() else 0,
    }


@app.post("/v1/sam/embedding", dependencies=[Depends(verify_api_key)])
async def compute_embedding(request: Request) -> dict[str, Any]:
    """Compute or retrieve a compressed `float16 + gzip` SAM embedding payload.

    Args:
        request: Raw binary or JSON HTTP request containing image bytes.

    Returns:
        Dictionary matching `SamEmbeddingPayload` schema.

    Raises:
        HTTPException: 400 when image bytes cannot be decoded or validated.
    """
    ct = (request.headers.get("content-type") or "").lower()
    raw_body = await request.body()
    try:
        image_bytes = await asyncio.to_thread(
            _extract_embedding_image_bytes, raw_body, ct
        )
    except Exception:
        logger.warning("Rejected invalid /v1/sam/embedding payload", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image payload",
        ) from None

    t0 = time.perf_counter()
    try:
        entry, hit = await _run_inference(_get_or_encode_raw, image_bytes)
    except ValueError:
        logger.warning("Rejected invalid image dimensions or format", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or unsupported image",
        ) from None
    orig_h, orig_w = entry["original_size"]
    in_h, in_w = entry["input_size"]
    matrix = [[float(val) for val in row] for row in entry["transform_matrix"].tolist()]
    return {
        "embedding_b64": entry["embedding_b64"],
        "embedding_shape": entry["embedding_shape"],
        "dtype": "float16",
        "compression": "gzip",
        "original_width": orig_w,
        "original_height": orig_h,
        "input_width": in_w,
        "input_height": in_h,
        "transform_matrix": matrix,
        "remote_cached": hit,
        "compute_ms": round((time.perf_counter() - t0) * 1000.0, 2),
    }


@app.get("/v1/sam/decoder-model", dependencies=[Depends(verify_api_key)])
async def get_decoder_model() -> FileResponse:
    """Stream the quantized SAM ONNX decoder binary for `onnxruntime-web`.

    Returns:
        `FileResponse` streaming `sam_vit_b_01ec64.decoder.quant.onnx`.

    Raises:
        HTTPException: 404 when the local ONNX decoder file is absent.
    """
    if not DECODER_PATH.is_file():
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Decoder ONNX file not found",
        )
    return FileResponse(
        path=DECODER_PATH,
        media_type="application/octet-stream",
        headers={"Cache-Control": "public, max-age=86400"},
    )


@app.post("/images/segment", dependencies=[Depends(verify_api_key)])
async def openai_compatible_segment(payload: SegmentRequest) -> dict[str, Any]:
    """Execute point-prompted SAM segmentation (`OpenAICompatibleAdapter` contract).

    Args:
        payload: Base64/data-URI image and foreground/background click points.

    Returns:
        Dictionary with base64 PNG `mask`.

    Raises:
        HTTPException: 400 when image bytes are invalid, or 422 on prompt-only requests.
    """
    if payload.prompt and not payload.points:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_ENTITY,
            detail=(
                "Text prompt segmentation is not supported by remote SAM; "
                "provide click points"
            ),
        )
    try:
        image_bytes = await asyncio.to_thread(_decode_image_input, payload.image)
    except Exception:
        logger.warning("Rejected invalid /images/segment payload", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image data URI",
        ) from None
    try:
        mask_b64 = await _run_inference(
            _segment_points_b64_sync,
            image_bytes,
            [pt.model_dump() for pt in payload.points],
        )
    except ValueError:
        logger.warning("Rejected invalid /images/segment image", exc_info=True)
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or unsupported image",
        ) from None
    return {"mask": mask_b64}


@app.post("/images/remove-background", dependencies=[Depends(verify_api_key)])
async def openai_compatible_remove_background(
    payload: RemoveBackgroundRequest,
) -> dict[str, Any]:
    """Execute background cutout (`OpenAICompatibleAdapter` contract).

    Args:
        payload: Base64/data-URI image payload.

    Returns:
        Dictionary with base64 RGBA PNG `image`.

    Raises:
        HTTPException: 400 when image bytes are invalid.
    """
    try:
        image_bytes = await asyncio.to_thread(_decode_image_input, payload.image)
    except Exception:
        logger.warning(
            "Rejected invalid /images/remove-background payload", exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid image data URI",
        ) from None
    try:
        cutout_b64 = await _run_inference(_remove_background_b64_sync, image_bytes)
    except ValueError:
        logger.warning(
            "Rejected invalid /images/remove-background image", exc_info=True
        )
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid or unsupported image",
        ) from None
    return {"image": cutout_b64}
