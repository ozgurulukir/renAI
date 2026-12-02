"""Prompt composition for the two-pass extraction and refinement workflow."""

import json
import re
from pathlib import Path
from typing import Any

from ..exceptions import ConfigurationError
from ..models.schemas import BaseMetadata

TEMPLATE_NAMES = ("system_base", "book_extractor", "refinement", "image_analyzer")

# Values that indicate missing/placeholder metadata (P0-1 refinement gate).
METADATA_PLACEHOLDERS = frozenset(
    {
        "",
        "unknown",
        "unknown title",
        "unknown author",
        "untitled",
        "n/a",
        "na",
        "none",
        "null",
        "-",
        "--",
    }
)

# Closing-tag sequences that must be neutralised before they are used as
# prompt wrappers, so embedded occurrences cannot terminate the block early.
_CLOSING_TAG_REPLACEMENTS: tuple[tuple[str, str], ...] = (
    ("</document_content>", "[/document_content]"),
    ("</initial_metadata>", "[/initial_metadata]"),
)


def neutralise_closing_tags(text: str) -> str:
    """Defuse closing-tag sequences in untrusted text before prompt wrapping."""
    for tag, replacement in _CLOSING_TAG_REPLACEMENTS:
        text = text.replace(tag, replacement)
        text = re.sub(re.escape(tag).replace("<", r"<\s*"), replacement, text, flags=re.IGNORECASE)
    return text


def build_document_prompt(text: str) -> str:
    """Build LLM prompt with head/tail markers if separator is present."""
    text = neutralise_closing_tags(text)
    separator = "\n---\n"
    if separator in text:
        head_text, tail_text = text.split(separator, 1)
        return (
            f"<document_content>\n"
            f"<document_head>\n{head_text}\n</document_head>\n"
            f"<document_tail>\n{tail_text}\n</document_tail>\n"
            f"</document_content>"
        )
    return f"<document_content>\n{text}\n</document_content>"


def is_placeholder_value(value: Any) -> bool:
    """True for null or placeholder-ish string values (\"Unknown\", \"-\", ...)."""
    if value is None:
        return True
    return isinstance(value, str) and value.strip().lower() in METADATA_PLACEHOLDERS


def load_all_templates(prompts_dir: Path) -> dict[str, str]:
    """Load and validate all prompt templates from the prompts directory."""
    templates: dict[str, str] = {}
    for name in TEMPLATE_NAMES:
        path = prompts_dir / f"{name}.txt"
        try:
            with path.open(encoding="utf-8") as f:
                content = f.read().strip()
        except OSError as e:
            raise ConfigurationError(
                f"Failed to read prompt template {path}: {e}. "
                "The renAI installation appears to be incomplete or corrupted."
            ) from e
        if not content:
            raise ConfigurationError(
                f"Prompt template is empty: {path}. "
                "The renAI installation appears to be incomplete or corrupted."
            )
        templates[name] = content
    return templates


def format_category_table(categories: dict[str, list]) -> str:
    """Format a category dictionary into a markdown table for prompts."""
    tr_cats = ", ".join(categories.get("tr", []))
    en_cats = ", ".join(categories.get("en", []))
    return f"| **Turkish (tr)** | {tr_cats} |\n| **English/Other (en)** | {en_cats} |"


def get_system_role(
    templates: dict[str, str],
    template_name: str,
    model_class: type[BaseMetadata],
    *,
    is_image_mode: bool = False,
    categories: dict[str, list] | None = None,
    engine_categories: dict[str, list] | None = None,
    engine_image_categories: dict[str, list] | None = None,
) -> str:
    """Compose a full system role prompt using templates and schema injection."""
    base = templates.get("system_base", "")
    template = templates.get(template_name, "")

    cats = categories or (
        (engine_image_categories or {}) if is_image_mode else (engine_categories or {})
    )
    category_table = format_category_table(cats)

    schema_dict = model_class.model_json_schema()
    example_json = {
        prop: info.get("description", prop)
        for prop, info in schema_dict.get("properties", {}).items()
        if prop != "exif_date"  # Hide internal fields
    }

    formatted_base = base.format(category_table=category_table)
    security_warning = formatted_base.split("### **Guidelines:**")[0].strip()

    return template.format(
        system_base=formatted_base,
        security_warning=security_warning,
        category_table=category_table,
        category_rules=f"### **Category & Language Rules:**\n{category_table}",
        json_schema=json.dumps(example_json, indent=4, ensure_ascii=False),
    )


def refinement_prompt(initial_model: BaseMetadata) -> str:
    """Wrap a first-pass model for the Senior Editor refinement pass."""
    payload = neutralise_closing_tags(initial_model.model_dump_json(ensure_ascii=False))
    return f"<initial_metadata>\n{payload}\n</initial_metadata>"
