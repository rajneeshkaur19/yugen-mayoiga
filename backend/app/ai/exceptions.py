"""Custom exceptions for the Yūgen Mayoiga AI subsystem.

These exceptions provide a structured taxonomy for errors encountered during
prompt assembly, LLM provider invocation, response validation, and parsing.
"""

from __future__ import annotations

from typing import Optional


class AINarrativeError(Exception):
    """Base exception for all AI narrative subsystem errors."""

    def __init__(self, message: str, details: Optional[dict] = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class AIConfigurationError(AINarrativeError):
    """Raised when an AI provider or required configuration/key is missing or invalid."""


class AIProviderError(AINarrativeError):
    """Raised when an external LLM provider encounters a communication or HTTP failure."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        details: Optional[dict] = None,
        retry_after: Optional[float] = None,
        is_retryable: bool = False,
    ) -> None:
        super().__init__(message, details)
        self.status_code = status_code
        self.retry_after = retry_after
        self.is_retryable = is_retryable


class AIAuthenticationError(AIProviderError):
    """Raised when provider authentication fails (HTTP 401/403 invalid API key)."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = 401,
        details: Optional[dict] = None,
    ) -> None:
        super().__init__(message, status_code=status_code, details=details, is_retryable=False)


class AIBillingError(AIProviderError):
    """Raised when provider rejects request due to billing or payment failure (HTTP 402/403)."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = 402,
        details: Optional[dict] = None,
    ) -> None:
        super().__init__(message, status_code=status_code, details=details, is_retryable=False)


class AIRateLimitError(AIProviderError):
    """Raised when an AI provider rate limit (HTTP 429) is exceeded."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = 429,
        details: Optional[dict] = None,
        retry_after: Optional[float] = None,
        is_retryable: bool = True,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            details=details,
            retry_after=retry_after,
            is_retryable=is_retryable,
        )


class AIQuotaExhaustedError(AIRateLimitError):
    """Raised when an AI provider usage quota is exhausted (non-retryable until reset)."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = 429,
        details: Optional[dict] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            details=details,
            retry_after=retry_after,
            is_retryable=False,
        )


class AIProviderUnavailableError(AIProviderError):
    """Raised when an AI provider is temporarily unavailable (HTTP 502/503/504)."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = 503,
        details: Optional[dict] = None,
        retry_after: Optional[float] = None,
    ) -> None:
        super().__init__(
            message,
            status_code=status_code,
            details=details,
            retry_after=retry_after,
            is_retryable=True,
        )


class AITimeoutError(AIProviderError):
    """Raised when a request to an AI provider times out."""

    def __init__(
        self,
        message: str,
        status_code: Optional[int] = None,
        details: Optional[dict] = None,
    ) -> None:
        super().__init__(message, status_code=status_code, details=details, is_retryable=True)


class AIResponseValidationError(AINarrativeError):
    """Raised when LLM output is malformed, cannot be parsed, or fails schema validation."""


class AIEmptyResponseError(AIResponseValidationError):
    """Raised when an LLM provider returns an empty, blank, or null narrative output."""


class AITranslationError(AINarrativeError):
    """Raised when translation via the translation service fails or produces invalid language output."""

