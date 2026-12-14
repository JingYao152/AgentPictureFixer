"""SAM image embedding extraction, float16+gzip packing, and Redis caching."""

from __future__ import annotations

import asyncio
import base64
import binascii
import gzip
import hashlib
import io
import json
import logging
import math
import os
from pathlib import Path
import tempfile
from typing import Any, cast
import uuid
import zlib

import httpx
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
MAX_REMOTE_DECODER_BYTES = 64 * 1024 * 1024
MAX_REMOTE_EMBEDDING_RESPONSE_BYTES = 16 * 1024 * 1024
MAX_EMBEDDING_RAW_BYTES = 16 * 1024 * 1024

_INFLIGHT_EMBEDDINGS: dict[str, asyncio.Task[dict[str, Any]]] = {}
_BINARY_REDIS_CLIENT: aioredis.Redis | None = None
_BINARY_REDIS_CLIENT_LOOP: asyncio.AbstractEventLoop | None = None
_REMOTE_SAM_CLIENT: httpx.AsyncClient | None = None
_REMOTE_SAM_CLIENT_LOOP: asyncio.AbstractEventLoop | None = None
_DECODER_DOWNLOAD_LOCKS: dict[tuple[int, str], asyncio.Lock] = {}


def _current_running_loop() -> asyncio.AbstractEventLoop | None:
    """Return the active event loop if inside an async context, else None.

    Returns:
        Running `asyncio.AbstractEventLoop` or None when invoked synchronously.
    """
    try:
        return asyncio.get_running_loop()
    except RuntimeError:
        return None


def _get_remote_sam_client() -> httpx.AsyncClient:
    """Return a loop-bound shared async HTTP client with no redirects.

    Returns:
        Configured `httpx.AsyncClient` instance for remote SAM requests.
    """
    global _REMOTE_SAM_CLIENT, _REMOTE_SAM_CLIENT_LOOP
    loop = _current_running_loop()
    loop_changed = loop is not None and (
        _REMOTE_SAM_CLIENT_LOOP is not loop
        or (_REMOTE_SAM_CLIENT_LOOP is not None and _REMOTE_SAM_CLIENT_LOOP.is_closed())
    )
    if _REMOTE_SAM_CLIENT is None or _REMOTE_SAM_CLIENT.is_closed or loop_changed:
        _REMOTE_SAM_CLIENT = httpx.AsyncClient(
            follow_redirects=False,
            limits=httpx.Limits(max_connections=20, max_keepalive_connections=10),
        )
        _REMOTE_SAM_CLIENT_LOOP = loop
    return _REMOTE_SAM_CLIENT


async def close_sam_embedding_clients() -> None:
    """Close shared remote SAM HTTP and binary Redis clients on lifespan shutdown."""
    global _REMOTE_SAM_CLIENT, _REMOTE_SAM_CLIENT_LOOP
    global _BINARY_REDIS_CLIENT, _BINARY_REDIS_CLIENT_LOOP
    loop = asyncio.get_running_loop()

    remote_client = _REMOTE_SAM_CLIENT
    remote_loop = _REMOTE_SAM_CLIENT_LOOP
    _REMOTE_SAM_CLIENT = None
    _REMOTE_SAM_CLIENT_LOOP = None
    if (
        remote_client is not None
        and not remote_client.is_closed
        and remote_loop is loop
    ):
        await remote_client.aclose()

    binary_client = _BINARY_REDIS_CLIENT
    binary_loop = _BINARY_REDIS_CLIENT_LOOP
    _BINARY_REDIS_CLIENT = None
    _BINARY_REDIS_CLIENT_LOOP = None
    if binary_client is not None and binary_loop is loop:
        await binary_client.aclose()

    loop_id = id(loop)
    stale_keys = [key for key in _DECODER_DOWNLOAD_LOCKS if key[0] == loop_id]
    for key in stale_keys:
        _DECODER_DOWNLOAD_LOCKS.pop(key, None)


def _remote_sam_headers(*, content_type: str | None = None) -> dict[str, str]:
    """Build HTTP headers including optional Bearer token for remote SAM calls.

    Args:
        content_type: Optional `Content-Type` header value.

    Returns:
        Dictionary of HTTP request headers.
    """
    headers: dict[str, str] = {}
    if content_type:
        headers["Content-Type"] = content_type
    api_key = (getattr(settings, "sam_remote_api_key", None) or "").strip()
    if api_key:
        headers["Authorization"] = f"Bearer {api_key}"
    return headers


def _parse_positive_int(raw: dict[str, Any], key: str) -> int:
    """Validate and extract a strictly positive integer field from a JSON object.

    Args:
        raw: Parsed JSON dictionary.
        key: Field name to extract.

    Returns:
        Validated strictly positive integer value.

    Raises:
        SamEmbeddingUnavailableError: When the value is missing or not a positive int.
    """
    val = raw.get(key)
    if isinstance(val, bool) or not isinstance(val, int) or val <= 0:
        raise SamEmbeddingUnavailableError(
            f"Remote SAM returned invalid {key}: expected positive integer"
        )
    return val


def _validate_remote_embedding_payload(raw: object) -> dict[str, Any]:
    """Validate remote SAM embedding schema, numeric finiteness, and gzip integrity.

    Args:
        raw: Parsed JSON payload returned by `{SAM_REMOTE_URL}/v1/sam/embedding`.

    Returns:
        Validated normalized embedding payload dictionary safe for Redis caching.

    Raises:
        SamEmbeddingUnavailableError: When any required field, dimension, matrix
            entry, or compressed tensor blob fails validation.
    """
    if not isinstance(raw, dict):
        raise SamEmbeddingUnavailableError("Remote SAM returned non-object payload")

    if raw.get("dtype") != "float16" or raw.get("compression") != "gzip":
        raise SamEmbeddingUnavailableError(
            "Remote SAM returned unsupported dtype or compression"
        )

    embedding_b64 = raw.get("embedding_b64")
    if not isinstance(embedding_b64, str) or not embedding_b64.strip():
        raise SamEmbeddingUnavailableError("Remote SAM returned empty embedding_b64")

    raw_shape = raw.get("embedding_shape")
    if not isinstance(raw_shape, list) or len(raw_shape) != 4:
        raise SamEmbeddingUnavailableError("Remote SAM returned non-4D shape")
    shape: list[int] = []
    for dim in raw_shape:
        if isinstance(dim, bool) or not isinstance(dim, int) or dim <= 0:
            raise SamEmbeddingUnavailableError("Remote SAM returned non-positive shape")
        shape.append(dim)

    expected_bytes = math.prod(shape) * 2
    if expected_bytes <= 0 or expected_bytes > MAX_EMBEDDING_RAW_BYTES:
        raise SamEmbeddingUnavailableError(
            "Remote SAM embedding byte size exceeds safety limit"
        )

    orig_w = _parse_positive_int(raw, "original_width")
    orig_h = _parse_positive_int(raw, "original_height")
    input_w = _parse_positive_int(raw, "input_width")
    input_h = _parse_positive_int(raw, "input_height")

    raw_matrix = raw.get("transform_matrix")
    if not isinstance(raw_matrix, list) or len(raw_matrix) != 3:
        raise SamEmbeddingUnavailableError("Remote SAM returned invalid matrix")
    matrix: list[list[float]] = []
    for row in raw_matrix:
        if not isinstance(row, list) or len(row) != 3:
            raise SamEmbeddingUnavailableError("Remote SAM returned invalid matrix row")
        parsed_row: list[float] = []
        for entry in row:
            if isinstance(entry, bool) or not isinstance(entry, (int, float)):
                raise SamEmbeddingUnavailableError(
                    "Remote SAM returned non-numeric matrix entry"
                )
            fval = float(entry)
            if not math.isfinite(fval):
                raise SamEmbeddingUnavailableError(
                    "Remote SAM returned non-finite matrix entry"
                )
            parsed_row.append(fval)
        matrix.append(parsed_row)

    try:
        raw_gzip = base64.b64decode(embedding_b64, validate=True)
        decomp = zlib.decompressobj(16 + zlib.MAX_WBITS)
        decompressed = decomp.decompress(raw_gzip, expected_bytes + 1)
    except (binascii.Error, ValueError, zlib.error) as exc:
        raise SamEmbeddingUnavailableError(
            "Remote SAM returned corrupt gzipped embedding"
        ) from exc

    if len(decompressed) != expected_bytes or not decomp.eof:
        raise SamEmbeddingUnavailableError(
            "Remote SAM embedding size does not match declared shape"
        )

    return {
        "embedding_b64": embedding_b64,
        "embedding_shape": shape,
        "dtype": "float16",
        "compression": "gzip",
        "original_width": orig_w,
        "original_height": orig_h,
        "input_width": input_w,
        "input_height": input_h,
        "transform_matrix": matrix,
        "decoder_model_url": DECODER_MODEL_API_PATH,
    }


async def fetch_remote_embedding_payload(image_data: bytes) -> dict[str, Any]:
    """Delegate SAM image embedding computation to a remote inference service.

    Streams the response with `MAX_REMOTE_EMBEDDING_RESPONSE_BYTES` bound and
    validates payload schema, finiteness, and gzipped tensor integrity before
    returning or caching.

    Args:
        image_data: Encoded source image bytes.

    Returns:
        Validated serializable SAM embedding payload dictionary.

    Raises:
        SamEmbeddingUnavailableError: When `SAM_REMOTE_URL` is unset, unreachable,
            exceeds the response byte cap, or returns an invalid payload.
    """
    remote_base = (getattr(settings, "sam_remote_url", None) or "").strip().rstrip("/")
    if not remote_base:
        raise SamEmbeddingUnavailableError("Remote SAM service URL is not configured")

    timeout = float(getattr(settings, "sam_remote_timeout_seconds", 60.0))
    client = _get_remote_sam_client()
    try:
        async with client.stream(
            "POST",
            f"{remote_base}/v1/sam/embedding",
            content=image_data,
            headers=_remote_sam_headers(content_type="application/octet-stream"),
            timeout=timeout,
        ) as response:
            if response.status_code != 200:
                raise SamEmbeddingUnavailableError(
                    f"Remote SAM service returned HTTP {response.status_code}"
                )
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_REMOTE_EMBEDDING_RESPONSE_BYTES:
                    raise SamEmbeddingUnavailableError(
                        "Remote SAM embedding response exceeded byte cap"
                    )
                chunks.append(chunk)
            body_bytes = b"".join(chunks)

        raw = json.loads(body_bytes.decode("utf-8"))
        return await asyncio.to_thread(_validate_remote_embedding_payload, raw)
    except SamEmbeddingUnavailableError:
        raise
    except Exception as exc:
        raise SamEmbeddingUnavailableError(
            f"Remote SAM embedding request failed: {type(exc).__name__}"
        ) from exc


async def fetch_remote_decoder_onnx_bytes() -> bytes | None:
    """Fetch the quantized SAM ONNX decoder binary from `SAM_REMOTE_URL` if set.

    Enforces `MAX_REMOTE_DECODER_BYTES` while streaming so an oversized upstream
    response cannot exhaust local API gateway memory.

    Returns:
        Raw `.onnx` model bytes when `SAM_REMOTE_URL` succeeds, else None.
    """
    remote_base = (getattr(settings, "sam_remote_url", None) or "").strip().rstrip("/")
    if not remote_base:
        return None
    timeout = float(getattr(settings, "sam_remote_timeout_seconds", 60.0))
    client = _get_remote_sam_client()
    try:
        async with client.stream(
            "GET",
            f"{remote_base}/v1/sam/decoder-model",
            headers=_remote_sam_headers(),
            timeout=timeout,
        ) as response:
            if response.status_code != 200:
                return None
            chunks: list[bytes] = []
            total = 0
            async for chunk in response.aiter_bytes():
                total += len(chunk)
                if total > MAX_REMOTE_DECODER_BYTES:
                    logger.warning(
                        "Remote SAM decoder exceeded %d bytes cap",
                        MAX_REMOTE_DECODER_BYTES,
                    )
                    return None
                chunks.append(chunk)
            return b"".join(chunks) if total > 0 else None
    except Exception:
        logger.warning("Failed to fetch remote SAM ONNX decoder model")
        return None


def _remote_decoder_cache_path(remote_base: str) -> Path:
    """Build deterministic local temp cache path for a remote SAM decoder binary.

    Args:
        remote_base: Normalized base URL of the remote SAM service.

    Returns:
        Path to the local cache file under the system temp directory.
    """
    digest = hashlib.sha256(remote_base.encode("utf-8")).hexdigest()[:16]
    return (
        Path(tempfile.gettempdir())
        / "agent_picture_fixer_sam_cache"
        / f"decoder-{digest}.onnx"
    )


def _write_file_atomic(target: Path, data: bytes) -> Path:
    """Write bytes atomically via a sibling temp file and `os.replace`.

    Args:
        target: Destination file path.
        data: Raw bytes to write.

    Returns:
        Destination file path after atomic replacement.
    """
    target.parent.mkdir(parents=True, exist_ok=True)
    tmp_path = target.with_name(f".{target.name}.{os.getpid()}.{uuid.uuid4().hex}.tmp")
    try:
        tmp_path.write_bytes(data)
        os.replace(tmp_path, target)
    except Exception:
        tmp_path.unlink(missing_ok=True)
        raise
    return target


async def ensure_remote_decoder_onnx_path() -> Path | None:
    """Ensure the remote SAM ONNX decoder is cached locally on disk for FileResponse.

    Downloads the decoder binary at most once per configured `SAM_REMOTE_URL` using
    a per-loop singleflight lock and atomic rename so subsequent browser requests
    stream straight from disk without repeated 8MB upstream fetches.

    Returns:
        Path to the locally cached `.onnx` decoder file, or None when unavailable.
    """
    remote_base = (getattr(settings, "sam_remote_url", None) or "").strip().rstrip("/")
    if not remote_base:
        return None

    cache_path = _remote_decoder_cache_path(remote_base)
    if cache_path.is_file() and cache_path.stat().st_size > 0:
        return cache_path

    loop_key = (id(asyncio.get_running_loop()), remote_base)
    lock = _DECODER_DOWNLOAD_LOCKS.setdefault(loop_key, asyncio.Lock())
    async with lock:
        if cache_path.is_file() and cache_path.stat().st_size > 0:
            return cache_path
        remote_bytes = await fetch_remote_decoder_onnx_bytes()
        if remote_bytes is None:
            return None
        return await asyncio.to_thread(_write_file_atomic, cache_path, remote_bytes)


def _resolve_binary_redis_client(redis_client: aioredis.Redis) -> aioredis.Redis:
    """Return a binary-safe Cache Redis client (`decode_responses=False`) for v2 blobs.

    When the caller passes a production `redis-py` client configured with
    `decode_responses=True`, reading raw gzip bytes would raise
    `UnicodeDecodeError`. In that case we lazily construct a loop-bound shared
    binary Cache Redis client preferring `settings.cache_redis_url` (with explicit
    pool bounds) while preserving mock/test clients verbatim.
    """
    global _BINARY_REDIS_CLIENT, _BINARY_REDIS_CLIENT_LOOP
    pool = getattr(redis_client, "connection_pool", None)
    conn_kwargs = getattr(pool, "connection_kwargs", None)
    if isinstance(conn_kwargs, dict) and conn_kwargs.get("decode_responses") is True:
        loop = _current_running_loop()
        loop_changed = loop is not None and (
            _BINARY_REDIS_CLIENT_LOOP is not loop
            or (
                _BINARY_REDIS_CLIENT_LOOP is not None
                and _BINARY_REDIS_CLIENT_LOOP.is_closed()
            )
        )
        if _BINARY_REDIS_CLIENT is None or loop_changed:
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
            _BINARY_REDIS_CLIENT_LOOP = loop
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
    meta_bytes = json.dumps(meta, separators=(",", ":"), allow_nan=False).encode(
        "utf-8"
    )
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

    loop = asyncio.get_running_loop()
    existing_task = _INFLIGHT_EMBEDDINGS.get(digest)
    if (
        existing_task is not None
        and existing_task.get_loop() is loop
        and not existing_task.done()
    ):
        shared_payload = await asyncio.shield(existing_task)
        return dict(shared_payload), True

    binary_client = _resolve_binary_redis_client(redis_client)

    async def _compute_and_cache() -> dict[str, Any]:
        cached_after = await _read_cached_embedding(redis_client, digest)
        if cached_after is not None:
            return cached_after
        remote_url = (getattr(settings, "sam_remote_url", None) or "").strip()
        if remote_url:
            computed = await fetch_remote_embedding_payload(image_data)
        else:
            computed = await asyncio.to_thread(
                _compute_embedding_payload_sync, image_data
            )
        binary_blob = await asyncio.to_thread(_encode_binary_cache_blob, computed)
        v2_key = f"{SAM_EMBEDDING_BINARY_CACHE_PREFIX}{digest}"
        try:
            await binary_client.setex(v2_key, ttl_seconds, binary_blob)
        except Exception:
            logger.warning("Failed to write SAM binary cache for %s", digest[:12])
        return computed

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
