"""LLM engine facade: two-pass extraction and Senior Editor refinement.

Transport (client, rate limiting, retries), prompt composition, JSON repair and
metadata validation live in dedicated modules. The facade keeps the historical
method surface so callers and tests can patch individual seams, but each method
here is a thin delegation — behavior has a single home in the extracted module.
"""

import asyncio
import base64
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any, TypeVar, cast

from openai import AsyncOpenAI, RateLimitError
from openai.types.chat import ChatCompletionMessageParam

from ..config import get_allowed_categories, get_image_categories
from ..exceptions import LLMError
from ..models.schemas import BaseMetadata, BookMetadata, ImageMetadata
from ..utils.rate_limiter import AsyncRateLimiter
from . import json_repair, prompts
from .llm_transport import (
    LLMTransport,
    classify_llm_error,
    extract_retry_after_seconds,
)
from .metadata_validator import (
    MetadataValidator,
    filter_model_fields,
    merge_refined_metadata,
)

logger = logging.getLogger(__name__)

T = TypeVar("T", bound=BaseMetadata)


def _current_rate_limit_error() -> type[Exception]:
    """Resolve the rate-limit error class at call time (patchable seam)."""
    return RateLimitError


# Backward-compatible module-level names. These preserve imports for library
# callers; they are not patch seams, because the extracted modules call their
# own implementations.
_extract_retry_after_seconds = extract_retry_after_seconds
_filter_model_fields = filter_model_fields
_neutralise_closing_tags = prompts.neutralise_closing_tags
_classify_llm_error = classify_llm_error
_merge_refined_metadata = merge_refined_metadata
_is_placeholder_value = prompts.is_placeholder_value


@dataclass(frozen=True)
class LLMCallPolicy:
    """Behavioral knobs for LLM calls, injected at construction time.

    Translated from the global settings singleton by ``orchestrator.setup_engines`` so the
    engine never reads the global settings singleton at call time. Frozen:
    configuration is fixed per engine; two engines may safely differ.

    Field defaults mirror the settings defaults, so constructing
    ``LLMEngine`` without an explicit policy (tests, scripts) preserves the
    documented default behavior. Production always passes a policy built by
    ``setup_engines``.
    """

    max_tokens: int = 1024
    temperature: float = 0.3
    temperature_retry: float = 0.5
    max_retries: int = 2
    refine_mode: str = "auto"
    # Transport-level knobs (HTTP timeout + retryable-error backoff). Defaults
    # mirror AppSettings; see settings.py for the domain rationale.
    timeout: float = 120.0
    transport_max_attempts: int = 5
    backoff_initial: float = 2.0
    backoff_max: float = 60.0


class LLMEngine:
    def __init__(
        self,
        provider: str,
        api_key: str,
        base_url: str,
        model_name: str,
        rate_limiter: AsyncRateLimiter | None = None,
        call_policy: LLMCallPolicy | None = None,
    ) -> None:
        self.provider = provider
        self.model_name = model_name
        policy = call_policy or LLMCallPolicy()
        self._transport = LLMTransport(
            provider=provider,
            api_key=api_key,
            base_url=base_url,
            model_name=model_name,
            call_policy=policy,
            rate_limiter=rate_limiter,
            log=logger,
            client_factory=AsyncOpenAI,
            rate_limit_error_getter=_current_rate_limit_error,
        )
        self._validator = MetadataValidator({}, {}, logger)
        self.allowed_categories = get_allowed_categories()
        self.image_categories = get_image_categories()
        # Path to the prompts directory within the package
        self.prompts_dir = Path(__file__).parent.parent / "prompts"
        self._templates = self._load_all_templates()

    @property
    def allowed_categories(self) -> dict[str, list]:
        """Effective document category allowlist (live for prompts and validation)."""
        return self._validator.allowed_categories

    @allowed_categories.setter
    def allowed_categories(self, value: dict[str, list]) -> None:
        self._validator.allowed_categories = value

    @property
    def image_categories(self) -> dict[str, list]:
        """Effective image category allowlist (live for prompts and validation)."""
        return self._validator.image_categories

    @image_categories.setter
    def image_categories(self, value: dict[str, list]) -> None:
        self._validator.image_categories = value

    @property
    def client(self) -> AsyncOpenAI:
        """The injected transport's SDK client (kept patchable by callers/tests)."""
        return self._transport.client

    @client.setter
    def client(self, value: AsyncOpenAI) -> None:
        self._transport.client = value

    @property
    def rate_limiter(self) -> AsyncRateLimiter | None:
        return self._transport.rate_limiter

    @rate_limiter.setter
    def rate_limiter(self, value: AsyncRateLimiter | None) -> None:
        self._transport.rate_limiter = value

    @rate_limiter.deleter
    def rate_limiter(self) -> None:
        self._transport.rate_limiter = None

    @property
    def call_policy(self) -> LLMCallPolicy:
        return self._transport.call_policy

    @call_policy.setter
    def call_policy(self, value: LLMCallPolicy) -> None:
        self._transport.call_policy = value

    def _ensure_api_key(self) -> bool:
        """Single guard for the three extraction entry points."""
        if not self.client.api_key:
            logger.error(f"API Key for {self.provider} not found.")
            return False
        return True

    async def aclose(self) -> None:
        """Release the underlying HTTP client (sockets, connection pool)."""
        await self._transport.aclose()

    def _load_all_templates(self) -> dict[str, str]:
        """Load all prompt templates from the prompts directory."""
        self._templates = prompts.load_all_templates(self.prompts_dir)
        return self._templates

    def _format_category_table(self, categories: dict[str, list]) -> str:
        return prompts.format_category_table(categories)

    def _get_system_role(
        self,
        template_name: str,
        model_class: type[BaseMetadata],
        is_image_mode: bool = False,
        categories: dict[str, list] | None = None,
    ) -> str:
        return prompts.get_system_role(
            self._templates,
            template_name,
            model_class,
            is_image_mode=is_image_mode,
            categories=categories,
            engine_categories=self.allowed_categories,
            engine_image_categories=self.image_categories,
        )

    async def get_book_metadata(
        self,
        text: str,
        allowed_categories: dict[str, list] | None = None,
        context_name: str = "document",
    ) -> BookMetadata | None:
        """Generate book metadata from text using SSoT models and modular prompts."""
        if not self._ensure_api_key():
            return None

        prompt = self._build_document_prompt(text)
        system_role = self._get_system_role(
            "book_extractor", BookMetadata, categories=allowed_categories
        )

        initial_model = await self._call_llm(
            prompt=prompt,
            system_role=system_role,
            model_class=BookMetadata,
            allowed_categories=allowed_categories,
            context_name=context_name,
        )
        if not initial_model:
            return None
        return await self._maybe_refine(initial_model, allowed_categories, context_name)

    @staticmethod
    def _build_document_prompt(text: str) -> str:
        return prompts.build_document_prompt(text)

    def _is_metadata_complete(self, model: BookMetadata) -> bool:
        return self._validator.is_metadata_complete(model)

    async def _maybe_refine(
        self,
        initial_model: BookMetadata,
        allowed_categories: dict[str, list] | None = None,
        context_name: str = "document",
    ) -> BookMetadata:
        """Gate refinement by the refine_metadata cost setting."""
        mode = self.call_policy.refine_mode
        if mode == "always" or (mode == "auto" and not self._is_metadata_complete(initial_model)):
            return await self._refine_metadata(initial_model, allowed_categories, context_name)
        return initial_model

    async def _refine_metadata(
        self,
        initial_model: BookMetadata,
        allowed_categories: dict[str, list] | None = None,
        context_name: str = "document",
    ) -> BookMetadata:
        """Refine extracted metadata using the editor persona and SSoT schema."""
        logger.debug("Refining metadata using SSoT-based validation pass...")
        system_role = self._get_system_role(
            "refinement", BookMetadata, categories=allowed_categories
        )
        refinement_prompt = prompts.refinement_prompt(initial_model)

        try:
            refined_model = await self._call_llm(
                prompt=refinement_prompt,
                system_role=system_role,
                model_class=BookMetadata,
                allowed_categories=allowed_categories,
                context_name=context_name,
            )
            if not refined_model:
                return initial_model
            return merge_refined_metadata(initial_model, refined_model)
        except LLMError as e:
            logger.warning("Metadata refinement failed (%s); keeping initial metadata.", e)
            return initial_model

    @staticmethod
    def _encode_vision_image(image_bytes: bytes, file_name: str) -> tuple[str, str]:
        """Encode image bytes to base64 and return ``(b64_str, mime_subtype)``."""
        raw_ext = Path(file_name).suffix.lower().lstrip(".")
        if raw_ext == "jpg":
            raw_ext = "jpeg"
        if raw_ext in ("jpeg", "png", "gif", "webp"):
            return base64.b64encode(image_bytes).decode("utf-8"), raw_ext

        try:
            from io import BytesIO

            from PIL import Image

            with Image.open(BytesIO(image_bytes)) as img:
                rgb = img.convert("RGB") if img.mode not in ("RGB", "L") else img
                buf = BytesIO()
                rgb.save(buf, format="JPEG", quality=85)
                return base64.b64encode(buf.getvalue()).decode("utf-8"), "jpeg"
        except Exception as e:
            logger.debug("Could not transcode %s to JPEG (%s); sending raw bytes.", file_name, e)
            return base64.b64encode(image_bytes).decode("utf-8"), "jpeg"

    async def get_book_metadata_from_image(
        self,
        image_path: Path,
        image_data: bytes | list[bytes],
        allowed_categories: dict[str, list] | None = None,
    ) -> BookMetadata | None:
        """Extract book metadata via vision using modular prompts."""
        if not self._ensure_api_key():
            return None

        try:
            if isinstance(image_data, list):
                encoded_pairs = [
                    self._encode_vision_image(img, image_path.name) for img in image_data
                ]
                image_base64: str | list[str] = [b64 for b64, _ in encoded_pairs]
                image_format = encoded_pairs[0][1] if encoded_pairs else "jpeg"
            else:
                image_base64, image_format = self._encode_vision_image(image_data, image_path.name)

            system_role = self._get_system_role(
                "book_extractor", BookMetadata, categories=allowed_categories
            )
            initial_model = await self._call_vision_llm(
                image_base64=image_base64,
                system_role=system_role,
                file_name=image_path.name,
                model_class=BookMetadata,
                allowed_categories=allowed_categories,
                image_format=image_format,
            )
            if not initial_model:
                return None
            return await self._maybe_refine(
                initial_model, allowed_categories, context_name=image_path.name
            )
        except Exception as e:
            logger.error(f"Vision book extraction failed for {image_path.name}: {e}")
            return None

    async def get_image_metadata(
        self,
        image_path: Path,
        image_data: bytes,
        image_categories: dict[str, list] | None = None,
    ) -> ImageMetadata | None:
        """Extract image metadata for renaming using image analyzer SSoT."""
        if not self._ensure_api_key():
            return None

        try:
            image_base64, image_format = self._encode_vision_image(image_data, image_path.name)
            system_role = self._get_system_role(
                "image_analyzer",
                ImageMetadata,
                is_image_mode=True,
                categories=image_categories,
            )
            return await self._call_vision_llm(
                image_base64=image_base64,
                system_role=system_role,
                file_name=image_path.name,
                model_class=ImageMetadata,
                allowed_categories=image_categories,
                image_format=image_format,
            )
        except Exception as e:
            logger.error(f"Vision image extraction failed for {image_path.name}: {e}")
            return None

    async def _call_vision_llm(
        self,
        image_base64: str | list[str],
        system_role: str,
        file_name: str,
        model_class: type[T],
        allowed_categories: dict[str, list] | None = None,
        image_format: str | None = None,
    ) -> T | None:
        """Helper for vision calls with type-safe model validation."""
        if image_format is None:
            image_format = Path(file_name).suffix.lower().replace(".", "") or "jpeg"
            if image_format == "jpg":
                image_format = "jpeg"
            if image_format not in ("jpeg", "png", "gif", "webp"):
                image_format = "jpeg"

        images = [image_base64] if isinstance(image_base64, str) else image_base64
        content: list[dict[str, Any]] = []
        for img in images:
            content.append(
                {
                    "type": "image_url",
                    "image_url": {"url": f"data:image/{image_format};base64,{img}"},
                }
            )
        content.append(
            {
                "type": "text",
                "text": "Analyze the provided pages/images and extract metadata as JSON.",
            }
        )

        messages = cast(
            "list[ChatCompletionMessageParam]",
            [
                {"role": "system", "content": system_role},
                {"role": "user", "content": content},
            ],
        )
        return await self._generate_json_completion(
            messages, model_class, file_name, allowed_categories=allowed_categories
        )

    async def _call_llm(
        self,
        prompt: str,
        system_role: str,
        model_class: type[T],
        allowed_categories: dict[str, list] | None = None,
        context_name: str = "document",
    ) -> T | None:
        """Helper for text calls with type-safe model validation."""
        messages: list[ChatCompletionMessageParam] = [
            {"role": "system", "content": system_role},
            {"role": "user", "content": prompt},
        ]
        return await self._generate_json_completion(
            messages, model_class, allowed_categories=allowed_categories, context_name=context_name
        )

    def _prepare_completion_headers(self) -> dict[str, str] | None:
        return self._transport.prepare_headers()

    @staticmethod
    def _strip_trailing_commas(content: str) -> str:
        return json_repair.strip_trailing_commas(content)

    @classmethod
    def _try_repair_json(cls, content: str) -> str | None:
        return json_repair.try_repair_json(content)

    def _parse_json_content(self, content: str) -> dict[str, Any] | None:
        return json_repair.parse_json_content(content)

    def _validate_and_align_metadata(
        self,
        raw_data: dict[str, Any],
        model_class: type[T],
        context_name: str,
        categories_override: dict[str, list] | None = None,
    ) -> tuple[T | None, list[str] | None]:
        return self._validator.validate_and_align(
            raw_data, model_class, context_name, categories_override=categories_override
        )

    def _attempt_final_fallback(
        self,
        last_parsed_data: dict[str, Any] | None,
        model_class: type[T],
        categories_override: dict[str, list] | None = None,
    ) -> T | None:
        return self._validator.attempt_final_fallback(
            last_parsed_data, model_class, categories_override=categories_override
        )

    async def _execute_completion_with_backoff(
        self,
        messages: list[ChatCompletionMessageParam],
        temperature: float,
        headers: dict[str, str] | None,
        context_name: str,
    ) -> str | None:
        """Delegate one HTTP attempt ladder; ``asyncio.sleep`` stays patchable here."""
        return await self._transport.complete_with_backoff(
            messages,
            temperature,
            headers,
            context_name,
            sleep=asyncio.sleep,
        )

    async def _generate_json_completion(
        self,
        messages: list[ChatCompletionMessageParam],
        model_class: type[T],
        context_name: str = "document",
        allowed_categories: dict[str, list] | None = None,
    ) -> T | None:
        """Unified LLM caller returning typed Pydantic models with SSoT enforcement."""
        headers = self._prepare_completion_headers()
        last_parsed_data: dict[str, Any] | None = None

        total_attempts = 1 + self.call_policy.max_retries
        for attempt in range(total_attempts):
            try:
                temperature = (
                    self.call_policy.temperature
                    if attempt == 0
                    else self.call_policy.temperature_retry
                )
                content = await self._execute_completion_with_backoff(
                    messages=messages,
                    temperature=temperature,
                    headers=headers,
                    context_name=context_name,
                )
                if not content:
                    logger.warning(
                        "Empty LLM response for %s (Attempt %d/%d).",
                        context_name,
                        attempt + 1,
                        total_attempts,
                    )
                    continue

                raw_data = self._parse_json_content(content)
                if raw_data is None:
                    logger.warning(
                        "Could not parse JSON from LLM response for %s (Attempt %d/%d).",
                        context_name,
                        attempt + 1,
                        total_attempts,
                    )
                    continue
                last_parsed_data = raw_data

                validated_model, allowed = self._validate_and_align_metadata(
                    raw_data, model_class, context_name, categories_override=allowed_categories
                )
                if validated_model:
                    return validated_model

                if allowed:
                    logger.warning(
                        "Invalid category '%s' for %s (Attempt %d)",
                        raw_data.get("category"),
                        context_name,
                        attempt + 1,
                    )
                    messages.append({"role": "assistant", "content": content})
                    messages.append(
                        {
                            "role": "user",
                            "content": f"Category must be ONLY from: {', '.join(allowed)}",
                        }
                    )
            except LLMError:
                raise
            except Exception as e:
                logger.error(f"Failed to generate JSON completion for {context_name}: {e}")

        fallback_result = self._attempt_final_fallback(
            last_parsed_data, model_class, categories_override=allowed_categories
        )
        if fallback_result is None:
            logger.warning(
                "LLM extraction produced no valid %s for %s after %d attempt(s).",
                model_class.__name__,
                context_name,
                total_attempts,
            )
        return fallback_result
