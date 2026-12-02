"""LLM transport: HTTP client, rate limiting, retry classification and backoff."""

import asyncio
import logging
from collections.abc import Callable
from typing import Any

from openai import (
    APIConnectionError,
    APIStatusError,
    APITimeoutError,
    AsyncOpenAI,
    RateLimitError,
)
from openai.types.chat import ChatCompletionMessageParam

from ..exceptions import LLMError

# HTTP status threshold separating retryable server errors (>= threshold, i.e.
# 5xx) from fail-fast client errors (< threshold, i.e. 4xx other than 429).
_RETRYABLE_STATUS_THRESHOLD = 500

# Standard exponential-backoff growth factor; fixed by convention, not a knob.
_BACKOFF_MULTIPLIER = 2.0

Sleep = Callable[[float], Any]


def classify_llm_error(
    err: Exception,
    rate_limit_error: type[Exception] = RateLimitError,
) -> tuple[bool, str]:
    """Classify an LLM API error as ``(retryable, label)``."""
    if isinstance(err, rate_limit_error):
        return True, "Rate limit"
    if isinstance(err, (APITimeoutError, APIConnectionError)):
        return True, "Connection/timeout"
    if isinstance(err, APIStatusError):
        if err.status_code >= _RETRYABLE_STATUS_THRESHOLD:
            return True, "Server error"
        return False, f"Non-retryable API error (HTTP {err.status_code})"
    return False, "LLM call failure"


def extract_retry_after_seconds(err: Exception) -> float | None:
    """Read the ``Retry-After`` header off a 429 response, in seconds."""
    headers = getattr(getattr(err, "response", None), "headers", None)
    if headers is None:
        return None
    try:
        value = headers.get("retry-after")
    except Exception:  # pragma: no cover - defensive: unusual header mapping
        return None
    if not value:
        return None
    try:
        return max(float(value), 0.0)
    except (TypeError, ValueError):
        return None


class LLMTransport:
    """Owns the SDK client and the single retry ladder for every LLM request.

    All knobs arrive through ``call_policy`` at construction; the engine never
    reads the settings singleton at call time. ``log`` is injected so retry
    warnings stay attributable to the engine module that callers observe.
    """

    def __init__(
        self,
        *,
        provider: str,
        api_key: str,
        base_url: str,
        model_name: str,
        call_policy: Any,
        rate_limiter: Any | None,
        log: logging.Logger,
        client_factory: Any = AsyncOpenAI,
        rate_limit_error_getter: Callable[[], type[Exception]] | None = None,
    ) -> None:
        self.provider = provider
        self.model_name = model_name
        self.call_policy = call_policy
        self.rate_limiter = rate_limiter
        self._rate_limit_error_getter = rate_limit_error_getter or (lambda: RateLimitError)
        self._log = log
        self.client = client_factory(
            api_key=api_key,
            base_url=base_url,
            timeout=call_policy.timeout,
            # SDK-level retries are disabled: engine-level retries are the only
            # retries, so each HTTP attempt consumes exactly one rate-limiter
            # token and the attempt count is accurate.
            max_retries=0,
        )

    def prepare_headers(self) -> dict[str, str] | None:
        """Prepare extra headers for the API request if necessary."""
        if self.provider == "openrouter":
            return {"HTTP-Referer": "https://github.com/renAI", "X-Title": "renAI"}
        return None

    async def aclose(self) -> None:
        """Release the underlying HTTP client (sockets, connection pool)."""
        await self.client.close()

    async def complete_with_backoff(
        self,
        messages: list[ChatCompletionMessageParam],
        temperature: float,
        headers: dict[str, str] | None,
        context_name: str,
        *,
        sleep: Sleep | None = None,
    ) -> str | None:
        """Call the LLM API with progressive exponential backoff.

        ``sleep`` is injected so tests can assert retry behavior without
        actually waiting; the facade passes the ``asyncio.sleep`` it observes.
        """
        if sleep is None:
            # Resolve at call time so patching ``asyncio.sleep`` still works for
            # direct transport users.
            sleep = asyncio.sleep
        backoff_sec = self.call_policy.backoff_initial
        max_backoff_sec = self.call_policy.backoff_max
        max_attempts = self.call_policy.transport_max_attempts

        for attempt in range(max_attempts):
            if self.rate_limiter:
                await self.rate_limiter.acquire()
            try:
                completion = await self.client.chat.completions.create(
                    model=self.model_name,
                    messages=messages,
                    max_tokens=self.call_policy.max_tokens,
                    temperature=temperature,
                    extra_headers=headers,
                )
                return completion.choices[0].message.content
            except Exception as err:
                rate_error_cls = self._rate_limit_error_getter()
                retryable, label = classify_llm_error(err, rate_error_cls)
                target = f"{context_name} [{self.provider}/{self.model_name}]"
                if not retryable:
                    self._log.error("%s for %s: %s", label, target, err)
                    raise LLMError(f"{label} for {target}: {err}") from err
                if attempt == max_attempts - 1:
                    self._log.error(
                        "%s retries exhausted (%d attempts) for %s.",
                        label,
                        max_attempts,
                        target,
                    )
                    raise LLMError(
                        f"{label} retries exhausted ({max_attempts} attempts) for {target}: {err}"
                    ) from err
                sleep_for = backoff_sec
                if isinstance(err, rate_error_cls):
                    retry_after = extract_retry_after_seconds(err)
                    if retry_after is not None:
                        sleep_for = min(max(sleep_for, retry_after), max_backoff_sec)
                self._log.warning(
                    "%s for %s. Retrying in %.1fs... Error: %s",
                    label,
                    target,
                    sleep_for,
                    err,
                )
                await sleep(sleep_for)
                backoff_sec = min(backoff_sec * _BACKOFF_MULTIPLIER, max_backoff_sec)
        raise LLMError(f"LLM call returned no completion for {context_name}")
