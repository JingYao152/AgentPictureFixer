"""Storage service supporting local filesystem and S3 backends."""

from __future__ import annotations

import asyncio
from contextlib import AsyncExitStack
import mimetypes
from pathlib import Path
import stat
from typing import Any

import aioboto3
import aiofiles
import aiofiles.os
from botocore.config import Config
from botocore.exceptions import ClientError

from app.core.config import settings

_S3_BOTOCORE_CONFIG = Config(
    max_pool_connections=100,
    retries={"max_attempts": 3, "mode": "adaptive"},
    connect_timeout=5,
    read_timeout=30,
)
_S3_NOT_FOUND_CODES = frozenset({"404", "NoSuchKey", "NotFound"})


class StorageService:
    """Multi-backend object storage manager for user assets and mask binaries."""

    def __init__(self, local_root: Path | None = None) -> None:
        """Initialize storage service with configured provider.

        Args:
            local_root: Optional custom directory path for local storage provider.
        """
        self.provider = settings.storage_provider
        self.bucket = settings.storage_bucket
        self.local_root = local_root or Path(__file__).resolve().parents[2] / "storage"
        self._session = aioboto3.Session()
        self._exit_stack: AsyncExitStack | None = None
        self._s3_client: Any = None
        self._client_lock = asyncio.Lock()

    def _get_local_path(self, storage_key: str) -> Path:
        """Resolve a storage key to a secure local filesystem path.

        Args:
            storage_key: Relative storage path key.

        Returns:
            Resolved absolute Path within `self.local_root`.

        Raises:
            ValueError: When the resolved path escapes `self.local_root`.
        """
        clean_key = storage_key.lstrip("/")
        root = self.local_root.resolve()
        resolved = (root / clean_key).resolve()
        if not resolved.is_relative_to(root):
            raise ValueError(f"Invalid storage key outside local root: {storage_key}")
        return resolved

    def _get_s3_client(self) -> Any:  # ruff: ignore[any-type]
        """Context manager provider for an asynchronous aioboto3 S3 client.

        Returns:
            Asynchronous S3 client context manager.
        """
        return self._session.client(
            "s3",
            endpoint_url=settings.storage_endpoint_url,
            aws_access_key_id=settings.storage_access_key,
            aws_secret_access_key=settings.storage_secret_key,
            region_name=settings.storage_region,
            config=_S3_BOTOCORE_CONFIG,
        )

    async def startup(self) -> None:
        """Initialize the process-level S3 client singleton idempotently."""
        if self.provider == "local":
            return
        async with self._client_lock:
            if self._s3_client is not None:
                return
            stack = AsyncExitStack()
            try:
                client = await stack.enter_async_context(self._get_s3_client())
            except Exception:
                await stack.aclose()
                raise
            self._exit_stack = stack
            self._s3_client = client

    async def shutdown(self) -> None:
        """Close the process-level S3 client singleton and release resources."""
        async with self._client_lock:
            stack = self._exit_stack
            self._exit_stack = None
            self._s3_client = None
            if stack is not None:
                await stack.aclose()

    async def _ensure_s3_client(self) -> Any:  # ruff: ignore[any-type]
        """Return the active S3 client singleton, initializing lazily if needed.

        Returns:
            Active aioboto3 S3 client.
        """
        if self._s3_client is not None:
            return self._s3_client
        await self.startup()
        return self._s3_client

    def ensure_production_storage_configured(self) -> None:
        """Guard against running ephemeral local filesystem storage in production.

        Raises:
            RuntimeError: When `settings.env` is `production` and provider is `local`.
        """
        if settings.env.strip().lower() == "production" and self.provider == "local":
            raise RuntimeError(
                "Local filesystem storage provider is not permitted in production; "
                "configure an S3-compatible storage provider."
            )

    async def generate_presigned_upload_url(
        self, storage_key: str, content_type: str, expires_in: int = 3600
    ) -> str:
        """Generate a presigned URL for direct client PUT upload.

        Args:
            storage_key: Destination object storage key.
            content_type: Expected MIME type of the uploaded binary.
            expires_in: Expiration lifetime in seconds.

        Returns:
            Presigned PUT upload URL string.
        """
        if self.provider == "local":
            return f"/api/assets/upload-local/{storage_key}"

        s3 = await self._ensure_s3_client()
        url: str = await s3.generate_presigned_url(
            "put_object",
            Params={
                "Bucket": self.bucket,
                "Key": storage_key,
                "ContentType": content_type,
            },
            ExpiresIn=expires_in,
        )
        return url

    async def generate_presigned_download_url(
        self, storage_key: str, expires_in: int = 3600
    ) -> str:
        """Generate a presigned URL for client GET download or viewing.

        Args:
            storage_key: Target object storage key.
            expires_in: Expiration lifetime in seconds.

        Returns:
            Presigned GET download URL string.
        """
        if self.provider == "local":
            return f"/api/assets/view-local/{storage_key}"

        s3 = await self._ensure_s3_client()
        url: str = await s3.generate_presigned_url(
            "get_object",
            Params={"Bucket": self.bucket, "Key": storage_key},
            ExpiresIn=expires_in,
        )
        return url

    async def head_object(self, storage_key: str) -> dict[str, Any] | None:
        """Inspect object metadata without downloading the binary payload.

        Args:
            storage_key: Target object storage key.

        Returns:
            Dictionary with `content_length` and `content_type` when present,
            or None if the object does not exist.

        Raises:
            ClientError: When S3 returns a non-404 error response.
        """
        if self.provider == "local":
            path = self._get_local_path(storage_key)
            try:
                stat_result = await aiofiles.os.stat(path)
            except FileNotFoundError:
                return None
            if not stat.S_ISREG(stat_result.st_mode):
                return None
            guessed_type = mimetypes.guess_type(storage_key)[0]
            return {
                "content_length": int(stat_result.st_size),
                "content_type": guessed_type or "application/octet-stream",
            }

        s3 = await self._ensure_s3_client()
        try:
            response: dict[str, Any] = await s3.head_object(
                Bucket=self.bucket,
                Key=storage_key,
            )
        except ClientError as exc:
            error_info = exc.response.get("Error", {})
            meta_info = exc.response.get("ResponseMetadata", {})
            code = str(error_info.get("Code", ""))
            status_code = meta_info.get("HTTPStatusCode")
            if code in _S3_NOT_FOUND_CODES or status_code == 404:
                return None
            raise

        return {
            "content_length": int(response.get("ContentLength", 0)),
            "content_type": str(
                response.get("ContentType") or "application/octet-stream"
            ),
        }

    async def save_file_bytes(
        self, storage_key: str, data: bytes, content_type: str
    ) -> None:
        """Save raw bytes directly to storage.

        Args:
            storage_key: Target object storage key.
            data: Raw binary byte stream.
            content_type: MIME media type.
        """
        if self.provider == "local":
            dest_path = self._get_local_path(storage_key)
            await aiofiles.os.makedirs(dest_path.parent, exist_ok=True)
            async with aiofiles.open(dest_path, "wb") as f:
                await f.write(data)
            return

        s3 = await self._ensure_s3_client()
        await s3.put_object(
            Bucket=self.bucket,
            Key=storage_key,
            Body=data,
            ContentType=content_type,
        )

    async def read_file_bytes(self, storage_key: str) -> bytes:
        """Read binary contents of a stored asset.

        Args:
            storage_key: Target object storage key.

        Returns:
            Binary payload bytes.

        Raises:
            FileNotFoundError: If the specified storage key does not exist.
        """
        if self.provider == "local":
            path = self._get_local_path(storage_key)
            if not await aiofiles.os.path.isfile(path):
                raise FileNotFoundError(f"Storage asset not found: {storage_key}")
            async with aiofiles.open(path, "rb") as f:
                return await f.read()

        s3 = await self._ensure_s3_client()
        response = await s3.get_object(Bucket=self.bucket, Key=storage_key)
        async with response["Body"] as stream:
            return await stream.read()

    async def delete_file(self, storage_key: str) -> None:
        """Delete an asset from storage if it exists.

        Args:
            storage_key: Target object storage key.
        """
        if self.provider == "local":
            path = self._get_local_path(storage_key)
            if await aiofiles.os.path.isfile(path):
                await aiofiles.os.remove(path)
            return

        s3 = await self._ensure_s3_client()
        await s3.delete_object(Bucket=self.bucket, Key=storage_key)


storage_service = StorageService()


def ensure_production_storage_configured(
    service: StorageService | None = None,
) -> None:
    """Validate that production deployments do not use local filesystem storage.

    Args:
        service: Optional StorageService instance (defaults to module singleton).
    """
    target = service or storage_service
    target.ensure_production_storage_configured()
