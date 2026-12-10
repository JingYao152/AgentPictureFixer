## MODIFIED Requirements

### Requirement: Pluggable Object Storage Service (StorageService)
The system SHALL provide an asynchronous `StorageService` supporting local filesystem storage, local S3-compatible instances (MinIO/RustFS), and Cloudflare R2 / AWS S3. It SHALL generate presigned PUT URLs for direct client uploads and presigned GET URLs for asset viewing. For S3-compatible backends, `StorageService` SHALL manage a process-level long-lived `aioboto3` S3 client singleton via `AsyncExitStack`, exposing idempotent `startup()` and `shutdown()` lifecycle hooks (with lazy initialization fallback when `startup()` has not been called) and configuring `botocore.config.Config(max_pool_connections=100, retries={"max_attempts": 3, "mode": "adaptive"}, connect_timeout=5, read_timeout=30)`. `StorageService` SHALL expose `async def head_object(self, storage_key: str) -> dict[str, Any] | None` returning `{"content_length": int, "content_type": str}` when the object exists (via S3 `head_object` or local `aiofiles.os.stat`) and `None` when absent. In `local` storage mode, directory creation and file existence checks MUST use asynchronous `aiofiles.os.makedirs` and `aiofiles.os.path.isfile` rather than blocking `Path.mkdir` / `Path.is_file`. `StorageService` SHALL expose `ensure_production_storage_configured()` which MUST raise a `RuntimeError` if `env == "production"` and `storage_provider == "local"`.

#### Scenario: Presigned upload URL generation
- **WHEN** a client requests a presigned upload URL with asset metadata (content type, file size)
- **THEN** the system MUST return a time-limited presigned PUT URL and the assigned S3 storage key.

#### Scenario: Presigned download URL generation
- **WHEN** a client requests a download link for an asset
- **THEN** the system MUST generate a valid presigned GET URL or a locally routed URL that allows read access to the image binary.

#### Scenario: S3 client singleton is reused across concurrent storage operations
- **WHEN** `StorageService.startup()` is called in S3 mode and multiple presign, upload, download, and delete operations execute concurrently
- **THEN** all operations MUST reuse the same long-lived `aioboto3` S3 client instance configured with `max_pool_connections=100`, adaptive retries (`max_attempts=3`), `connect_timeout=5`, and `read_timeout=30`, and `shutdown()` MUST close the `AsyncExitStack` cleanly.

#### Scenario: Head object metadata inspection across S3 and local backends
- **WHEN** `head_object(storage_key)` is called for an existing or missing object in S3 or local mode
- **THEN** it MUST return `{"content_length": int, "content_type": str}` via S3 `head_object` or `aiofiles.os.stat` when present without downloading the object payload, and MUST return `None` when the key does not exist.

#### Scenario: Local storage avoids synchronous filesystem blocking
- **WHEN** `save_file_bytes`, `read_file_bytes`, or `delete_file` runs in `local` provider mode
- **THEN** directory creation and file existence checks MUST execute asynchronously via `aiofiles.os.makedirs` and `aiofiles.os.path.isfile` without blocking the asyncio event loop.

#### Scenario: Production guard rejects local filesystem storage
- **WHEN** `ensure_production_storage_configured()` is called with `env="production"` and `storage_provider="local"`
- **THEN** the system MUST raise a `RuntimeError` preventing single-node local storage from running in production.

### Requirement: Asset Image Processing and BlurHash Extraction
The storage and media pipeline SHALL provide image metadata extraction and BlurHash generation using `pyvips` and vectorized NumPy computation, calculating image width, height, alpha channel status, and a compact BlurHash string representation for progressive rendering. `compute_blurhash` SHALL use a precomputed 256-entry sRGB-to-linear lookup table and cached cosine basis matrices via NumPy tensor contraction so 32x32 thumbnail hashing completes in `< 1ms` and releases the Python GIL.

#### Scenario: Ingest image and compute BlurHash
- **WHEN** an image file (PNG/JPEG/WebP) is processed by `compute_blurhash`
- **THEN** the system MUST extract resolution metadata and compute a standard BlurHash string using the 256-entry sRGB LUT and cached NumPy cosine basis matrices without per-pixel Python loops, completing 32x32 thumbnail hashing in `< 1ms`.

### Requirement: Session asset access follows document references and ownership
The session asset endpoint SHALL serve the session's source asset, candidate assets, and any asset referenced by the session's current document. `collect_document_asset_ids` SHALL traverse `document.get("layers", [])` directly to extract `asset_id` and `mask_asset_id` UUIDs without invoking full `LayerDocument.model_validate` on raw JSONB dictionaries. Every asset read used by session access, single export, batch export, and worker input SHALL verify that the asset belongs to the session owner. An asset outside that set or owned by another user MUST be reported as not found.

#### Scenario: Worker-created layer asset is readable
- **WHEN** the current document references an asset created by a worker or plan step
- **THEN** the session asset endpoint MUST serve that asset to the session owner.

#### Scenario: Unreferenced asset is rejected
- **WHEN** a client requests a session asset that is neither the source, a candidate, nor referenced by the current document
- **THEN** the endpoint MUST return not found.

#### Scenario: Raw JSONB document extracts asset UUIDs without full Pydantic validation
- **WHEN** `collect_document_asset_ids` receives a raw `dict` representing a `LayerDocument` snapshot
- **THEN** it MUST extract all valid `asset_id` and `mask_asset_id` UUIDs by iterating `document.get("layers", [])` directly without calling `LayerDocument.model_validate`, safely ignoring missing or malformed entries.

#### Scenario: Cross-user asset is rejected
- **WHEN** a client requests or exports an asset owned by another user
- **THEN** the system MUST deny access and MUST NOT include the asset bytes.

## ADDED Requirements

### Requirement: Bounded pyvips Runtime and Media Thread Pool
The media processing subsystem SHALL expose an idempotent `configure_pyvips_runtime()` function that bounds libvips resource usage to `cache_set_max(50)`, `cache_set_max_mem(128 * 1024 * 1024)`, `cache_set_max_files(20)`, and `concurrency_set(2)`, and SHALL provide a dedicated bounded `ThreadPoolExecutor` for offloading CPU-bound `pyvips` and PSD work from the asyncio event loop.

#### Scenario: pyvips runtime limits are applied idempotently
- **WHEN** `configure_pyvips_runtime()` is called during process startup or first media operation
- **THEN** libvips MUST be configured with max cache operations `50`, max cache memory `128 MiB`, max open files `20`, and concurrency `2`.

### Requirement: Zero-PNG PackBits RLE PSD Export
`export_psd` SHALL render each layer directly to an in-memory `pyvips` RGBA image (`render_layer_rgba_image`), compute non-transparent layer bounds via `pyvips` `find_trim()`, extract R/G/B/A NumPy planes directly from `write_to_memory()` without intermediate PNG encoding/decoding or Pillow full-frame copies, and encode PSD channel data using Photoshop-standard PackBits RLE compression (`Compression.rle`).

#### Scenario: Exported PackBits RLE PSD round-trips cleanly with >= 50% size reduction
- **WHEN** a multi-layer `LayerDocument` containing raster and text layers with transparent margins is exported via `export_psd`
- **THEN** no intermediate PNG encode/decode MUST occur per layer, the resulting PSD MUST use PackBits RLE channel compression reducing file size by `>= 50%` compared to raw uncompressed PSD output on transparent-margin layers, and parsing the exported bytes back via `parse_psd` / `psd-tools` MUST preserve layer names, visibility, text metadata, and pixel fidelity.
