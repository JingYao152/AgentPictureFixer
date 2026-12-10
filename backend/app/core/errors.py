"""Stable API error codes and the exception type that carries them."""

from __future__ import annotations

from enum import StrEnum
from typing import Any

from fastapi import HTTPException


class ErrorCode(StrEnum):
    """Catalogue of every failure the API can report.

    Codes are a public contract: each identifies exactly one failure condition,
    is never reused for another condition, and never changes meaning once
    released.
    """

    REQUEST_VALIDATION_FAILED = "request.validation_failed"

    AUTH_REQUIRED = "auth.required"
    AUTH_INVALID_TOKEN = "auth.invalid_token"
    AUTH_MALFORMED_TOKEN = "auth.malformed_token"
    AUTH_USER_MISSING = "auth.user_missing"
    AUTH_EMAIL_TAKEN = "auth.email_taken"
    AUTH_INVALID_CREDENTIALS = "auth.invalid_credentials"
    AUTH_USER_NOT_FOUND = "auth.user_not_found"
    AUTH_TOKEN_NOT_FOUND = "auth.token_not_found"
    AUTH_DEMO_DISABLED = "auth.demo_disabled"

    OTP_RATE_LIMITED = "otp.rate_limited"
    OTP_IP_RATE_LIMITED = "otp.ip_rate_limited"
    OTP_ATTEMPTS_EXHAUSTED = "otp.attempts_exhausted"
    OTP_EXPIRED = "otp.expired"
    OTP_INVALID = "otp.invalid"

    EMAIL_SMTP_NOT_CONFIGURED = "email.smtp_not_configured"
    EMAIL_RESEND_NOT_CONFIGURED = "email.resend_not_configured"
    EMAIL_DISPATCH_FAILED = "email.dispatch_failed"

    SSO_NOT_CONFIGURED = "sso.not_configured"
    SSO_UNSUPPORTED_PROVIDER = "sso.unsupported_provider"
    SSO_TOKEN_EXCHANGE_FAILED = "sso.token_exchange_failed"
    SSO_EMAIL_MISSING = "sso.email_missing"
    SSO_STATE_INVALID = "sso.state_invalid"
    SSO_PROVIDER_MISMATCH = "sso.provider_mismatch"

    SESSION_NOT_FOUND = "session.not_found"
    SESSION_SOURCE_ASSET_NOT_FOUND = "session.source_asset_not_found"
    SESSION_NO_ACTIVE_REVISION = "session.no_active_revision"
    SESSION_REVISION_MISSING = "session.revision_missing"
    SESSION_CANDIDATE_NOT_FOUND = "session.candidate_not_found"
    SESSION_REVISION_CONFLICT = "session.revision_conflict"
    SESSION_EXECUTION_IN_PROGRESS = "session.execution_in_progress"
    REVISION_BRANCH_INVALID = "revision.branch_invalid"

    ASSET_NOT_FOUND = "asset.not_found"
    ASSET_FILE_MISSING = "asset.file_missing"

    UPLOAD_UNSUPPORTED_TYPE = "upload.unsupported_type"
    UPLOAD_TOO_LARGE = "upload.too_large"
    UPLOAD_INVALID_IMAGE = "upload.invalid_image"
    UPLOAD_INVALID_PSD = "upload.invalid_psd"
    UPLOAD_PSD_LAYER_LIMIT = "upload.psd_layer_limit"

    EXPORT_BATCH_TOO_LARGE = "export.batch_too_large"
    EXPORT_BATCH_EMPTY = "export.batch_empty"
    EXPORT_RENDER_FAILED = "export.render_failed"
    EXPORT_PRESET_NOT_FOUND = "export.preset_not_found"
    EXPORT_PIXEL_LIMIT_EXCEEDED = "export.pixel_limit_exceeded"
    EXPORT_UPSCALE_TIMEOUT = "export.upscale_timeout"

    PLAN_NOT_FOUND = "plan.not_found"
    PLAN_INVALID_STATUS = "plan.invalid_status"
    PLAN_INSTRUCTION_UNRECOGNIZED = "plan.instruction_unrecognized"

    LAYER_LOCKED = "layer.locked"

    SELECTION_REQUIRED = "selection.required"
    SELECTION_EMPTY = "selection.empty"
    SELECTION_GROUNDING_FAILED = "selection.grounding_failed"

    SEGMENT_LAYER_NOT_FOUND = "segment.layer_not_found"
    SEGMENT_ASSET_NOT_FOUND = "segment.asset_not_found"
    SEGMENT_POINT_OUT_OF_BOUNDS = "segment.point_out_of_bounds"
    SEGMENT_FAILED = "segment.failed"
    SEGMENT_PROVIDER_UNAVAILABLE = "segment.provider_unavailable"
    OCR_PROVIDER_UNAVAILABLE = "ocr.provider_unavailable"

    TASK_EXECUTION_FAILED = "task.execution_failed"
    TASK_TIMEOUT = "task.timeout"
    TASK_MOCK_SOURCE_REJECTED = "task.mock_source_rejected"
    JOB_REVISION_CONFLICT = "job.revision_conflict"

    JOB_TIMEOUT = "job.timeout"
    JOB_CANCELLED = "job.cancelled"
    JOB_NOT_FOUND = "job.not_found"
    JOB_QUEUE_FULL = "job.queue_full"

    PROVIDER_RATE_LIMITED = "provider.rate_limited"
    PROVIDER_MULTI_REFERENCE_UNSUPPORTED = "provider.multi_reference_unsupported"
    RATE_LIMIT_EXCEEDED = "rate_limit.exceeded"
    SERVICE_UNAVAILABLE = "service.unavailable"

    TEMPLATE_NOT_FOUND = "template.not_found"
    TEMPLATE_IMMUTABLE = "template.immutable"

    BATCH_NOT_FOUND = "batch.not_found"
    BATCH_EMPTY = "batch.empty"
    BATCH_TOO_LARGE = "batch.too_large"
    BATCH_NO_OUTPUTS = "batch.no_outputs"

    BRAND_KIT_NOT_FOUND = "brand_kit.not_found"
    TEXT_REGION_NOT_FOUND = "text.region_not_found"


class SelectionEmptyError(ValueError):
    """A resolved selection mask contains no selected pixel."""

    def __init__(self, prompt: str | None = None) -> None:
        """Initialize the error with the original user prompt, when known.

        Args:
            prompt: Selection or removal prompt that produced no selection.
        """
        super().__init__("Selection mask contains no selected pixel")
        self.prompt = prompt


class SelectionGroundingFailedError(ValueError):
    """The vision-language model could not localize the described target."""

    def __init__(self, prompt: str) -> None:
        """Initialize the error with the prompt that could not be grounded.

        Args:
            prompt: Text description the model failed to localize.
        """
        super().__init__(f"Could not localize target: {prompt}")
        self.prompt = prompt


class AppError(HTTPException):
    """HTTP error carrying a stable code and structured parameters."""

    def __init__(
        self,
        status_code: int,
        error_code: ErrorCode,
        detail: str,
        params: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        """Initialize the error.

        Args:
            status_code: HTTP status code to return.
            error_code: Catalogue entry identifying this failure condition.
            detail: Human-readable English fallback message.
            params: Named values the client needs to render a localized message.
            headers: Optional HTTP response headers.
        """
        super().__init__(status_code=status_code, detail=detail, headers=headers)
        self.error_code = error_code
        self.params: dict[str, Any] = params or {}
