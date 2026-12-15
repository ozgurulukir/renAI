"""
Pydantic-based settings for renAI CLI application.

This module provides type-safe configuration management using pydantic-settings.

Environment Variables (with RENAI_ prefix):
    RENAI_PROVIDER: LLM provider (deepinfra, openrouter, openai, custom)
    RENAI_MODEL: Default model name
    RENAI_WORKERS: Number of concurrent workers (default: 4)
    RENAI_TEXT_LENGTH: Target text length for LLM (default: 10000)
    RENAI_EXTRACTOR: PDF text extractor (pymupdf, pdfplumber, pypdf, pypdfium2)
    RENAI_SHOW_WARNINGS: Show warnings (default: true)

API Keys (provider-specific):
    DEEPINFRA_API_KEY, OPENROUTER_API_KEY, OPENAI_API_KEY, CUSTOM_API_KEY
"""

import logging
from collections.abc import Iterable, Mapping
from typing import Any, Literal

from pydantic import BaseModel, Field, ValidationError, field_validator
from pydantic_settings import (
    BaseSettings,
    PydanticBaseSettingsSource,
    SettingsConfigDict,
    TomlConfigSettingsSource,
)

from renai.config.constants import (
    SETTINGS_DEFAULT_FILE,
    SETTINGS_USER_FILE,
)

logger = logging.getLogger(__name__)


def _normalize_str_input(v: Any, *, none_if_blank: bool) -> Any:
    """Decode bytes-like input, then strip whitespace like the ``str`` path.

    Pydantic happily decodes ``bytes``/``bytearray`` into ``str``, so a
    ``mode="before"`` validator that only handles ``str`` would let padded
    bytes (``b" sk "``) or blank bytes (``b" "``) slip past the load-time
    stripping contract (#388). Decoding here keeps one consistent policy
    for every strip validator. Invalid UTF-8 raises ``UnicodeDecodeError``
    (a ``ValueError`` subclass), which pydantic wraps as a
    ``ValidationError`` instead of propagating raw.
    """
    if isinstance(v, (bytes, bytearray)):
        v = v.decode("utf-8")
    if isinstance(v, str):
        stripped = v.strip()
        return (stripped or None) if none_if_blank else stripped
    return v


class ProviderConfig(BaseModel):
    """Provider configuration model."""

    base_url: str = Field(min_length=1, description="Base URL for the provider API")
    api_key: str | None = Field(default=None, repr=False, description="Provider API key")
    default_model: str = Field(min_length=1, description="Default model name for the provider")

    # Whitespace-only values count as blank (#381): stripping here makes
    # " " fail min_length=1 below as a clear config-load error instead of
    # propagating a nonsense model/URL into the text path.
    @field_validator("base_url", "default_model", mode="before")
    @classmethod
    def _strip_required_fields(cls, v: Any) -> Any:
        return _normalize_str_input(v, none_if_blank=False)

    # api_key is optional, so blank counts as unset (None, #385) rather
    # than failing load like the required fields above.
    @field_validator("api_key", mode="before")
    @classmethod
    def _strip_api_key(cls, v: Any) -> Any:
        return _normalize_str_input(v, none_if_blank=True)


class AppSettings(BaseSettings):
    """Application settings using Zero-Code Defaults metadata."""

    # Provider settings
    provider: str = Field(default="deepinfra", description="LLM provider")
    model: str | None = Field(default=None, description="Default model name override")
    vision_provider: str | None = Field(default=None, description="LLM provider for vision tasks")
    vision_model: str | None = Field(default=None, description="Model name for vision tasks")

    # Processing settings
    workers: int = Field(default=4, ge=1, le=32, description="Number of concurrent workers")
    text_length: int = Field(default=10000, ge=100, le=100000, description="Target text length")
    text_extraction: str = Field(
        default="head-tail", description="Extraction mode: head-tail or regular"
    )
    extraction_pages: int = Field(default=10, ge=1, description="Number of pages to read from PDFs")
    extractor: str = Field(default="pymupdf", description="PDF text extractor library")
    ocr_lang: str = Field(
        default="tur+eng",
        min_length=1,
        description="Tesseract OCR language(s), e.g. 'tur+eng'",
    )
    max_text_read_size: int = Field(
        default=1_000_000,
        ge=1000,
        description="Maximum characters read from plain-text files",
    )
    subprocess_timeout: int = Field(
        default=60,
        ge=1,
        description="Timeout (seconds) for external tool subprocesses",
    )

    # Behavior settings
    show_warnings: bool = Field(default=True, description="Show warnings before processing")
    recursive: bool = Field(default=True, description="Process subdirectories recursively")

    # Text and Content heuristics
    min_sufficient_text: int = Field(
        default=100,
        ge=10,
        description="Minimum characters for successful extraction",
    )
    head_ratio: float = Field(
        default=0.7,
        ge=0.3,
        le=0.9,
        description="Head segment ratio for head-tail extraction (0.3-0.9)",
    )
    max_filename_length: int = Field(
        default=200,
        ge=50,
        le=255,
        description="Maximum length for sanitized filenames",
    )

    # LLM extraction parameters
    llm_max_tokens: int = Field(default=1024, ge=256, description="Max tokens for LLM response")
    llm_rpm_limit: int = Field(
        default=60, ge=0, description="Requests Per Minute limit (0 for unlimited)"
    )
    # Domain rationale: metadata extraction is a short, structured call (capped
    # by llm_max_tokens), so a hung HTTP request only blocks the whole pipeline.
    # 120s comfortably covers slow 70B models on free tiers while failing an
    # unresponsive endpoint ~5x faster than the OpenAI SDK's implicit 600s.
    llm_timeout: float = Field(
        default=120.0,
        gt=0,
        description="HTTP timeout (seconds) for a single LLM API request",
    )
    # Transport-level retry budget (rate limits, 5xx, connection errors). Kept
    # separate from llm_max_retries, which bounds the JSON-validation retry loop;
    # together they cap the worst-case API cost per document.
    llm_transport_max_attempts: int = Field(
        default=5, ge=1, description="Max transport-level attempts per LLM request"
    )
    llm_backoff_initial: float = Field(
        default=2.0,
        gt=0,
        description="Initial backoff (seconds) for retryable LLM API errors",
    )
    llm_backoff_max: float = Field(
        default=60.0,
        gt=0,
        description="Upper bound (seconds) for exponential LLM backoff",
    )
    llm_temperature: float = Field(
        default=0.3,
        ge=0.0,
        le=2.0,
        description="Initial temperature for metadata extraction",
    )
    llm_temperature_retry: float = Field(
        default=0.5,
        ge=0.0,
        le=2.0,
        description="Retry temperature for metadata extraction",
    )
    llm_max_retries: int = Field(default=2, ge=0, description="Max retries for metadata extraction")
    refine_metadata: Literal["auto", "always", "never"] = Field(
        default="auto",
        description=(
            "Refinement pass control: 'auto' refines only when title/author are missing or "
            "placeholder-like; 'always'/'never' force behavior."
        ),
    )

    # Vision and Image settings
    rename_images: bool = Field(default=False, description="Rename image files using vision")
    exif: bool = Field(default=False, description="Add EXIF date to image filenames")
    vision_image_max_size: int = Field(
        default=1024,
        ge=512,
        description="Max size (pixels) for optimized vision images",
    )
    vision_image_quality: int = Field(
        default=85,
        ge=1,
        le=100,
        description="JPEG quality for vision images",
    )
    vision_dpi: int = Field(default=150, ge=72, description="DPI for PDF-to-image conversion")
    vision_max_pages: int = Field(
        default=3,
        ge=1,
        le=10,
        description="Max pages to sample for vision PDF extraction",
    )

    # Fallback settings
    fallback_mode: Literal["none", "ocr", "vision", "move"] = Field(
        default="none", description="Extraction failure strategy"
    )
    move_scan_failures: bool = Field(
        default=False, description="Move failed files to Scan_Failures"
    )

    # OCR settings
    ocr_enhanced: bool = Field(default=False, description="Enable high-quality OCR")
    skip_needs_ocr: bool = Field(default=False, description="Skip OCR for files needing fallback")
    # Domain rationale: OCR is CPU-bound in a process pool, so its concurrency is
    # deliberately independent of `workers` (which limits async LLM calls). Four
    # processes keep memory bounded on scan-heavy libraries without saturating
    # the machine; scan-heavy users can raise it alongside `workers`.
    ocr_workers: int = Field(
        default=4, ge=1, le=32, description="Process pool size for CPU-heavy OCR work"
    )
    # OCR render DPI tiers mirror vision_dpi: 150 is the floor for reliable
    # body-text recognition at reasonable cost; enhanced mode doubles it (300)
    # because deskew/threshold pipelines only pay off on denser scans.
    ocr_dpi: int = Field(default=150, ge=72, description="Render DPI for minimal-mode OCR")
    ocr_enhanced_dpi: int = Field(
        default=300, ge=72, description="Render DPI for enhanced-mode OCR"
    )
    # Metadata lives on the first pages (title page, colophon) and the last ones
    # (ISBN, references); head/tail sampling mirrors the text-side head-tail
    # split rather than scanning every page (OCR is ~100x slower than text).
    ocr_head_pages: int = Field(
        default=5, ge=1, le=50, description="First pages sampled for OCR extraction"
    )
    ocr_tail_pages: int = Field(
        default=3, ge=1, le=50, description="Last pages sampled for OCR extraction"
    )
    # Tesseract page segmentation mode: 3 = fully automatic (the safe default for
    # mixed layouts); e.g. 6 suits uniform text blocks. Operators with uniform
    # scan collections regularly retune this.
    ocr_psm: int = Field(
        default=3, ge=0, le=13, description="Tesseract page segmentation mode (psm)"
    )

    # Tool settings
    use_mutool: bool = Field(default=False, description="Use mutool for PDF-to-image")
    mutool_path: str = Field(default="mutool", description="Path to mutool executable")

    # Other heuristics
    benchmark_sample_count: int = Field(
        default=3,
        ge=1,
        description="Number of files to sample for benchmark",
    )

    # Debug settings
    debug_ocr: bool = Field(default=False, description="Save OCR debug images")

    # Provider Registry
    providers: dict[str, ProviderConfig] = Field(
        default_factory=dict, description="Standard provider definitions"
    )

    model_config = SettingsConfigDict(
        env_prefix="RENAI_",
        extra="ignore",
        toml_file=(SETTINGS_DEFAULT_FILE, SETTINGS_USER_FILE),
    )

    # Whitespace-only provider/model values count as unset (#378), matching
    # the empty-string convention: "" already means "not set" for the
    # nullable fields, so " " must not freeze into a nonsense pair.
    @field_validator("model", "vision_provider", "vision_model", mode="before")
    @classmethod
    def _strip_nullable_provider_model(cls, v: Any) -> Any:
        return _normalize_str_input(v, none_if_blank=True)

    @field_validator("provider", mode="before")
    @classmethod
    def _strip_provider(cls, v: Any) -> Any:
        # Non-nullable: a blank provider stays "" so downstream validation
        # fails closed on an unknown provider instead of silently
        # defaulting to an unrelated one.
        return _normalize_str_input(v, none_if_blank=False)

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:

        # deep_merge=True: a user `[providers.openai]` table must merge with the
        # default file's providers registry instead of replacing it wholesale,
        # otherwise user edits would hide every other built-in provider.
        return (
            init_settings,
            env_settings,
            TomlConfigSettingsSource(settings_cls, deep_merge=True),
        )


class ProviderSettings(BaseSettings):
    """Provider-specific API settings."""

    # API Keys
    deepinfra_api_key: str | None = Field(default=None, repr=False)
    openrouter_api_key: str | None = Field(default=None, repr=False)
    openai_api_key: str | None = Field(default=None, repr=False)

    # Provider-specific models
    deepinfra_model: str | None = None
    openrouter_model: str | None = None
    openai_model: str | None = None

    # Custom provider settings
    custom_api_base_url: str = Field(
        default="http://localhost:8000/v1",
        description="Custom provider base URL",
    )
    custom_api_key: str = Field(
        default="not-required", repr=False, description="Custom provider API key"
    )
    custom_model: str = Field(default="llama3", description="Custom provider model name")

    model_config = SettingsConfigDict(env_prefix="", extra="allow")

    # Whitespace-only model values count as unset (#381), matching the
    # AppSettings convention (#378): nullable *_model fields fall back to
    # the provider default instead of sending " " to the API.
    @field_validator("deepinfra_model", "openrouter_model", "openai_model", mode="before")
    @classmethod
    def _strip_nullable_models(cls, v: Any) -> Any:
        return _normalize_str_input(v, none_if_blank=True)

    @field_validator("custom_api_base_url", "custom_model", "custom_api_key", mode="before")
    @classmethod
    def _strip_custom_fields(cls, v: Any) -> Any:
        # Non-nullable: strip only. "" is already the accepted "unset"
        # value for custom_api_base_url (get_base_url falls back on falsy),
        # and custom_model stays ""-tolerant rather than aborting config
        # load over a blank entry (#381). custom_api_key follows the same
        # rule (#385): a padded " not-required " normalizes to the sentinel
        # and "" counts as unset at the get_api_key seam.
        return _normalize_str_input(v, none_if_blank=False)

    # Nullable *_api_key fields: blank counts as unset (#385), matching
    # the *_model convention above. Extra *_api_key fields (arbitrary
    # catalog providers) have no declared validator and are normalized
    # at the get_api_key seam instead.
    @field_validator("deepinfra_api_key", "openrouter_api_key", "openai_api_key", mode="before")
    @classmethod
    def _strip_nullable_api_keys(cls, v: Any) -> Any:
        return _normalize_str_input(v, none_if_blank=True)

    def __repr_args__(self) -> Iterable[tuple[str | None, Any]]:
        """Exclude any ``*_api_key`` fields (including dynamic extra fields) from repr."""
        return [
            (key, value)
            for key, value in super().__repr_args__()
            if not (isinstance(key, str) and key.endswith("_api_key"))
        ]

    @classmethod
    def settings_customise_sources(
        cls,
        settings_cls: type[BaseSettings],
        init_settings: PydanticBaseSettingsSource,
        env_settings: PydanticBaseSettingsSource,
        dotenv_settings: PydanticBaseSettingsSource,  # noqa: ARG003
        file_secret_settings: PydanticBaseSettingsSource,  # noqa: ARG003
    ) -> tuple[PydanticBaseSettingsSource, ...]:
        from renai.config.constants import SECRETS_FILE

        return (
            init_settings,
            env_settings,
            TomlConfigSettingsSource(settings_cls, SECRETS_FILE),
        )


# Global settings instances
# Malformed TOML (or any validation failure) must never crash module imports:
# keep a minimal factory-default instance, log the offending field(s) loudly,
# and record the failure so the CLI can report it and exit instead of silently
# running the whole session on factory defaults.
config_load_error: Exception | None = None


def _format_error_loc(raw_loc: Any) -> str:
    """Render an error ``loc`` as dotted text.

    Real pydantic locs are tuples; a plain string is rendered as-is rather
    than joined character-by-character, and anything else is ``<model>``.
    """
    if isinstance(raw_loc, str):
        return raw_loc or "<model>"
    if isinstance(raw_loc, (tuple, list)):
        return ".".join(str(part) for part in raw_loc) or "<model>"
    return "<model>"


_MAX_ERROR_PAYLOAD_DEPTH = 4
_MIN_SCRUB_LENGTH = 3


def _collect_string_values(value: Any, _depth: int = 0) -> list[str]:
    """Collect the string leaves of an error ``input``/``ctx`` payload."""
    collected: list[str] = []
    if _depth <= _MAX_ERROR_PAYLOAD_DEPTH:
        if isinstance(value, str):
            collected = [value] if value else []
        elif isinstance(value, (bytes, bytearray)):
            text = bytes(value).decode("utf-8", errors="replace")
            collected = [text] if text else []
        elif isinstance(value, BaseException):
            collected = _collect_string_values(str(value), _depth + 1)
        elif isinstance(value, dict):
            for item in value.values():
                collected.extend(_collect_string_values(item, _depth + 1))
        elif isinstance(value, (list, tuple, set, frozenset)):
            for item in value:
                collected.extend(_collect_string_values(item, _depth + 1))
    return collected


def _scrub_error_message(msg: str, err: Mapping[str, Any]) -> str:
    """Remove input/ctx string values echoed into a validator message.

    Only values of at least 3 characters are scrubbed, so coincidental
    short substrings in legitimate wording survive; input values are
    scrubbed before composite ctx strings (e.g. a ``ValueError`` message)
    so the surrounding wording is preserved where possible.
    """
    for source in (err.get("input"), err.get("ctx")):
        for value in sorted(set(_collect_string_values(source)), key=len, reverse=True):
            if len(value) >= _MIN_SCRUB_LENGTH:
                msg = msg.replace(value, "***")
    return msg


def format_config_load_error(exc: Exception) -> str:
    """Render a config load failure without echoing any input values.

    ``str(ValidationError)`` embeds the offending ``input_value``. For
    ``*_api_key`` fields that writes key-shaped values into logs users
    attach to bug reports (#387); a ``missing``/model error on a sibling
    field can even echo the whole parent dict, secret included. So this
    rebuilds details from ``loc``/``msg``/``type`` only, for every field:
    predicate-free, and future secret fields are covered automatically.
    As a backstop, any ``input``/``ctx`` string echoed into ``msg`` (e.g. a
    future ``value_error`` validator interpolating the offending value) is
    scrubbed to ``***`` — see AGENTS.md "Secrets, Errors & Logging".
    Non-validation errors (e.g. TOML decode) carry positions/paths, not
    source values, and are rendered as-is.
    """
    if not isinstance(exc, ValidationError):
        return str(exc)
    try:
        errors = exc.errors()
    except Exception:
        # Never fall back to str(exc): it would reintroduce the input leak,
        # and raising here would crash the import-time recovery path.
        return "validation failed (details unavailable)"
    if not isinstance(errors, (list, tuple)):
        return "validation failed (details unavailable)"
    if not errors:
        return "validation failed (no details)"
    parts: list[str] = []
    try:
        for err in errors:
            if not isinstance(err, dict):
                continue
            loc = _format_error_loc(err.get("loc", ()))
            msg = _scrub_error_message(str(err.get("msg") or "validation error"), err)
            err_type = err.get("type")
            parts.append(f"{loc}: {msg} [type={err_type}]" if err_type else f"{loc}: {msg}")
    except Exception:
        # Backstop: malformed payloads must never crash the recovery path.
        parts = []
    if not parts:
        return "validation failed (details unavailable)"
    return "; ".join(parts)


def _log_config_load_failure(exc: Exception) -> None:
    """Log a settings load failure, naming the offending field(s) when known."""
    if isinstance(exc, ValidationError):
        try:
            fields = ", ".join(
                sorted({_format_error_loc(err.get("loc", ())) for err in exc.errors()})
            )
        except Exception:
            fields = "<unknown>"
        logger.error(
            "Invalid renAI configuration; offending field(s): %s. Details: %s",
            fields,
            format_config_load_error(exc),
        )
    else:
        logger.error("Failed to load renAI configuration: %s", format_config_load_error(exc))


def _recover_provider_registry() -> dict[str, ProviderConfig]:
    """Best-effort recovery of the provider registry from raw TOML files.

    Used only when the full settings load fails: valid provider tables are kept
    so diagnostics like `renai providers` stay meaningful. Partial user tables
    are merged onto the default-file entry before validation so single-field
    overrides (such as ``default_model``) are preserved.
    """
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore[no-redef]

    raw_providers: dict[str, dict] = {}
    registry: dict[str, ProviderConfig] = {}
    for path in (SETTINGS_DEFAULT_FILE, SETTINGS_USER_FILE):
        if not path.is_file():
            continue
        try:
            with path.open("rb") as f:
                data = tomllib.load(f)
        except Exception as exc:
            logger.warning("Could not parse %s during settings recovery: %s", path, exc)
            continue
        for name, table in (data.get("providers") or {}).items():
            if not isinstance(table, dict):
                continue
            merged = {**raw_providers.get(name, {}), **table}
            try:
                registry[name] = ProviderConfig.model_validate(merged)
                raw_providers[name] = merged
            except Exception:
                logger.warning(
                    "Skipping invalid provider table '%s' while recovering settings.", name
                )
    return registry


def _annotate_toml_decode_error(exc: Exception) -> Exception:
    """Attach the offending file path to a TOMLDecodeError when identifiable."""
    try:
        import tomllib
    except ImportError:
        import tomli as tomllib  # type: ignore[no-redef]

    if not isinstance(exc, tomllib.TOMLDecodeError):
        return exc

    from renai.config.constants import SECRETS_FILE

    for path in (SETTINGS_USER_FILE, SETTINGS_DEFAULT_FILE, SECRETS_FILE):
        if not path.is_file():
            continue
        try:
            with path.open("rb") as f:
                tomllib.load(f)
        except tomllib.TOMLDecodeError:
            return tomllib.TOMLDecodeError(f"{path}: {exc}")
        except OSError:
            continue
    return exc


try:
    app_settings = AppSettings()
    provider_settings = ProviderSettings()
except Exception as exc:
    config_load_error = _annotate_toml_decode_error(exc)
    _log_config_load_failure(config_load_error)
    # The custom config sources (env TOML, secrets TOML) drive *every*
    # `AppSettings()`/`ProviderSettings()` construction, so re-invoking the
    # constructor would just fail again. `model_construct` builds the instance
    # directly from pydantic defaults, bypassing all config sources and validation
    # entirely, guaranteeing a genuinely-factory-default result that cannot raise.
    app_settings = AppSettings.model_construct(providers=_recover_provider_registry())
    provider_settings = ProviderSettings.model_construct()
