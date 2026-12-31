"""LLM Provider adapters for Yūgen Mayoiga AI narrative generation.

Supports Google Gemini and OpenAI with environment-driven configuration,
secure credential management, bounded retries on transient errors, and strict
exception mapping.
"""

from __future__ import annotations

import inspect
import os
import queue
import random
import re
import threading
import time
from abc import ABC, abstractmethod
from typing import Any, Optional, Tuple

import httpx

from backend.app.core.timing import logger, pipeline_timer
from backend.app.ai.exceptions import (
    AIAuthenticationError,
    AIBillingError,
    AIConfigurationError,
    AIEmptyResponseError,
    AIProviderError,
    AIProviderUnavailableError,
    AIQuotaExhaustedError,
    AIRateLimitError,
    AITimeoutError,
)


def _sanitize_provider_error(text: Any) -> str:
    """Scrub API keys and bearer tokens from provider exception strings."""
    s = str(text)
    s = re.sub(r"([?&]key=)[^&\s'\"]+", r"\1[REDACTED_API_KEY]", s)
    s = re.sub(r"(Bearer\s+)[A-Za-z0-9_\-\.]+", r"\1[REDACTED_TOKEN]", s)
    s = re.sub(r"AIza[0-9A-Za-z-_]{20,}", "[REDACTED_GEMINI_KEY]", s)
    s = re.sub(r"sk-[A-Za-z0-9\-_]{16,}", "[REDACTED_OPENAI_KEY]", s)
    return s


def _parse_retry_after(response: Any) -> Optional[float]:
    """Parse numeric Retry-After header (bounded 1s..600s) when supplied by provider."""
    headers = getattr(response, "headers", None)
    if not headers:
        return None
    raw = headers.get("retry-after") or headers.get("Retry-After")
    if raw is None:
        return None
    try:
        val = float(str(raw).strip())
        return max(1.0, min(600.0, val))
    except (TypeError, ValueError):
        return None


_BILLING_KEYWORDS = (
    "billing",
    "payment",
    "insufficient_funds",
    "credit",
    "balance",
    "billing_hard_limit",
    "delinquent",
)
_QUOTA_KEYWORDS = (
    "insufficient_quota",
    "quota",
    "resource_exhausted",
    "usage limit",
    "exceeded your current quota",
    "daily limit",
    "spending limit",
)
_AUTH_KEYWORDS = (
    "invalid_api_key",
    "api key not valid",
    "api_key_invalid",
    "unauthorized",
    "authentication",
    "invalid x-api-key",
    "incorrect api key",
)


def _classify_http_error(
    provider_label: str,
    status: int,
    err_msg: str,
    response: Any = None,
    error_body: Optional[dict] = None,
) -> AIProviderError:
    """Classify an HTTP error response into a specific, retry-aware AIProviderError."""
    err_obj = (error_body or {}).get("error") or {}
    err_code = str(err_obj.get("code") or err_obj.get("status") or "").lower()
    err_type = str(err_obj.get("type") or "").lower()
    combined = f"{err_msg} {err_code} {err_type}".lower()
    retry_after = _parse_retry_after(response)

    if status == 402 or any(kw in combined for kw in _BILLING_KEYWORDS):
        return AIBillingError(
            f"{provider_label} billing/payment error (HTTP {status}): {err_msg}",
            status_code=status,
        )

    if status in (401, 403):
        if any(kw in combined for kw in _QUOTA_KEYWORDS):
            return AIQuotaExhaustedError(
                f"{provider_label} quota exhausted (HTTP {status}): {err_msg}",
                status_code=status,
                retry_after=retry_after,
            )
        if status == 401 or any(kw in combined for kw in _AUTH_KEYWORDS) or "permission" in combined:
            return AIAuthenticationError(
                f"{provider_label} authentication error (HTTP {status}): {err_msg}",
                status_code=status,
            )
        return AIAuthenticationError(
            f"{provider_label} authorization error (HTTP {status}): {err_msg}",
            status_code=status,
        )

    if status == 429:
        if any(kw in combined for kw in _QUOTA_KEYWORDS):
            return AIQuotaExhaustedError(
                f"{provider_label} usage quota exhausted (HTTP 429): {err_msg}",
                status_code=429,
                retry_after=retry_after,
            )
        return AIRateLimitError(
            f"{provider_label} rate limit exceeded (HTTP 429): {err_msg}",
            status_code=429,
            retry_after=retry_after,
            is_retryable=True,
        )

    if status in (502, 503, 504):
        return AIProviderUnavailableError(
            f"{provider_label} temporarily unavailable (HTTP {status}): {err_msg}",
            status_code=status,
            retry_after=retry_after,
        )

    if 500 <= status < 600:
        return AIProviderError(
            f"{provider_label} server error (HTTP {status}): {err_msg}",
            status_code=status,
            retry_after=retry_after,
            is_retryable=True,
        )

    return AIProviderError(
        f"{provider_label} client error (HTTP {status}): {err_msg}",
        status_code=status,
        is_retryable=False,
    )


def _compute_retry_delay(
    attempt: int,
    retry_after: Optional[float] = None,
    base: float = 0.5,
    max_delay: float = 8.0,
) -> float:
    """Compute bounded exponential backoff with jitter, respecting Retry-After."""
    if retry_after is not None:
        return min(max_delay, max(0.5, float(retry_after))) + random.uniform(0.0, 0.25)
    cap = min(max_delay, base * (2 ** attempt))
    return random.uniform(0.5 * cap, cap)


_TASK_BUDGETS: dict[str, dict[str, Any]] = {
    "choices": {"timeout": 4.0, "max_retries": 0, "total_deadline": 8.0, "fast": True},
    "action_interpret": {"timeout": 6.0, "max_retries": 0, "total_deadline": 12.0, "fast": True},
    "consistency": {"timeout": 6.0, "max_retries": 0, "total_deadline": 10.0, "fast": True},
    "narrative": {"timeout": 12.0, "max_retries": 1, "total_deadline": 35.0, "fast": False},
}

# ---------------------------------------------------------------------------
# Base Provider
# ---------------------------------------------------------------------------


class BaseLLMProvider(ABC):
    """Abstract interface for LLM text-generation providers."""

    def __init__(
        self,
        model_name: str,
        timeout: float = 30.0,
        max_retries: int = 2,
    ) -> None:
        self.model_name = model_name
        self.timeout = timeout
        self.max_retries = max_retries

    @abstractmethod
    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> Tuple[str, Optional[int]]:
        """Send prompt to the LLM and return (raw_text_response, tokens_used).

        Raises
        ------
        AIProviderError
        AIRateLimitError
        AITimeoutError
        AIEmptyResponseError
        """
        raise NotImplementedError


# ---------------------------------------------------------------------------
# Google Gemini Provider
# ---------------------------------------------------------------------------


class GeminiProvider(BaseLLMProvider):
    """Provider adapter communicating with Google Gemini REST API."""

    provider_name: str = "GeminiProvider"
    DEFAULT_MODEL = "gemini-3.8-flash"
    DEFAULT_BASE_URL = "https://generativelanguage.googleapis.com/v1beta"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> None:
        key = api_key or os.getenv("GEMINI_API_KEY")
        if not key:
            raise AIConfigurationError(
                "Gemini API key is not configured. Please set GEMINI_API_KEY in the environment."
            )
        self._api_key = key
        model = model_name or os.getenv("GEMINI_MODEL") or self.DEFAULT_MODEL
        env_timeout = float(os.getenv("GEMINI_TIMEOUT", "12.0"))
        effective_timeout = timeout if timeout is not None else env_timeout
        env_retries = int(os.getenv("GEMINI_MAX_RETRIES", "1"))
        effective_retries = max_retries if max_retries is not None else env_retries
        super().__init__(model_name=model, timeout=effective_timeout, max_retries=effective_retries)
        self.base_url = (base_url or os.getenv("GEMINI_API_BASE") or self.DEFAULT_BASE_URL).rstrip("/")

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> Tuple[str, Optional[int]]:
        """Call Gemini generateContent endpoint with bounded retry on transient errors."""
        endpoint = f"{self.base_url}/models/{self.model_name}:generateContent?key={self._api_key}"

        generation_config: dict = {
            "responseMimeType": "application/json",
            "temperature": 0.7,
        }
        if max_tokens is not None:
            generation_config["maxOutputTokens"] = max_tokens

        payload: dict = {
            "contents": [
                {
                    "role": "user",
                    "parts": [{"text": prompt}],
                }
            ],
            "generationConfig": generation_config,
        }
        if system_instruction:
            payload["systemInstruction"] = {
                "parts": [{"text": system_instruction}],
            }

        effective_timeout = (
            float(kwargs["timeout"])
            if isinstance(kwargs.get("timeout"), (int, float))
            else self.timeout
        )
        self.last_response_metadata = {}
        last_exception: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            self.last_response_metadata = {"request_attempted": True}
            try:
                with httpx.Client(timeout=effective_timeout) as client:
                    response = client.post(
                        endpoint,
                        json=payload,
                        headers={"Content-Type": "application/json"},
                    )

                status = response.status_code

                if status == 200:
                    data = response.json()
                    candidates = data.get("candidates", [])
                    if not candidates:
                        raise AIEmptyResponseError("Gemini returned no candidates in response.")

                    parts = candidates[0].get("content", {}).get("parts", [])
                    if not parts or not parts[0].get("text"):
                        raise AIEmptyResponseError("Gemini returned empty content in candidate.")

                    text = parts[0]["text"]
                    tokens = data.get("usageMetadata", {}).get("totalTokenCount")
                    finish_reason = candidates[0].get("finishReason")
                    done_reason = (
                        "length"
                        if finish_reason == "MAX_TOKENS"
                        else ("stop" if finish_reason == "STOP" else finish_reason)
                    )
                    self.last_response_metadata = {
                        "request_attempted": True,
                        "done_reason": done_reason,
                        "finish_reason": finish_reason,
                        "tokens_used": tokens,
                        "eval_count": tokens,
                    }
                    return text, tokens

                # Error responses
                error_body = {}
                try:
                    error_body = response.json()
                except Exception:
                    pass

                err_msg = (
                    error_body.get("error", {}).get("message")
                    or f"Gemini API returned HTTP {status}"
                )
                raise _classify_http_error(
                    "Gemini API",
                    status,
                    err_msg,
                    response=response,
                    error_body=error_body,
                )

            except (httpx.TimeoutException, AITimeoutError) as exc:
                last_exception = AITimeoutError(
                    f"Gemini API request timed out after {effective_timeout}s: {_sanitize_provider_error(exc)}"
                )
            except (AIAuthenticationError, AIBillingError, AIQuotaExhaustedError) as exc:
                raise
            except AIRateLimitError as exc:
                last_exception = exc
                if exc.retry_after is not None and exc.retry_after > 5.0:
                    raise
            except AIProviderError as exc:
                last_exception = exc
                if not getattr(exc, "is_retryable", False):
                    raise
            except httpx.RequestError as exc:
                last_exception = AIProviderError(
                    f"Network error connecting to Gemini API: {_sanitize_provider_error(exc)}",
                    is_retryable=True,
                )
            except Exception as exc:
                if isinstance(exc, (AIEmptyResponseError, AIConfigurationError)):
                    raise
                last_exception = AIProviderError(
                    f"Unexpected error calling Gemini API: {_sanitize_provider_error(exc)}",
                    is_retryable=True,
                )

            if attempt < self.max_retries:
                retry_after = getattr(last_exception, "retry_after", None)
                time.sleep(_compute_retry_delay(attempt, retry_after=retry_after))

        # Retries exhausted
        if last_exception:
            raise last_exception
        raise AIProviderError("Gemini API call failed after retries.")


# ---------------------------------------------------------------------------
# OpenAI Provider
# ---------------------------------------------------------------------------


class OpenAIProvider(BaseLLMProvider):
    """Provider adapter communicating with OpenAI Chat Completions API."""

    provider_name: str = "OpenAIProvider"
    DEFAULT_MODEL = "gpt-4o-mini"
    DEFAULT_BASE_URL = "https://api.openai.com/v1"

    def __init__(
        self,
        api_key: Optional[str] = None,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: Optional[int] = None,
    ) -> None:
        key = api_key or os.getenv("OPENAI_API_KEY")
        if not key:
            raise AIConfigurationError(
                "OpenAI API key is not configured. Please set OPENAI_API_KEY in the environment."
            )
        self._api_key = key
        model = model_name or os.getenv("OPENAI_MODEL") or self.DEFAULT_MODEL
        env_timeout = float(os.getenv("OPENAI_TIMEOUT", "12.0"))
        effective_timeout = timeout if timeout is not None else env_timeout
        env_retries = int(os.getenv("OPENAI_MAX_RETRIES", "1"))
        effective_retries = max_retries if max_retries is not None else env_retries
        super().__init__(model_name=model, timeout=effective_timeout, max_retries=effective_retries)
        self.base_url = (base_url or os.getenv("OPENAI_API_BASE") or self.DEFAULT_BASE_URL).rstrip("/")

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> Tuple[str, Optional[int]]:
        """Call OpenAI chat/completions endpoint with JSON mode and bounded retries."""
        endpoint = f"{self.base_url}/chat/completions"

        messages = []
        if system_instruction:
            messages.append({"role": "system", "content": system_instruction})
        messages.append({"role": "user", "content": prompt})

        payload: dict = {
            "model": self.model_name,
            "messages": messages,
            "response_format": {"type": "json_object"},
            "temperature": 0.7,
        }
        if max_tokens is not None:
            payload["max_tokens"] = max_tokens

        headers = {
            "Authorization": f"Bearer {self._api_key}",
            "Content-Type": "application/json",
        }

        effective_timeout = (
            float(kwargs["timeout"])
            if isinstance(kwargs.get("timeout"), (int, float))
            else self.timeout
        )
        self.last_response_metadata = {}
        last_exception: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            self.last_response_metadata = {"request_attempted": True}
            try:
                with httpx.Client(timeout=effective_timeout) as client:
                    response = client.post(endpoint, json=payload, headers=headers)

                status = response.status_code

                if status == 200:
                    data = response.json()
                    choices = data.get("choices", [])
                    if not choices:
                        raise AIEmptyResponseError("OpenAI returned no choices in response.")

                    msg = choices[0].get("message", {})
                    content = msg.get("content")
                    if not content or not content.strip():
                        raise AIEmptyResponseError("OpenAI returned empty content in message.")

                    tokens = data.get("usage", {}).get("total_tokens")
                    finish_reason = choices[0].get("finish_reason")
                    self.last_response_metadata = {
                        "request_attempted": True,
                        "done_reason": finish_reason,
                        "finish_reason": finish_reason,
                        "tokens_used": tokens,
                        "eval_count": tokens,
                    }
                    return content, tokens

                error_body = {}
                try:
                    error_body = response.json()
                except Exception:
                    pass

                err_msg = (
                    error_body.get("error", {}).get("message")
                    or f"OpenAI API returned HTTP {status}"
                )
                raise _classify_http_error(
                    "OpenAI API",
                    status,
                    err_msg,
                    response=response,
                    error_body=error_body,
                )

            except (httpx.TimeoutException, AITimeoutError) as exc:
                last_exception = AITimeoutError(
                    f"OpenAI API request timed out after {effective_timeout}s: {_sanitize_provider_error(exc)}"
                )
            except (AIAuthenticationError, AIBillingError, AIQuotaExhaustedError) as exc:
                raise
            except AIRateLimitError as exc:
                last_exception = exc
                if exc.retry_after is not None and exc.retry_after > 5.0:
                    raise
            except AIProviderError as exc:
                last_exception = exc
                if not getattr(exc, "is_retryable", False):
                    raise
            except httpx.RequestError as exc:
                last_exception = AIProviderError(
                    f"Network error connecting to OpenAI API: {_sanitize_provider_error(exc)}",
                    is_retryable=True,
                )
            except Exception as exc:
                if isinstance(exc, (AIEmptyResponseError, AIConfigurationError)):
                    raise
                last_exception = AIProviderError(
                    f"Unexpected error calling OpenAI API: {_sanitize_provider_error(exc)}",
                    is_retryable=True,
                )

            if attempt < self.max_retries:
                retry_after = getattr(last_exception, "retry_after", None)
                time.sleep(_compute_retry_delay(attempt, retry_after=retry_after))

        if last_exception:
            raise last_exception
        raise AIProviderError("OpenAI API call failed after retries.")


# ---------------------------------------------------------------------------
# Ollama Local Provider (Optional Tertiary Fallback)
# ---------------------------------------------------------------------------


_OLLAMA_CLIENT_LOCK = threading.Lock()
_OLLAMA_SHARED_CLIENT: Optional[httpx.Client] = None
_REAL_HTTPX_CLIENT = httpx.Client


def _get_shared_ollama_client() -> Optional[httpx.Client]:
    """Return a pooled httpx.Client for Ollama unless httpx.Client has been monkeypatched in tests."""
    if httpx.Client is not _REAL_HTTPX_CLIENT:
        return None
    global _OLLAMA_SHARED_CLIENT
    with _OLLAMA_CLIENT_LOCK:
        if _OLLAMA_SHARED_CLIENT is None or _OLLAMA_SHARED_CLIENT.is_closed:
            _OLLAMA_SHARED_CLIENT = _REAL_HTTPX_CLIENT(
                limits=httpx.Limits(max_keepalive_connections=4, max_connections=8),
            )
        return _OLLAMA_SHARED_CLIENT


class OllamaProvider(BaseLLMProvider):
    """Provider adapter communicating with a local Ollama server, optimized for Qwen3."""

    provider_name: str = "OllamaProvider"
    DEFAULT_MODEL = "qwen3:4b-q4_K_M"
    DEFAULT_BASE_URL = "http://127.0.0.1:11434"
    DEFAULT_TIMEOUT = 220.0
    DEFAULT_NUM_PREDICT = 384
    DEFAULT_NUM_CTX = 2048
    DEFAULT_KEEP_ALIVE = "30m"
    DEFAULT_NUM_THREAD = min(6, max(1, (os.cpu_count() or 4) // 2))

    def __init__(
        self,
        model_name: Optional[str] = None,
        base_url: Optional[str] = None,
        timeout: Optional[float] = None,
        max_retries: int = 1,
        num_predict: Optional[int] = None,
        num_ctx: Optional[int] = None,
        keep_alive: Optional[str] = None,
        num_thread: Optional[int] = None,
    ) -> None:
        model = model_name or os.getenv("OLLAMA_MODEL") or self.DEFAULT_MODEL
        env_timeout = float(os.getenv("OLLAMA_TIMEOUT", str(self.DEFAULT_TIMEOUT)))
        effective_timeout = timeout if timeout is not None else env_timeout
        super().__init__(model_name=model, timeout=effective_timeout, max_retries=max_retries)
        self.base_url = (base_url or os.getenv("OLLAMA_API_BASE") or self.DEFAULT_BASE_URL).rstrip("/")
        self.last_response_metadata: dict[str, Any] = {}

        env_predict = int(os.getenv("OLLAMA_NUM_PREDICT", str(self.DEFAULT_NUM_PREDICT)))
        self.num_predict = num_predict if num_predict is not None else env_predict

        env_ctx = int(os.getenv("OLLAMA_NUM_CTX", str(self.DEFAULT_NUM_CTX)))
        self.num_ctx = num_ctx if num_ctx is not None else env_ctx

        self.keep_alive = keep_alive or os.getenv("OLLAMA_KEEP_ALIVE", self.DEFAULT_KEEP_ALIVE)

        env_thread = int(os.getenv("OLLAMA_NUM_THREAD", str(self.DEFAULT_NUM_THREAD)))
        self.num_thread = num_thread if num_thread is not None else env_thread
        self.last_response_metadata: dict[str, Any] = {}

    def warmup(self) -> bool:
        """Preload the local model into memory with extended keep_alive to eliminate cold-start latency."""
        endpoint = f"{self.base_url}/api/generate"
        payload = {"model": self.model_name, "keep_alive": self.keep_alive}
        try:
            shared = _get_shared_ollama_client()
            if shared is not None:
                resp = shared.post(endpoint, json=payload, timeout=10.0)
                return resp.status_code == 200
            with httpx.Client(timeout=10.0) as client:
                resp = client.post(endpoint, json=payload)
                return resp.status_code == 200
        except Exception:
            return False

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> Tuple[str, Optional[int]]:
        """Call Ollama /api/generate with JSON format, bounded tokens, and retries."""
        endpoint = f"{self.base_url}/api/generate"

        predict_tokens = max_tokens if max_tokens is not None else self.num_predict

        payload = {
            "model": self.model_name,
            "prompt": prompt,
            "stream": False,
            "format": "json",
            "keep_alive": self.keep_alive,
            "options": {
                "num_predict": predict_tokens,
                "num_ctx": self.num_ctx,
                "num_thread": self.num_thread,
                "temperature": 0.55,
                "top_p": 0.9,
                "repeat_penalty": 1.12,
            },
        }
        if "qwen3" in self.model_name.lower():
            payload["think"] = False
        if system_instruction:
            payload["system"] = system_instruction

        effective_timeout = (
            float(kwargs["timeout"])
            if isinstance(kwargs.get("timeout"), (int, float))
            else self.timeout
        )
        self.last_response_metadata = {}
        last_exception: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            self.last_response_metadata = {"request_attempted": True}
            try:
                self.last_response_metadata = {"request_attempted": True}
                shared = _get_shared_ollama_client()
                if shared is not None:
                    response = shared.post(endpoint, json=payload, timeout=effective_timeout)
                else:
                    with httpx.Client(timeout=effective_timeout) as client:
                        response = client.post(endpoint, json=payload)

                status = response.status_code
                if status == 200:
                    data = response.json()
                    content = data.get("response", "")
                    self.last_response_metadata = {
                        "request_attempted": True,
                        "done": data.get("done"),
                        "done_reason": data.get("done_reason"),
                        "eval_count": data.get("eval_count"),
                        "prompt_eval_count": data.get("prompt_eval_count"),
                        "prompt_eval_duration": data.get("prompt_eval_duration"),
                        "eval_duration": data.get("eval_duration"),
                        "total_duration": data.get("total_duration"),
                    }
                    if not content or not content.strip():
                        raise AIEmptyResponseError("Ollama returned empty response.")
                    # Clean any trailing or leading markdown code block wrappers
                    clean_content = content.strip()
                    if clean_content.startswith("```"):
                        clean_content = re.sub(r"^```(?:json)?\s*", "", clean_content, flags=re.IGNORECASE)
                        clean_content = re.sub(r"\s*```$", "", clean_content)
                    tokens = data.get("eval_count")
                    self.last_response_metadata = {
                        "request_attempted": True,
                        "done_reason": data.get("done_reason"),
                        "eval_count": tokens,
                    }
                    return clean_content.strip(), tokens

                raise _classify_http_error(
                    "Ollama",
                    status,
                    response.text[:200],
                    response=response,
                )
            except (httpx.TimeoutException, AITimeoutError) as exc:
                last_exception = AITimeoutError(
                    f"Ollama request timed out after {effective_timeout}s: {exc}"
                )
                if effective_timeout >= 30.0:
                    raise last_exception from exc
            except (AIAuthenticationError, AIBillingError, AIQuotaExhaustedError):
                raise
            except AIProviderError as exc:
                last_exception = exc
                if not getattr(exc, "is_retryable", False):
                    raise
            except httpx.RequestError as exc:
                last_exception = AIProviderError(
                    f"Could not connect to Ollama at {self.base_url}: {exc}",
                    is_retryable=True,
                )
            except Exception as exc:
                if isinstance(exc, (AIEmptyResponseError, AIConfigurationError)):
                    raise
                last_exception = AIProviderError(
                    f"Unexpected error calling Ollama: {exc}",
                    is_retryable=True,
                )

            if attempt < self.max_retries:
                retry_after = getattr(last_exception, "retry_after", None)
                time.sleep(_compute_retry_delay(attempt, retry_after=retry_after))

        if last_exception:
            raise last_exception
        raise AIProviderError("Ollama call failed after retries.")


# ---------------------------------------------------------------------------
# Provider Health Tracking & Multi-Provider Fallback Router
# ---------------------------------------------------------------------------


class ProviderHealthTracker:
    """Thread-safe 3-state circuit breaker for provider outages (429, 503, timeouts, auth, billing)."""

    def __init__(
        self,
        cooldown_seconds: float = 300.0,
        failure_threshold: int = 1,
    ) -> None:
        self.cooldown_seconds = cooldown_seconds
        self.failure_threshold = max(1, failure_threshold)
        self._lock = threading.Lock()
        # provider_name -> timestamp of when cooldown expires (authoritative)
        self._cooldowns: dict[str, float] = {}
        # provider_name -> circuit state dict
        self._circuits: dict[str, dict[str, Any]] = {}

    def _get_circuit(self, provider_name: str) -> dict[str, Any]:
        circuit = self._circuits.get(provider_name)
        if circuit is None:
            circuit = {
                "state": "closed",
                "failures": 0,
                "consecutive_opens": 0,
                "probe_in_flight": False,
                "last_error": None,
            }
            self._circuits[provider_name] = circuit
        return circuit

    def is_healthy(self, provider_name: str) -> bool:
        """Check if provider circuit is closed or ready for half-open recovery."""
        now = time.time()
        with self._lock:
            expire_time = self._cooldowns.get(provider_name, 0.0)
        return now >= expire_time

    def allow_request(self, provider_name: str) -> bool:
        """Return True if a request is allowed (closed, or single probe in half-open)."""
        now = time.time()
        with self._lock:
            circuit = self._get_circuit(provider_name)
            expire_time = self._cooldowns.get(provider_name, 0.0)
            if circuit["state"] == "closed":
                return now >= expire_time
            if circuit["state"] == "open":
                if now < expire_time:
                    return False
                circuit["state"] = "half_open"
                circuit["probe_in_flight"] = True
                return True
            # half_open
            if circuit["probe_in_flight"]:
                return False
            circuit["probe_in_flight"] = True
            return True

    def mark_unhealthy(
        self,
        provider_name: str,
        duration: Optional[float] = None,
        *,
        error_summary: Optional[str] = None,
    ) -> None:
        """Open the circuit breaker for a duration (defaulting to cooldown_seconds)."""
        cooldown = duration if duration is not None else self.cooldown_seconds
        until = time.time() + max(0.0, float(cooldown))
        with self._lock:
            self._cooldowns[provider_name] = until
            circuit = self._get_circuit(provider_name)
            circuit["state"] = "open"
            circuit["probe_in_flight"] = False
            circuit["consecutive_opens"] += 1
            if error_summary:
                circuit["last_error"] = error_summary

    def record_failure(self, provider_name: str, exc: Exception) -> None:
        """Classify failure and update circuit state with category-appropriate cooldown."""
        clean_err = _sanitize_provider_error(exc)
        if self.cooldown_seconds <= 0:
            self.mark_unhealthy(provider_name, duration=0.0, error_summary=clean_err)
            return

        if isinstance(exc, (AIAuthenticationError, AIBillingError)):
            self.mark_unhealthy(provider_name, duration=600.0, error_summary=clean_err)
            return
        if isinstance(exc, AIQuotaExhaustedError):
            dur = getattr(exc, "retry_after", None) or 300.0
            self.mark_unhealthy(provider_name, duration=dur, error_summary=clean_err)
            return
        if isinstance(exc, AIRateLimitError):
            dur = getattr(exc, "retry_after", None) or min(self.cooldown_seconds, 60.0)
            self.mark_unhealthy(provider_name, duration=dur, error_summary=clean_err)
            return

        status = getattr(exc, "status_code", None)
        if status in (401, 402, 403):
            self.mark_unhealthy(provider_name, duration=600.0, error_summary=clean_err)
            return

        with self._lock:
            circuit = self._get_circuit(provider_name)
            circuit["failures"] += 1
            circuit["last_error"] = clean_err
            if circuit["state"] == "half_open" or circuit["failures"] >= self.failure_threshold:
                circuit["consecutive_opens"] += 1
                base_cd = 30.0 * (2 ** min(3, circuit["consecutive_opens"] - 1))
                dur = min(self.cooldown_seconds, base_cd)
                retry_after = getattr(exc, "retry_after", None)
                if retry_after is not None:
                    dur = max(dur, float(retry_after))
                until = time.time() + dur
                circuit["state"] = "open"
                circuit["probe_in_flight"] = False
                self._cooldowns[provider_name] = until
            else:
                circuit["probe_in_flight"] = False

    def mark_healthy(self, provider_name: str) -> None:
        """Close the circuit breaker and reset failure counters."""
        with self._lock:
            self._cooldowns.pop(provider_name, None)
            self._circuits.pop(provider_name, None)

    def get_open_circuits(self) -> dict[str, float]:
        """Return remaining cooldown seconds for all currently open circuits."""
        now = time.time()
        open_map: dict[str, float] = {}
        with self._lock:
            for name, circuit in self._circuits.items():
                if circuit["state"] == "open":
                    rem = max(0.0, self._cooldowns.get(name, 0.0) - now)
                    if rem > 0:
                        open_map[name] = round(rem, 1)
        return open_map

    def reset(self) -> None:
        """Reset all tracking."""
        with self._lock:
            self._cooldowns.clear()
            self._circuits.clear()


# Global tracker instance
HEALTH_TRACKER = ProviderHealthTracker(cooldown_seconds=300.0)


_DEADLINE_SEMAPHORE = threading.BoundedSemaphore(32)


def _filter_supported_generate_kwargs(
    generate_fn: Any,
    candidate_kwargs: dict[str, Any],
) -> dict[str, Any]:
    """Filter keyword arguments to those accepted by provider.generate()."""
    try:
        sig = inspect.signature(generate_fn)
    except (ValueError, TypeError):
        return dict(candidate_kwargs)

    params = sig.parameters.values()
    if any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params):
        return dict(candidate_kwargs)

    accepted = {
        p.name
        for p in params
        if p.kind in (inspect.Parameter.POSITIONAL_OR_KEYWORD, inspect.Parameter.KEYWORD_ONLY)
    }
    return {k: v for k, v in candidate_kwargs.items() if k in accepted}


class FallbackRouter(BaseLLMProvider):
    """Centralized multi-provider router that cascades through a priority fallback chain.

    If a provider encounters recoverable errors (HTTP 429, HTTP 503, timeouts, connection
    drops), the router automatically delegates to the next configured provider without
    crashing the narrative loop or exposing secret keys.
    """

    def __init__(
        self,
        providers: Optional[list[BaseLLMProvider]] = None,
        health_tracker: Optional[ProviderHealthTracker] = None,
        total_deadline_seconds: Optional[float] = None,
    ) -> None:
        self.providers = providers or []
        self.tracker = health_tracker or HEALTH_TRACKER
        self.total_deadline_seconds = total_deadline_seconds
        self.last_response_metadata: dict[str, Any] = {}
        model_name = self.providers[0].model_name if self.providers else "fallback-router"
        super().__init__(model_name=model_name)

    @property
    def active_model_name(self) -> str:
        """Return the current model name of the first available provider."""
        for p in self.providers:
            p_name = getattr(p, "provider_name", None) or type(p).__name__
            if self.tracker.is_healthy(p_name):
                return p.model_name
        return self.providers[0].model_name if self.providers else "none"

    def generate(
        self,
        prompt: str,
        system_instruction: Optional[str] = None,
        max_tokens: Optional[int] = None,
        **kwargs: Any,
    ) -> Tuple[str, Optional[int]]:
        """Attempt generation through the fallback chain with latency tracking and hard deadline.

        Note: On deadline expiry, the waiting caller unblocks immediately; an underlying
        synchronous HTTP socket completes asynchronously up to its per-call timeout.
        """
        if not self.providers:
            raise AIConfigurationError(
                "No AI providers configured in fallback chain. Set GEMINI_API_KEY, OPENAI_API_KEY, or OLLAMA_MODEL."
            )

        errors: list[str] = []
        deadline_start = time.perf_counter()
        self.last_response_metadata: dict[str, Any] = {}

        # Skip providers whose circuit breaker is currently open
        candidates = [
            p for p in self.providers
            if self.tracker.allow_request(getattr(p, "provider_name", None) or type(p).__name__)
        ]
        if not candidates:
            open_info = self.tracker.get_open_circuits()
            raise AIProviderError(
                "All configured AI providers are temporarily skipped (circuit breaker open).",
                status_code=503,
                details={"open_circuits": open_info},
            )

        for idx, provider in enumerate(candidates):
            remaining: Optional[float] = None
            if self.total_deadline_seconds is not None:
                elapsed = time.perf_counter() - deadline_start
                remaining = self.total_deadline_seconds - elapsed
                if remaining <= 0:
                    errors.append(
                        f"[FallbackRouter] Total deadline ({self.total_deadline_seconds:.1f}s) exceeded before trying {getattr(provider, 'provider_name', type(provider).__name__)}"
                    )
                    break

            provider_name = getattr(provider, "provider_name", None) or type(provider).__name__
            t_start = time.perf_counter()
            orig_timeout = getattr(provider, "timeout", None)
            call_kwargs = dict(kwargs)
            if remaining is not None:
                per_call_timeout = (
                    min(float(orig_timeout), max(0.05, remaining))
                    if isinstance(orig_timeout, (int, float))
                    else max(0.05, remaining)
                )
                call_kwargs["timeout"] = per_call_timeout

            candidate_kwargs = {
                "system_instruction": system_instruction,
                "max_tokens": max_tokens,
                **call_kwargs,
            }
            supported_kwargs = _filter_supported_generate_kwargs(
                provider.generate,
                candidate_kwargs,
            )

            def _invoke() -> Tuple[str, Optional[int]]:
                return provider.generate(prompt, **supported_kwargs)

            try:
                if remaining is not None:
                    if not _DEADLINE_SEMAPHORE.acquire(blocking=False):
                        raise AIProviderError(
                            "Too many timed-out AI provider requests currently in flight.",
                            status_code=503,
                        )
                    result_q: queue.Queue[tuple[str, Any]] = queue.Queue(maxsize=1)

                    def _worker() -> None:
                        try:
                            res = _invoke()
                            result_q.put(("ok", res))
                        except BaseException as exc:  # noqa: BLE001
                            result_q.put(("err", exc))
                        finally:
                            _DEADLINE_SEMAPHORE.release()

                    worker = threading.Thread(target=_worker, daemon=True)
                    worker.start()
                    try:
                        status_tag, payload = result_q.get(timeout=max(0.05, remaining))
                    except queue.Empty as exc:
                        raise AITimeoutError(
                            f"{provider_name} exceeded remaining task deadline ({remaining:.2f}s)"
                        ) from exc
                    if status_tag == "err":
                        raise payload
                    result, tokens = payload
                else:
                    result, tokens = _invoke()

                dur = time.perf_counter() - t_start
                logger.info(f"[TIMING] LLM Provider Success: {dur:.3f}s | provider={provider_name} | model={provider.model_name} | tokens={tokens}")
                # Success: mark healthy, forward response metadata, and update active model
                self.tracker.mark_healthy(provider_name)
                self.model_name = provider.model_name
                provider_meta = dict(getattr(provider, "last_response_metadata", {}) or {})
                provider_meta.setdefault("provider_name", provider_name)
                provider_meta.setdefault("model_name", provider.model_name)
                self.last_response_metadata = provider_meta
                return result, tokens
            except (AIRateLimitError, AITimeoutError) as exc:
                dur = time.perf_counter() - t_start
                clean_exc = _sanitize_provider_error(exc)
                logger.warning(f"[TIMING] LLM Provider Recoverable Failure: {dur:.3f}s | provider={provider_name} | error={clean_exc}")
                # Do not poison a fallback provider with a cooldown if earlier
                # providers consumed the shared deadline before its own timeout
                deadline_starved = (
                    idx > 0
                    and isinstance(exc, AITimeoutError)
                    and remaining is not None
                    and isinstance(orig_timeout, (int, float))
                    and remaining < float(orig_timeout)
                )
                if not deadline_starved:
                    self.tracker.record_failure(provider_name, exc)
                sanitized_err = f"[{provider_name}] {exc.__class__.__name__}: {clean_exc}"
                errors.append(sanitized_err)
                continue
            except AIProviderError as exc:
                dur = time.perf_counter() - t_start
                clean_exc = _sanitize_provider_error(exc)
                logger.warning(f"[TIMING] LLM Provider Error: {dur:.3f}s | provider={provider_name} | error={clean_exc}")
                status = getattr(exc, "status_code", None)
                if isinstance(exc, (AIAuthenticationError, AIBillingError)) or status in (401, 402, 403):
                    self.tracker.record_failure(provider_name, exc)
                    errors.append(f"[{provider_name}] Auth/Billing error ({status}): {clean_exc}")
                    continue
                if status == 429 or (status and 500 <= status < 600) or status is None or getattr(exc, "is_retryable", False):
                    self.tracker.record_failure(provider_name, exc)
                    sanitized_err = f"[{provider_name}] Server/Connection error ({status}): {clean_exc}"
                    errors.append(sanitized_err)
                    continue
                sanitized_err = f"[{provider_name}] Client error ({status}): {clean_exc}"
                errors.append(sanitized_err)
                continue
            except Exception as exc:
                dur = time.perf_counter() - t_start
                clean_exc = _sanitize_provider_error(exc)
                logger.warning(f"[TIMING] LLM Provider Unexpected Failure: {dur:.3f}s | provider={provider_name} | error={clean_exc}")
                sanitized_err = f"[{provider_name}] Unexpected failure: {clean_exc}"
                errors.append(sanitized_err)
                continue

        # All providers failed
        error_summary = " | ".join(errors)
        raise AIProviderError(
            f"All configured AI providers failed. Outages: {error_summary}",
            status_code=503,
        )


# ---------------------------------------------------------------------------
# Provider Factory
# ---------------------------------------------------------------------------

_OLLAMA_PROBE_LOCK = threading.Lock()
_OLLAMA_PROBE_CACHE: dict[str, tuple[float, bool]] = {}
_OLLAMA_PROBE_TTL_SECONDS = 20.0
_OLLAMA_PROBE_FAIL_TTL_SECONDS = 2.0


def _is_ollama_reachable(base_url: str) -> bool:
    """Check if local Ollama is reachable, caching the probe result briefly."""
    now = time.monotonic()
    with _OLLAMA_PROBE_LOCK:
        cached = _OLLAMA_PROBE_CACHE.get(base_url)
        if cached is not None:
            ttl = _OLLAMA_PROBE_TTL_SECONDS if cached[1] else _OLLAMA_PROBE_FAIL_TTL_SECONDS
            if (now - cached[0]) < ttl:
                return cached[1]

    reachable = False
    try:
        with httpx.Client(timeout=1.5) as client:
            resp = client.get(f"{base_url}/api/tags")
            reachable = resp.status_code == 200
    except Exception:
        reachable = False

    with _OLLAMA_PROBE_LOCK:
        _OLLAMA_PROBE_CACHE[base_url] = (now, reachable)
    return reachable


def _resolve_reachable_ollama_base(base_url: str) -> Optional[str]:
    """Return a reachable Ollama base URL, falling back from host.docker.internal to 127.0.0.1 on host."""
    cleaned = base_url.rstrip("/")
    if _is_ollama_reachable(cleaned):
        return cleaned
    if "host.docker.internal" in cleaned:
        local_fallback = cleaned.replace("host.docker.internal", "127.0.0.1")
        if _is_ollama_reachable(local_fallback):
            return local_fallback
    return None


def _resolve_task_models(task_type: Optional[str]) -> tuple[Optional[str], Optional[str], Optional[str], Optional[float], Optional[int]]:
    """Return (gemini_model, openai_model, ollama_model, timeout_override, retries_override)."""
    budget = _TASK_BUDGETS.get((task_type or "").strip().lower())
    if not budget:
        return None, None, None, None, None
    if budget.get("fast"):
        g_model = os.getenv("GEMINI_FAST_MODEL") or os.getenv("GEMINI_MODEL") or None
        o_model = os.getenv("OPENAI_FAST_MODEL") or os.getenv("OPENAI_MODEL") or None
        l_model = os.getenv("OLLAMA_FAST_MODEL") or os.getenv("OLLAMA_MODEL") or None
    else:
        g_model = os.getenv("GEMINI_MODEL") or None
        o_model = os.getenv("OPENAI_MODEL") or None
        l_model = os.getenv("OLLAMA_MODEL") or None
    return g_model, o_model, l_model, budget["timeout"], budget["max_retries"]


def build_fallback_chain(task_type: Optional[str] = None) -> list[BaseLLMProvider]:
    """Assemble configured providers in default priority order: Gemini -> OpenAI -> Ollama."""
    providers: list[BaseLLMProvider] = []
    g_model, o_model, l_model, timeout_ovr, retries_ovr = _resolve_task_models(task_type)
    fallback_cfg = [
        provider.strip().lower()
        for provider in os.getenv(
            "AI_FALLBACK_PROVIDERS", "gemini,openai,ollama"
        ).split(",")
        if provider.strip()
    ]

    seen_cfg: set[str] = set()
    for provider_key in fallback_cfg:
        if provider_key in seen_cfg:
            continue
        seen_cfg.add(provider_key)

        if provider_key == "gemini" and os.getenv("GEMINI_API_KEY"):
            try:
                providers.append(
                    GeminiProvider(
                        model_name=g_model,
                        timeout=timeout_ovr,
                        max_retries=retries_ovr,
                    )
                )
            except Exception:
                pass
        elif provider_key == "openai" and os.getenv("OPENAI_API_KEY"):
            try:
                providers.append(
                    OpenAIProvider(
                        model_name=o_model,
                        timeout=timeout_ovr,
                        max_retries=retries_ovr,
                    )
                )
            except Exception:
                pass
        elif provider_key == "ollama" and os.getenv("OLLAMA_MODEL"):
            ollama_base = os.getenv("OLLAMA_API_BASE", OllamaProvider.DEFAULT_BASE_URL).rstrip("/")
            resolved_base = _resolve_reachable_ollama_base(ollama_base)
            if resolved_base:
                try:
                    # Do not clamp local CPU/GPU narrative generation to the 12s cloud timeout
                    ollama_timeout = (
                        None
                        if (task_type or "").strip().lower() == "narrative"
                        else timeout_ovr
                    )
                    providers.append(
                        OllamaProvider(
                            model_name=l_model,
                            base_url=resolved_base,
                            timeout=ollama_timeout,
                            max_retries=retries_ovr if retries_ovr is not None else 1,
                        )
                    )
                except Exception:
                    pass

    return providers


def get_default_provider(
    provider_type: Optional[str] = None,
    task_type: Optional[str] = None,
) -> BaseLLMProvider:
    """Resolve and instantiate the configured LLM provider or FallbackRouter.

    Resolution:
    1. Explicit ``provider_type`` ("gemini", "openai", "ollama") -> Single dedicated provider
    2. Explicit ``AI_PROVIDER`` set to "gemini" / "openai" / "ollama" (single mode)
    3. Multi-provider fallback router (default behavior)
    """
    selected = (provider_type or os.getenv("AI_PROVIDER") or "").strip().lower()
    g_model, o_model, l_model, timeout_ovr, retries_ovr = _resolve_task_models(task_type)
    budget = _TASK_BUDGETS.get((task_type or "").strip().lower())
    total_deadline = budget["total_deadline"] if budget else None

    if selected == "gemini" and not os.getenv("AI_FALLBACK_PROVIDERS"):
        return GeminiProvider(model_name=g_model, timeout=timeout_ovr, max_retries=retries_ovr)
    if selected == "openai" and not os.getenv("AI_FALLBACK_PROVIDERS"):
        return OpenAIProvider(model_name=o_model, timeout=timeout_ovr, max_retries=retries_ovr)
    if selected == "ollama" and not os.getenv("AI_FALLBACK_PROVIDERS"):
        ollama_timeout = None if (task_type or "").strip().lower() == "narrative" else timeout_ovr
        ollama_base = os.getenv("OLLAMA_API_BASE", OllamaProvider.DEFAULT_BASE_URL).rstrip("/")
        resolved_base = _resolve_reachable_ollama_base(ollama_base) or ollama_base
        return OllamaProvider(
            model_name=l_model,
            base_url=resolved_base,
            timeout=ollama_timeout,
            max_retries=retries_ovr if retries_ovr is not None else 1,
        )

    chain = build_fallback_chain(task_type=task_type)
    if chain:
        # If user explicitly pinned single AI_PROVIDER, sort that to the front
        if selected in ("gemini", "openai", "ollama"):
            chain.sort(key=lambda p: 0 if selected in type(p).__name__.lower() else 1)
        if (
            (task_type or "").strip().lower() == "narrative"
            and total_deadline is not None
            and any(isinstance(p, OllamaProvider) for p in chain)
        ):
            total_deadline = max(total_deadline, 230.0)
        return FallbackRouter(providers=chain, total_deadline_seconds=total_deadline)

    raise AIConfigurationError(
        "No AI provider configured. Please set GEMINI_API_KEY or OPENAI_API_KEY in the environment."
    )

