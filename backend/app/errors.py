"""Language-neutral error codes shared by the ingestion layer and the API.

The frontend translates `code` into Turkish/English; `message` is an English
developer-facing detail. Providers must map their own exceptions to these codes so
nothing above the provider layer depends on library internals.
"""

from __future__ import annotations

from enum import StrEnum


class ErrorCode(StrEnum):
    # URL / input
    INVALID_URL = "INVALID_URL"
    UNSUPPORTED_URL = "UNSUPPORTED_URL"
    INVALID_SUBTITLE_FILE = "INVALID_SUBTITLE_FILE"
    FILE_TOO_LARGE = "FILE_TOO_LARGE"
    NOT_FOUND = "NOT_FOUND"
    CONFLICT = "CONFLICT"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    FORBIDDEN = "FORBIDDEN"
    # transcript providers
    NO_TRANSCRIPT = "NO_TRANSCRIPT"
    VIDEO_UNAVAILABLE = "VIDEO_UNAVAILABLE"
    AGE_RESTRICTED = "AGE_RESTRICTED"
    BLOCKED = "BLOCKED"
    NETWORK = "NETWORK"
    PARSE_ERROR = "PARSE_ERROR"
    # YouTube Data API
    API_KEY_MISSING = "API_KEY_MISSING"
    API_KEY_INVALID = "API_KEY_INVALID"
    QUOTA_EXCEEDED = "QUOTA_EXCEEDED"
    CHANNEL_NOT_FOUND = "CHANNEL_NOT_FOUND"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    # RAG / LLM
    NOT_INDEXED = "NOT_INDEXED"
    EMBEDDING_ERROR = "EMBEDDING_ERROR"
    LLM_NOT_CONFIGURED = "LLM_NOT_CONFIGURED"
    LLM_AUTH = "LLM_AUTH"
    LLM_RATE_LIMITED = "LLM_RATE_LIMITED"
    LLM_UNAVAILABLE = "LLM_UNAVAILABLE"
    LLM_REFUSED = "LLM_REFUSED"
    LLM_TRUNCATED = "LLM_TRUNCATED"
    LLM_BAD_OUTPUT = "LLM_BAD_OUTPUT"
    LLM_ERROR = "LLM_ERROR"
    # catch-all
    INTERNAL = "INTERNAL"


# Codes worth retrying automatically (with backoff).
RETRYABLE = {ErrorCode.NETWORK}
# Codes that mean "stop hammering YouTube for this whole batch".
BATCH_STOPPING = {ErrorCode.BLOCKED}


class AppError(Exception):
    """Domain error carrying a stable code. Mapped to HTTP by the API layer."""

    http_status = 400

    def __init__(self, code: ErrorCode, message: str = "", *, http_status: int | None = None,
                 details: dict | None = None):
        self.code = ErrorCode(code)
        self.message = message or self.code.value
        self.details = details or {}
        if http_status is not None:
            self.http_status = http_status
        super().__init__(f"{self.code}: {self.message}")

    @property
    def retryable(self) -> bool:
        return self.code in RETRYABLE


class NotFoundError(AppError):
    http_status = 404

    def __init__(self, what: str, ident: str):
        super().__init__(ErrorCode.NOT_FOUND, f"{what} '{ident}' not found")
