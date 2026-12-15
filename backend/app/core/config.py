"""Application configuration and environment settings."""

from __future__ import annotations

import json
from typing import Annotated, Literal, Self
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, field_validator, model_validator
from pydantic_settings import BaseSettings, NoDecode, SettingsConfigDict

from app.providers.tasks import VisionTask

_LOOPBACK_HOSTS = {"127.0.0.1", "localhost", "::1"}

# Shipped development default; production refuses to start with this value.
DEFAULT_SECRET_KEY = "change-me-in-production-ai-photo-studio-secret-key-32b"

# Worst-case deadlines for asynchronous tools, in seconds. Selection-editing
# tools must cover the slowest configured provider's retry budget:
# timeout x (max_retries + 1) + backoff + local processing headroom.
TOOL_DEADLINE_SECONDS: dict[str, int] = {
    "generate_image": 300,
    "remove_background": 300,
    "decompose_layers": 900,
    "select_region_by_prompt": 300,
    "extract_object_to_layer": 600,
    "erase_selection": 420,
    "replace_selection": 420,
    "inpaint": 420,
    "replace_background": 600,
    "relight": 300,
    "outpaint_and_upscale": 900,
    "upscale": 300,
    "replace_text_region": 420,
}
DEFAULT_TOOL_DEADLINE_SECONDS = 600


def tool_deadline_seconds(tool_name: str) -> int:
    """Return the worst-case execution deadline for one asynchronous tool.

    Args:
        tool_name: Registered asynchronous tool identifier.

    Returns:
        Deadline in seconds.
    """
    return TOOL_DEADLINE_SECONDS.get(tool_name, DEFAULT_TOOL_DEADLINE_SECONDS)


class ProviderConfig(BaseModel):
    """Configuration for one task-oriented vision provider."""

    name: str
    base_url: str
    model: str
    api_key: str | None = None
    protocol: Literal["openai", "nvidia-genai", "fal", "local-cv", "dashscope"] = (
        "openai"
    )
    priority: int = 100
    tasks: list[VisionTask] = Field(default_factory=lambda: [VisionTask.GENERATE])
    timeout_seconds: float = Field(default=60.0, gt=0.0)
    max_retries: int = Field(default=1, ge=0, le=5)
    cost_per_call: float = Field(default=0.0, ge=0.0)
    task_timeouts: dict[VisionTask, float] = Field(default_factory=dict)
    task_models: dict[VisionTask, str] = Field(default_factory=dict)
    task_endpoints: dict[VisionTask, str] = Field(default_factory=dict)


class Settings(BaseSettings):
    """Global application settings loaded from environment or .env file."""

    model_config = SettingsConfigDict(
        env_file=".env", env_file_encoding="utf-8", extra="ignore"
    )

    project_name: str = "AI Photo Studio"
    env: str = "development"
    debug: bool = True

    # Database & Cache
    database_url: str = (
        "postgresql+asyncpg://postgres:postgres@localhost:5432/ai_photo_studio"
    )
    db_pool_size: int = Field(default=10, ge=1)
    db_max_overflow: int = Field(default=20, ge=0)
    db_pool_timeout: float = Field(default=5.0, gt=0.0)
    db_pgbouncer_mode: bool | None = None
    redis_url: str = "redis://localhost:6379/0"
    cache_redis_url: str | None = None
    redis_max_connections: int = Field(default=200, ge=1)
    redis_socket_timeout: float = Field(default=5.0, gt=0.0)
    redis_socket_connect_timeout: float = Field(default=5.0, gt=0.0)
    redis_health_check_interval: int = Field(default=30, ge=0)
    sse_pubsub_shards: int = Field(default=2, ge=1, le=4)

    # Async job runtime
    worker_max_jobs: int = Field(default=10, ge=1)
    worker_job_timeout_seconds: int = Field(default=960, ge=60)
    user_max_queued_runs: int = Field(default=10, ge=1)
    provider_concurrency_limit: int = Field(default=4, ge=1)
    user_concurrency_limit: int = Field(default=2, ge=1)
    provider_retry_base_seconds: float = Field(default=0.5, gt=0.0)
    provider_retry_cap_seconds: float = Field(default=8.0, gt=0.0)
    sse_replay_window_seconds: int = Field(default=120, ge=0)

    # Export AI upscale guards
    export_ai_upscale_timeout_seconds: float = Field(default=30.0, gt=0.0)
    export_max_upscale_input_pixels: int = Field(default=16_777_216, ge=1)
    export_max_output_pixels: int = Field(default=67_108_864, ge=1)

    # Security
    secret_key: str = DEFAULT_SECRET_KEY
    jwt_algorithm: str = "HS256"
    jwt_expire_minutes: int = 60 * 24 * 7  # 7 days

    # AI Vision & LLM Providers (Codex Magpie / OpenAI)
    openai_api_key: str | None = None
    openai_base_url: str | None = "http://127.0.0.1:3425/v1"
    openai_image_model: str = "antigravity/gemini-3.1-flash-image"

    # Agent planner (OpenAI-compatible chat model bound to tool signatures)
    planner_enabled: bool = True
    planner_model: str = "codex/gpt-6.1-sol"
    planner_vision_enabled: bool = True
    vlm_model: str | None = None

    # Agent VLM QA self-check & bounded auto-retry
    agent_qa_enabled: bool = True
    agent_qa_max_retries: int = Field(default=1, ge=0, le=1)
    agent_qa_mock_trigger_keyword: str = "[qa-retry]"
    agent_qa_mock_fail_keyword: str = "[qa-fail]"

    # Ordered image providers; the legacy openai_* trio is appended as the last resort.
    cloud_providers: list[ProviderConfig] = []

    # Provider profile presets. `custom` keeps only CLOUD_PROVIDERS.
    provider_profile: Literal["budget", "performance", "custom"] = "custom"
    fal_api_key: str | None = None
    dashscope_api_key: str | None = None
    dashscope_base_url: str = "https://dashscope.aliyuncs.com"
    dashscope_generate_model: str = "qwen-image-2.0"
    dashscope_edit_model: str = "qwen-image-edit-max"

    # Vision provider routing: mock-only, real-only, or hybrid with mock fallback.
    vision_provider_mode: Literal["mock", "real", "hybrid"] = "hybrid"
    vision_provider_strict: bool = False

    # Object Storage (Local / RustFS / Cloudflare R2 / AWS S3)
    storage_provider: str = "local"
    storage_bucket: str = "ai-photo-studio"
    storage_endpoint_url: str | None = None
    storage_access_key: str = "minioadmin"
    storage_secret_key: str = "minioadmin"
    storage_region: str = "auto"
    local_accel_redirect_prefix: str | None = None
    sam_decoder_cdn_url: str | None = None
    sam_remote_url: str | None = None
    sam_remote_api_key: str | None = None
    sam_remote_timeout_seconds: float = Field(default=60.0, gt=0.0, le=300.0)

    # Email Provider Settings
    email_provider: str = "console"  # "console" | "smtp" | "resend"
    smtp_host: str | None = None
    smtp_port: int = 587
    smtp_user: str | None = None
    smtp_password: str | None = None
    email_from: str = "AI Photo Studio <noreply@studio.local>"
    resend_api_key: str | None = None

    # OAuth2 / SSO & CORS Settings
    frontend_base_url: str = "http://localhost:5173"
    cors_allow_origins: Annotated[list[str], NoDecode] = Field(
        default_factory=lambda: [
            "http://localhost:5173",
            "http://127.0.0.1:5173",
            "http://localhost:3000",
        ]
    )
    demo_login_enabled: bool = False
    demo_user_email: str = "demo@studio.local"
    demo_user_display_name: str = "Studio Demo"
    google_client_id: str | None = None
    google_client_secret: str | None = None
    github_client_id: str | None = None
    github_client_secret: str | None = None
    oidc_issuer_url: str | None = None
    oidc_client_id: str | None = None
    oidc_client_secret: str | None = None

    @field_validator("cors_allow_origins", mode="before")
    @classmethod
    def _parse_cors_allow_origins(cls, value: object) -> object:
        """Accept either a JSON array string or a comma-separated list of origins.

        Args:
            value: Raw environment or constructor value for `cors_allow_origins`.

        Returns:
            Normalized list of origin strings, or the original value for Pydantic.

        Raises:
            ValueError: When wildcard '*' or an invalid origin format is supplied.
        """
        raw_items: list[str]
        if isinstance(value, str):
            stripped = value.strip()
            if not stripped:
                return []
            if stripped.startswith("["):
                parsed = json.loads(stripped)
                if not isinstance(parsed, list):
                    raise ValueError(
                        "CORS_ALLOW_ORIGINS JSON value must be a list of origin strings"
                    )
                raw_items = [str(item) for item in parsed]
            else:
                raw_items = stripped.split(",")
        elif isinstance(value, list):
            raw_items = [str(item) for item in value]
        else:
            return value

        normalized: list[str] = []
        for item in raw_items:
            cleaned = item.strip().rstrip("/")
            if not cleaned:
                continue
            if cleaned == "*" or "*" in cleaned:
                raise ValueError(
                    "CORS_ALLOW_ORIGINS must not contain wildcard '*' when "
                    "credentials are enabled"
                )
            parts = urlsplit(cleaned)
            if (
                parts.scheme not in {"http", "https"}
                or not parts.netloc
                or parts.path
                or parts.query
                or parts.fragment
            ):
                raise ValueError(
                    f"Invalid CORS origin '{item.strip()}'; expected "
                    "'http(s)://host[:port]' without path or wildcard"
                )
            normalized.append(cleaned)
        return normalized

    @field_validator("frontend_base_url")
    @classmethod
    def _validate_frontend_base_url(cls, value: str) -> str:
        """Reject wildcard or non-HTTP(S) frontend_base_url values.

        Args:
            value: Raw FRONTEND_BASE_URL string.

        Returns:
            Stripped valid HTTP(S) URL string.

        Raises:
            ValueError: If value contains '*' or uses a non-HTTP(S) scheme/host.
        """
        cleaned = value.strip()
        if not cleaned or "*" in cleaned:
            raise ValueError(
                "FRONTEND_BASE_URL must be an explicit HTTP(S) URL without wildcard '*'"
            )
        parts = urlsplit(cleaned)
        if parts.scheme not in {"http", "https"} or not parts.netloc:
            raise ValueError(
                f"Invalid FRONTEND_BASE_URL '{cleaned}'; "
                "expected 'http(s)://host[:port]'"
            )
        return cleaned

    @field_validator("sam_remote_url")
    @classmethod
    def _validate_sam_remote_url(cls, value: str | None) -> str | None:
        """Normalize and validate optional remote SAM inference base URL.

        Args:
            value: Raw `SAM_REMOTE_URL` setting value.

        Returns:
            Normalized HTTP(S) base URL without trailing slash, or None.

        Raises:
            ValueError: If a non-empty URL lacks an HTTP(S) scheme or host.
        """
        if value is None:
            return None
        cleaned = value.strip().rstrip("/")
        if not cleaned:
            return None
        parts = urlsplit(cleaned)
        if (
            parts.scheme not in {"http", "https"}
            or not parts.netloc
            or parts.query
            or parts.fragment
            or parts.username is not None
            or parts.password is not None
        ):
            raise ValueError(
                f"Invalid SAM_REMOTE_URL '{cleaned}'; "
                "expected 'http(s)://host[:port]' without userinfo, query, or fragment"
            )
        return cleaned

    def resolved_cache_redis_url(self) -> str:
        """Return the Cache Redis URL, falling back to `redis_url` when unset.

        Returns:
            Redis DSN string for cache workloads.
        """
        cleaned = (self.cache_redis_url or "").strip()
        return cleaned or self.redis_url

    def resolved_cors_origins(self) -> list[str]:
        """Return deduplicated CORS origins including normalized frontend_base_url.

        Returns:
            Ordered list of allowed CORS origin strings.
        """
        origins: list[str] = []
        for raw in self.cors_allow_origins:
            cleaned = raw.strip().rstrip("/")
            if cleaned and cleaned not in origins:
                origins.append(cleaned)
        parsed = urlsplit(self.frontend_base_url.strip())
        if parsed.scheme and parsed.netloc:
            frontend_origin = f"{parsed.scheme}://{parsed.netloc}"
            if frontend_origin not in origins:
                origins.append(frontend_origin)
        return origins

    @model_validator(mode="after")
    def _enforce_production_guardrails(self) -> Self:
        """Enforce mandatory security and runtime guardrails when ENV=production.

        Returns:
            The validated settings instance.

        Raises:
            ValueError: When ENV is production and SECRET_KEY is default or
                STORAGE_PROVIDER is local.
        """
        if self.env == "production":
            if self.secret_key == DEFAULT_SECRET_KEY:
                raise ValueError(
                    "SECRET_KEY must be set to a non-default value when "
                    "ENV=production; generate one with `openssl rand -hex 32`."
                )
            if self.storage_provider.strip().lower() == "local":
                raise ValueError(
                    "STORAGE_PROVIDER cannot be 'local' when ENV=production; "
                    "configure an object storage provider (s3, r2, or rustfs)."
                )
            self.debug = False
        return self

    def _profile_providers(self) -> list[ProviderConfig]:
        """Return the preset providers for the active profile.

        Returns:
            Preset providers; empty for the `custom` profile.
        """
        if self.provider_profile == "budget":
            return [
                ProviderConfig(
                    name="local-cv",
                    base_url="http://127.0.0.1",
                    model="rembg",
                    priority=10,
                    protocol="local-cv",
                    tasks=[
                        VisionTask.REMOVE_BACKGROUND,
                        VisionTask.SEGMENT,
                        VisionTask.OCR,
                        VisionTask.DECOMPOSE_LAYERS,
                        VisionTask.RELIGHT,
                        VisionTask.UPSCALE,
                    ],
                    timeout_seconds=120,
                    task_timeouts={VisionTask.DECOMPOSE_LAYERS: 300},
                ),
                ProviderConfig(
                    name="dashscope",
                    base_url=self.dashscope_base_url,
                    model=self.dashscope_edit_model,
                    api_key=self.dashscope_api_key,
                    priority=5,
                    protocol="dashscope",
                    tasks=[
                        VisionTask.GENERATE,
                        VisionTask.INPAINT,
                        VisionTask.RELIGHT,
                    ],
                    task_models={VisionTask.GENERATE: self.dashscope_generate_model},
                    timeout_seconds=180,
                    cost_per_call=0.02,
                ),
            ]
        if self.provider_profile == "performance":
            return [
                ProviderConfig(
                    name="fal",
                    base_url="https://fal.run",
                    model="fal-ai/birefnet",
                    api_key=self.fal_api_key,
                    priority=10,
                    protocol="fal",
                    tasks=[
                        VisionTask.REMOVE_BACKGROUND,
                        VisionTask.SEGMENT,
                        VisionTask.DECOMPOSE_LAYERS,
                        VisionTask.OCR,
                        VisionTask.INPAINT,
                        VisionTask.RELIGHT,
                        VisionTask.UPSCALE,
                    ],
                    timeout_seconds=120,
                    cost_per_call=0.05,
                )
            ]
        return []

    def image_providers(self) -> list[ProviderConfig]:
        """Return configured image providers plus the legacy Magpie entry.

        Returns:
            Providers ordered by the caller; the legacy `openai_*` endpoint is
            appended last when it is usable (credential present or loopback).
        """
        providers = list(self.cloud_providers)
        explicit_names = {provider.name for provider in providers}
        providers.extend(
            provider
            for provider in self._profile_providers()
            if provider.name not in explicit_names
        )
        if self.sam_remote_url and "remote-sam" not in explicit_names:
            providers.append(
                ProviderConfig(
                    name="remote-sam",
                    base_url=self.sam_remote_url,
                    model="remote-sam",
                    api_key=self.sam_remote_api_key,
                    priority=15,
                    protocol="openai",
                    tasks=[
                        VisionTask.SEGMENT,
                        VisionTask.REMOVE_BACKGROUND,
                        VisionTask.UPSCALE,
                        VisionTask.INPAINT,
                        VisionTask.RELIGHT,
                    ],
                    timeout_seconds=120,
                )
            )
        base_url = self.openai_base_url or "https://api.openai.com/v1"
        if self.openai_api_key or urlsplit(base_url).hostname in _LOOPBACK_HOSTS:
            providers.append(
                ProviderConfig(
                    name="magpie",
                    base_url=base_url,
                    model=self.openai_image_model,
                    api_key=self.openai_api_key,
                    priority=1000,
                    tasks=[VisionTask.GENERATE],
                )
            )
        return providers


settings = Settings()
