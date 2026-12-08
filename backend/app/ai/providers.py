"""LLM Provider adapters for Yūgen Mayoiga AI narrative generation.

Supports Google Gemini and OpenAI with environment-driven configuration,
secure credential management, bounded retries on transient errors, and strict
exception mapping.
"""

from __future__ import annotations

import inspect
import os
import queue
import re
import threading
import time
from abc import ABC, abstractmethod
from typing import Any, Optional, Tuple

import httpx

from backend.app.core.timing import logger, pipeline_timer
from backend.app.ai.exceptions import (
    AIConfigurationError,
    AIEmptyResponseError,
    AIProviderError,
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
                    self.last_response_metadata = {
                        "request_attempted": True,
                        "finish_reason": finish_reason,
                        "done_reason": "length" if finish_reason == "MAX_TOKENS" else finish_reason,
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

                if status == 429:
                    raise AIRateLimitError(
                        f"Gemini API rate limit exceeded (HTTP 429): {err_msg}",
                        status_code=429,
                        retry_after=_parse_retry_after(response),
                    )

                # Retry on 5xx server errors
                if 500 <= status < 600:
                    raise AIProviderError(
                        f"Gemini API server error (HTTP {status}): {err_msg}",
                        status_code=status,
                    )

                # Client errors (400, 401, 403, 404) should not be retried
                raise AIProviderError(
                    f"Gemini API error (HTTP {status}): {err_msg}",
                    status_code=status,
                )

            except (httpx.TimeoutException, AITimeoutError) as exc:
                last_exception = AITimeoutError(
                    f"Gemini API request timed out after {effective_timeout}s: {_sanitize_provider_error(exc)}"
                )
            except (AIRateLimitError, AIProviderError) as exc:
                last_exception = exc
                if isinstance(exc, AIRateLimitError):
                    raise
                if isinstance(exc, AIProviderError) and exc.status_code and exc.status_code < 500 and exc.status_code != 429:
                    raise
            except httpx.RequestError as exc:
                last_exception = AIProviderError(
                    f"Network error connecting to Gemini API: {_sanitize_provider_error(exc)}"
                )
            except Exception as exc:
                if isinstance(exc, (AIEmptyResponseError, AIConfigurationError)):
                    raise
                last_exception = AIProviderError(
                    f"Unexpected error calling Gemini API: {_sanitize_provider_error(exc)}"
                )

            # If retries remaining and error is retryable (timeout, 429, 5xx, or network)
            if attempt < self.max_retries:
                backoff = 0.5 * (2**attempt)
                time.sleep(backoff)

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
                        "finish_reason": finish_reason,
                        "done_reason": finish_reason,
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

                if status == 429:
                    raise AIRateLimitError(
                        f"OpenAI API rate limit exceeded (HTTP 429): {err_msg}",
                        status_code=429,
                        retry_after=_parse_retry_after(response),
                    )

                if 500 <= status < 600:
                    raise AIProviderError(
                        f"OpenAI API server error (HTTP {status}): {err_msg}",
                        status_code=status,
                    )

                raise AIProviderError(
                    f"OpenAI API error (HTTP {status}): {err_msg}",
                    status_code=status,
                )

            except (httpx.TimeoutException, AITimeoutError) as exc:
                last_exception = AITimeoutError(
                    f"OpenAI API request timed out after {effective_timeout}s: {_sanitize_provider_error(exc)}"
                )
            except (AIRateLimitError, AIProviderError) as exc:
                last_exception = exc
                if isinstance(exc, AIRateLimitError):
                    raise
                if isinstance(exc, AIProviderError) and exc.status_code and exc.status_code < 500 and exc.status_code != 429:
                    raise
            except httpx.RequestError as exc:
                last_exception = AIProviderError(
                    f"Network error connecting to OpenAI API: {_sanitize_provider_error(exc)}"
                )
            except Exception as exc:
                if isinstance(exc, (AIEmptyResponseError, AIConfigurationError)):
                    raise
                last_exception = AIProviderError(
                    f"Unexpected error calling OpenAI API: {_sanitize_provider_error(exc)}"
                )

            if attempt < self.max_retries:
                backoff = 0.5 * (2**attempt)
                time.sleep(backoff)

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
    DEFAULT_TIMEOUT = 60.0
    DEFAULT_NUM_PREDICT = 256
    DEFAULT_NUM_CTX = 1536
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
                "temperature": 0.2,
                "top_p": 0.9,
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
        last_exception: Optional[Exception] = None

        for attempt in range(self.max_retries + 1):
            self.last_response_metadata = {"request_attempted": True}
            try:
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
                    return clean_content.strip(), tokens

                raise AIProviderError(
                    f"Ollama server returned HTTP {status}: {response.text[:200]}",
                    status_code=status,
                )
            except (httpx.TimeoutException, AITimeoutError) as exc:
                last_exception = AITimeoutError(f"Ollama request timed out after {self.timeout}s: {exc}")
            except (AIRateLimitError, AIProviderError) as exc:
                last_exception = exc
            except httpx.RequestError as exc:
                last_exception = AIProviderError(f"Could not connect to Ollama at {self.base_url}: {exc}")
            except Exception as exc:
                if isinstance(exc, (AIEmptyResponseError, AIConfigurationError)):
                    raise
                last_exception = AIProviderError(f"Unexpected error calling Ollama: {exc}")

            if attempt < self.max_retries:
                time.sleep(0.5 * (2**attempt))

        if last_exception:
            raise last_exception
        raise AIProviderError("Ollama call failed after retries.")


# ---------------------------------------------------------------------------
# Provider Health Tracking & Multi-Provider Fallback Router
# ---------------------------------------------------------------------------


class ProviderHealthTracker:
    """Thread-safe tracker for temporary provider outages (429, 503, timeouts, auth)."""

    def __init__(self, cooldown_seconds: float = 300.0) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._lock = threading.Lock()
        # provider_name -> timestamp of when cooldown expires
        self._cooldowns: dict[str, float] = {}

    def is_healthy(self, provider_name: str) -> bool:
        """Check if provider is currently in cooldown."""
        with self._lock:
            expire_time = self._cooldowns.get(provider_name, 0.0)
        return time.time() >= expire_time

    def mark_unhealthy(self, provider_name: str, duration: Optional[float] = None) -> None:
        """Mark provider unhealthy for a duration (defaulting to cooldown_seconds)."""
        cooldown = duration if duration is not None else self.cooldown_seconds
        with self._lock:
            self._cooldowns[provider_name] = time.time() + cooldown

    def mark_healthy(self, provider_name: str) -> None:
        """Clear unhealthy cooldown status."""
        with self._lock:
            self._cooldowns.pop(provider_name, None)

    def reset(self) -> None:
        """Reset all tracking."""
        with self._lock:
            self._cooldowns.clear()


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
        self.last_response_metadata = {}
        deadline_start = time.perf_counter()

        # Try healthy providers first; if all healthy providers fail, try remaining providers in cooldown
        healthy_providers = [
            p for p in self.providers
            if self.tracker.is_healthy(getattr(p, "provider_name", None) or type(p).__name__)
        ]
        cooldown_providers = [p for p in self.providers if p not in healthy_providers]
        candidates = [*healthy_providers, *cooldown_providers] if healthy_providers else list(self.providers)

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
                # Success: mark healthy and update active model + metadata
                self.tracker.mark_healthy(provider_name)
                self.model_name = provider.model_name
                self.last_response_metadata = dict(
                    getattr(provider, "last_response_metadata", {}) or {}
                )
                return result, tokens
            except (AIRateLimitError, AITimeoutError) as exc:
                dur = time.perf_counter() - t_start
                clean_exc = _sanitize_provider_error(exc)
                logger.warning(f"[TIMING] LLM Provider Recoverable Failure: {dur:.3f}s | provider={provider_name} | error={clean_exc}")
                retry_after = getattr(exc, "retry_after", None)
                # Do not poison a fallback provider with a long cooldown if earlier
                # providers consumed the shared deadline before its own timeout
                deadline_starved = (
                    idx > 0
                    and isinstance(exc, AITimeoutError)
                    and remaining is not None
                    and isinstance(orig_timeout, (int, float))
                    and remaining < float(orig_timeout)
                )
                if not deadline_starved:
                    self.tracker.mark_unhealthy(provider_name, duration=retry_after)
                sanitized_err = f"[{provider_name}] {exc.__class__.__name__}: {clean_exc}"
                errors.append(sanitized_err)
                continue
            except AIProviderError as exc:
                dur = time.perf_counter() - t_start
                clean_exc = _sanitize_provider_error(exc)
                logger.warning(f"[TIMING] LLM Provider Error: {dur:.3f}s | provider={provider_name} | error={clean_exc}")
                status = getattr(exc, "status_code", None)
                if status in (401, 402, 403):
                    self.tracker.mark_unhealthy(provider_name, duration=600.0)
                    errors.append(f"[{provider_name}] Auth/Billing error ({status}): {clean_exc}")
                    continue
                if status == 429 or (status and 500 <= status < 600) or status is None:
                    self.tracker.mark_unhealthy(provider_name)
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


def _is_ollama_reachable(base_url: str) -> bool:
    """Check if local Ollama is reachable, caching the probe result briefly."""
    now = time.monotonic()
    with _OLLAMA_PROBE_LOCK:
        cached = _OLLAMA_PROBE_CACHE.get(base_url)
        if cached is not None and (now - cached[0]) < _OLLAMA_PROBE_TTL_SECONDS:
            return cached[1]

    reachable = False
    try:
        with httpx.Client(timeout=0.5) as client:
            resp = client.get(f"{base_url}/api/tags")
            reachable = resp.status_code == 200
    except Exception:
        reachable = False

    with _OLLAMA_PROBE_LOCK:
        _OLLAMA_PROBE_CACHE[base_url] = (now, reachable)
    return reachable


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
            if _is_ollama_reachable(ollama_base):
                try:
                    providers.append(
                        OllamaProvider(
                            model_name=l_model,
                            timeout=timeout_ovr,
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
        return OllamaProvider(
            model_name=l_model,
            timeout=timeout_ovr,
            max_retries=retries_ovr if retries_ovr is not None else 1,
        )

    chain = build_fallback_chain(task_type=task_type)
    if chain:
        # If user explicitly pinned single AI_PROVIDER, sort that to the front
        if selected in ("gemini", "openai", "ollama"):
            chain.sort(key=lambda p: 0 if selected in type(p).__name__.lower() else 1)
        return FallbackRouter(providers=chain, total_deadline_seconds=total_deadline)

    raise AIConfigurationError(
        "No AI provider configured. Please set GEMINI_API_KEY or OPENAI_API_KEY in the environment."
    )

