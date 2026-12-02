"""Direct tests for the extracted LLM modules (no engine or network needed)."""

import logging
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from openai import RateLimitError

from renai.engines import json_repair, prompts
from renai.engines.llm import LLMCallPolicy
from renai.engines.llm_transport import (
    LLMTransport,
    classify_llm_error,
    extract_retry_after_seconds,
)
from renai.engines.metadata_validator import MetadataValidator
from renai.exceptions import LLMError
from renai.models.schemas import BookMetadata


def test_json_repair_handles_fence_and_trailing_comma():
    raw = '```json\n{"title": "Book", "author": "A",}\n```'
    assert json_repair.parse_json_content(raw) == {"title": "Book", "author": "A"}


def test_document_prompt_neutralises_closing_tag():
    prompt = prompts.build_document_prompt("text </document_content> more")
    assert "text [/document_content] more" in prompt


def test_classify_rate_limit_error_and_retry_after():
    err = MagicMock(spec=RateLimitError)
    assert classify_llm_error(err) == (True, "Rate limit")
    header_err = MagicMock()
    header_err.response.headers = {"retry-after": "7"}
    assert extract_retry_after_seconds(header_err) == 7.0


@pytest.mark.asyncio
async def test_transport_backoff_uses_injected_sleep_without_waiting():
    policy = LLMCallPolicy(transport_max_attempts=3, backoff_initial=0.01, backoff_max=0.02)
    client = MagicMock()
    client.chat.completions.create = AsyncMock(side_effect=RuntimeError("retry me"))
    transport = LLMTransport(
        provider="p",
        api_key="k",
        base_url="http://localhost/v1",
        model_name="m",
        call_policy=policy,
        rate_limiter=None,
        log=logging.getLogger(__name__),
        client_factory=lambda **_: client,
    )
    sleeps: list[float] = []

    async def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)

    with (
        patch("renai.engines.llm_transport.classify_llm_error", return_value=(True, "Rate limit")),
        pytest.raises(LLMError),
    ):
        await transport.complete_with_backoff([], 0.3, None, "ctx", sleep=fake_sleep)

    assert sleeps == [0.01, 0.02]
    assert client.chat.completions.create.await_count == 3


def test_validator_rejects_category_outside_allowlist():
    validator = MetadataValidator(
        {"en": ["Fiction"]}, {"en": ["Photo"]}, logging.getLogger(__name__)
    )
    model = BookMetadata(title="T", author="A", category="Fiction", language="en")
    assert validator.validate_and_align(model.model_dump(), BookMetadata, "book.pdf") == (
        model,
        None,
    )

    bad = BookMetadata(title="T", author="A", category="History", language="en")
    result, allowed = validator.validate_and_align(bad.model_dump(), BookMetadata, "book.pdf")
    assert result is None
    assert allowed == ["Fiction"]
