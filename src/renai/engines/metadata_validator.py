"""Schema/category validation and fallback selection for extracted metadata."""

import logging
from typing import Any, TypeVar

from ..config.folder_rules import resolve_allowed_bucket, resolve_fallback_category
from ..models.schemas import BaseMetadata, ImageMetadata
from .prompts import METADATA_PLACEHOLDERS, is_placeholder_value

T = TypeVar("T", bound=BaseMetadata)


def filter_model_fields(
    raw_data: dict[str, Any], model_class: type[BaseMetadata]
) -> dict[str, Any]:
    """Drop keys not present on the Pydantic model (SSoT field filtering).

    ``exif_date`` is always dropped for images: it is an internal, processor-only
    field populated from real EXIF data, never something an LLM may supply.
    """
    model_fields = model_class.model_fields.keys()
    return {
        k: v
        for k, v in raw_data.items()
        if k in model_fields and not (k == "exif_date" and model_class is ImageMetadata)
    }


def merge_refined_metadata[T: BaseMetadata](initial: T, refined: T) -> T:
    """Merge refined metadata field by field; nulls never erase found values."""
    merged = initial.model_dump()
    for field, value in refined.model_dump().items():
        if is_placeholder_value(value):
            continue
        merged[field] = value
    return type(initial)(**merged)


class MetadataValidator:
    """Applies the SSoT schema and the effective category allowlist."""

    def __init__(
        self,
        allowed_categories: dict[str, list],
        image_categories: dict[str, list],
        log: logging.Logger,
    ) -> None:
        self.allowed_categories = allowed_categories
        self.image_categories = image_categories
        self._log = log

    def is_metadata_complete(self, model: BaseMetadata) -> bool:
        """True iff title and author are present and not placeholder-ish."""
        title = (getattr(model, "title", None) or "").strip().lower()
        author = (getattr(model, "author", None) or "").strip().lower()
        return (
            bool(title and author)
            and title not in METADATA_PLACEHOLDERS
            and author not in METADATA_PLACEHOLDERS
        )

    def validate_and_align(
        self,
        raw_data: dict[str, Any],
        model_class: type[T],
        context_name: str,
        categories_override: dict[str, list] | None = None,
    ) -> tuple[T | None, list[str] | None]:
        """Validate data against the model and check category constraints.

        ``(None, None)`` means a schema failure; a valid model with an invalid
        category returns ``(None, allowed_list)`` so the caller can retry.
        """
        try:
            validated_model = model_class(**filter_model_fields(raw_data, model_class))
        except Exception as e:
            self._log.warning(f"Schema validation failed for {context_name}: {e}")
            return None, None

        lang = validated_model.language.lower()
        is_image = isinstance(validated_model, ImageMetadata)
        allowed_dict = categories_override or (
            self.image_categories if is_image else self.allowed_categories
        )
        allowed = resolve_allowed_bucket(allowed_dict, lang)

        if validated_model.category in allowed:
            return validated_model, None
        return None, allowed

    def attempt_final_fallback(
        self,
        last_parsed_data: dict[str, Any] | None,
        model_class: type[T],
        categories_override: dict[str, list] | None = None,
    ) -> T | None:
        """Fall back to a forced category from the effective allowlist (#251)."""
        if not last_parsed_data:
            return None
        try:
            filtered_data = filter_model_fields(last_parsed_data, model_class)
            allowed_dict = categories_override or (
                self.image_categories if model_class is ImageMetadata else self.allowed_categories
            )
            filtered_data["category"] = resolve_fallback_category(
                filtered_data.get("language", "en"), allowed_dict
            )
            return model_class(**filtered_data)
        except Exception as e:
            self._log.debug(
                "Could not coerce LLM JSON payload to %s (%s); treating as extraction failure.",
                model_class.__name__,
                e,
            )
            return None
