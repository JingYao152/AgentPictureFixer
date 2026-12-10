"""SAM image embedding extraction, float16+gzip packing, and Redis caching."""

from __future__ import annotations

import asyncio
import base64
import gzip
import hashlib
import io
import json
import logging
import os
from pathlib import Path
from typing import Any, cast

import redis.asyncio as aioredis

from app.core.config import settings
from app.providers.adapters import AdapterError
from app.providers.local_cv_adapter import (
    _cv_module,
    _encode_embedding,
    _pil_image,
    _sam_session_instance,
    local_cv_available,
)

logger = logging.getLogger(__name__)

SAM_EMBEDDING_CACHE_TTL_SECONDS = 900
SAM_EMBEDDING_CACHE_PREFIX = "sam:embedding:"
SAM_EMBEDDING_BINARY_CACHE_PREFIX = "sam:embedding:v2:"
DECODER_MODEL_API_PATH = "/api/sessions/segmentation/decoder-model"

_INFLIGHT_EMBEDDINGS: dict[str, asyncio.Task[dict[str, Any]]] = {}
_BINARY_REDIS_CLIENT: aioredis.Redis | None = None


def _resolve_binary_redis_client(redis_client: aioredis.Redis) -> aioredis.Redis:
    """Return a binary-safe Cache Redis client (`decode_responses=False`) for v2 blobs.

    When the caller passes a production `redis-py` client configured with
    `decode_responses=True`, reading raw gzip bytes would raise
    `UnicodeDecodeError`. In that case we lazily construct a shared binary
    Cache Redis client preferring `settings.cache_redis_url` (with explicit
    pool bounds) while preserving mock/test clients verbatim.
    """
    global _BINARY_REDIS_CLIENT
    pool = getattr(redis_client, "connection_pool", None)
    conn_kwargs = getattr(pool, "connection_kwargs", None)
    if isinstance(conn_kwargs, dict) and conn_kwargs.get("decode_responses") is True:
        if _BINARY_REDIS_CLIENT is None:
            cache_url = getattr(settings, "cache_redis_url", None) or settings.redis_url
            _BINARY_REDIS_CLIENT = aioredis.from_url(
                cache_url,
                decode_responses=False,
                max_connections=getattr(settings, "redis_max_connections", 200),
                socket_timeout=getattr(settings, "redis_socket_timeout", 5.0),
                socket_connect_timeout=getattr(
                    settings, "redis_socket_connect_timeout", 5.0
                ),
                health_check_interval=getattr(
                    settings, "redis_health_check_interval", 30
                ),
            )
        return _BINARY_REDIS_CLIENT
    return redis_client


def _suppress_task_exception(task: asyncio.Task[dict[str, Any]]) -> None:
    """Retrieve task exception when done so unawaited failures do not warn."""
    if not task.cancelled():
        _ = task.exception()


def _encode_binary_cache_blob(payload: dict[str, Any]) -> bytes:
    """Pack an embedding payload into a gzip-compressed binary Redis value.

    Stores the raw gzipped float16 tensor directly without base64 bloat,
    prefixed by a 4-byte length and UTF-8 JSON metadata header.

    Args:
        payload: Embedding payload dictionary containing `embedding_b64`.

    Returns:
        Compact binary bytes suitable for direct Redis storage.
    """
    meta = {k: v for k, v in payload.items() if k != "embedding_b64"}
    meta_bytes = json.dumps(meta, separators=(",", ":")).encode("utf-8")
    raw_gzip = base64.b64decode(str(payload["embedding_b64"]))
    return len(meta_bytes).to_bytes(4, "big") + meta_bytes + raw_gzip


def _decode_binary_cache_blob(blob: bytes) -> dict[str, Any]:
    """Unpack a binary Redis cache blob back into the API response dict shape.

    Args:
        blob: Binary payload previously written by `_encode_binary_cache_blob`.

    Returns:
        Reconstructed embedding payload dictionary including `embedding_b64`.
    """
    meta_len = int.from_bytes(blob[:4], "big")
    meta = cast("dict[str, Any]", json.loads(blob[4 : 4 + meta_len].decode("utf-8")))
    raw_gzip = blob[4 + meta_len :]
    return {
        "embedding_b64": base64.b64encode(raw_gzip).decode("ascii"),
        **meta,
    }


class SamEmbeddingUnavailableError(RuntimeError):
    """Raised when local SAM ONNX encoding is unavailable."""


def pack_embedding_float16_gzip(
    embedding_array: Any,  # ruff: ignore[any-type] - optional numpy ndarray
) -> tuple[str, list[int]]:
    """Quantize a float32/float16 numpy embedding to float16 and gzip-compress it.

    Args:
        embedding_array: Numpy array produced by the SAM ONNX encoder.

    Returns:
        Tuple of `(base64_gzip_payload, tensor_shape)`.
    """
    numpy = _cv_module("numpy")
    arr = numpy.asarray(embedding_array, dtype=numpy.float16)
    shape = [int(dim) for dim in arr.shape]
    raw_bytes = arr.astype("<f2", copy=False).tobytes()
    compressed = gzip.compress(raw_bytes, compresslevel=6)
    return base64.b64encode(compressed).decode("ascii"), shape


def _compute_embedding_payload_sync(image_data: bytes) -> dict[str, Any]:
    """Compute a serializable SAM embedding payload synchronously.

    Args:
        image_data: Encoded source image bytes.

    Returns:
        Dictionary containing base64 gzipped float16 tensor and geometry metadata.

    Raises:
        SamEmbeddingUnavailableError: When local CV/SAM dependencies are missing.
    """
    if not local_cv_available():
        raise SamEmbeddingUnavailableError(
            "Local SAM ONNX dependencies are not installed"
        )
    try:
        image_module = _pil_image()
        source = image_module.open(io.BytesIO(image_data)).convert("RGB")
        session = _sam_session_instance()
        raw = _encode_embedding(session, source)
    except AdapterError as exc:
        raise SamEmbeddingUnavailableError(str(exc)) from exc
    except Exception as exc:
        raise SamEmbeddingUnavailableError(
            f"Failed to compute SAM embedding: {type(exc).__name__}"
        ) from exc

    embedding_b64, shape = pack_embedding_float16_gzip(raw["image_embedding"])
    orig_h, orig_w = raw["original_size"]
    input_h, input_w = raw["input_size"]
    matrix = [[float(val) for val in row] for row in raw["transform_matrix"].tolist()]
    return {
        "embedding_b64": embedding_b64,
        "embedding_shape": shape,
        "dtype": "float16",
        "compression": "gzip",
        "original_width": int(orig_w),
        "original_height": int(orig_h),
        "input_width": int(input_w),
        "input_height": int(input_h),
        "transform_matrix": matrix,
        "decoder_model_url": DECODER_MODEL_API_PATH,
    }


async def _read_cached_embedding(
    redis_client: aioredis.Redis,
    digest: str,
) -> dict[str, Any] | None:
    """Read a cached SAM embedding from v2 binary key or legacy v1 JSON key.

    Args:
        redis_client: Active async Redis client.
        digest: SHA-256 hex digest of the source image.

    Returns:
        Cached payload dict if found and valid, else None.
    """
    v2_key = f"{SAM_EMBEDDING_BINARY_CACHE_PREFIX}{digest}"
    binary_client = _resolve_binary_redis_client(redis_client)
    try:
        cached_v2 = await binary_client.get(v2_key)
        if isinstance(cached_v2, (bytes, bytearray)) and len(cached_v2) > 4:
            return await asyncio.to_thread(_decode_binary_cache_blob, bytes(cached_v2))
        if isinstance(cached_v2, str) and cached_v2:
            raw_bytes = cached_v2.encode("latin-1")
            if len(raw_bytes) > 4:
                return await asyncio.to_thread(_decode_binary_cache_blob, raw_bytes)
    except Exception:
        logger.warning("Failed to read SAM binary cache for %s", digest[:12])

    legacy_key = f"{SAM_EMBEDDING_CACHE_PREFIX}{digest}"
    try:
        cached_raw = await redis_client.get(legacy_key)
        if cached_raw:
            cached_str = (
                cached_raw.decode("utf-8")
                if isinstance(cached_raw, bytes)
                else str(cached_raw)
            )
            return cast("dict[str, Any]", json.loads(cached_str))
    except Exception:
        logger.warning("Failed to read legacy SAM embedding cache for %s", digest[:12])
    return None


async def get_or_compute_sam_embedding(
    image_data: bytes,
    redis_client: aioredis.Redis,
    *,
    ttl_seconds: int = SAM_EMBEDDING_CACHE_TTL_SECONDS,
) -> tuple[dict[str, Any], bool]:
    """Retrieve a cached SAM embedding from Redis or compute once via singleflight.

    Args:
        image_data: Encoded source image bytes.
        redis_client: Active async Redis client.
        ttl_seconds: Cache expiration window in seconds.

    Returns:
        Tuple of `(payload_dict, cache_hit)`.
    """
    digest = await asyncio.to_thread(
        lambda data: hashlib.sha256(data).hexdigest(), image_data
    )

    cached = await _read_cached_embedding(redis_client, digest)
    if cached is not None:
        return cached, True

    existing_task = _INFLIGHT_EMBEDDINGS.get(digest)
    if existing_task is not None:
        shared_payload = await asyncio.shield(existing_task)
        return dict(shared_payload), True

    binary_client = _resolve_binary_redis_client(redis_client)

    async def _compute_and_cache() -> dict[str, Any]:
        cached_after = await _read_cached_embedding(redis_client, digest)
        if cached_after is not None:
            return cached_after
        computed = await asyncio.to_thread(_compute_embedding_payload_sync, image_data)
        binary_blob = await asyncio.to_thread(_encode_binary_cache_blob, computed)
        v2_key = f"{SAM_EMBEDDING_BINARY_CACHE_PREFIX}{digest}"
        try:
            await binary_client.setex(v2_key, ttl_seconds, binary_blob)
        except Exception:
            logger.warning("Failed to write SAM binary cache for %s", digest[:12])
        return computed

    loop = asyncio.get_running_loop()
    task: asyncio.Task[dict[str, Any]] = loop.create_task(_compute_and_cache())
    task.add_done_callback(_suppress_task_exception)
    _INFLIGHT_EMBEDDINGS[digest] = task

    def _cleanup(_done: asyncio.Task[dict[str, Any]]) -> None:
        if _INFLIGHT_EMBEDDINGS.get(digest) is task:
            _INFLIGHT_EMBEDDINGS.pop(digest, None)

    task.add_done_callback(_cleanup)
    payload = await asyncio.shield(task)
    return dict(payload), False


def find_local_decoder_onnx_path() -> Path | None:
    """Locate a quantized SAM ONNX decoder model on local disk if present.

    Checks `SAM_DECODER_ONNX_PATH` first, then `~/.u2net/`, then paths resolved
    relative to the backend and repository roots rather than process cwd.

    Returns:
        Path to the local `.onnx` decoder file, or None when absent.
    """
    env_path = os.environ.get("SAM_DECODER_ONNX_PATH", "").strip()
    backend_root = Path(__file__).resolve().parents[2]
    repo_root = Path(__file__).resolve().parents[3]
    candidates: list[Path] = []
    if env_path:
        candidates.append(Path(env_path).expanduser())
    candidates.extend(
        [
            Path.home() / ".u2net" / "vit_b-decoder-quant.onnx",
            Path.home() / ".u2net" / "sam_vit_b_01ec64.decoder.onnx",
            backend_root / "models" / "sam2.1-hiera-tiny-decoder.onnx",
            repo_root / "models" / "sam2.1-hiera-tiny-decoder.onnx",
        ]
    )
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return None
