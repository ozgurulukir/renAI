"""
Configuration module for renAI.

This module provides access to all configuration-related functionality
including settings, constants, directories, and providers.
"""

from typing import Any

# Re-export for backward compatibility
from renai.config.constants import (
    APP_DATA_DIR,
    APP_NAME,
    BASE_DIR,
    CACHE_DIR,
    CATEGORIES_DEFAULT_FILE,
    CATEGORIES_FILE,
    CATEGORIES_USER_FILE,
    CONFIG_DIR,
    CONFIG_FILE,
    CUSTOM_CATEGORIES_FILE,
    DATA_DIR,
    DEBUG_DIR,
    DEFAULT_CATEGORIES,
    EVAL_LOG_FILE,
    EVAL_MODELS_DEFAULT_FILE,
    EVAL_MODELS_USER_FILE,
    FACTORY_DEFAULTS,
    FOLDER_RULES_DEFAULT_FILE,
    FOLDER_RULES_USER_FILE,
    IMAGE_CATEGORIES,
    PACKAGE_CONFIG_DIR,
    PROVIDERS_USER_FILE,
    SECRETS_FILE,
    SETTINGS_DEFAULT_FILE,
    SETTINGS_USER_FILE,
    TESSERACT_PATH,
    get_image_extensions,
    get_tesseract_path,
)
from renai.config.directories import initialize_directories
from renai.config.folder_rules import (
    FolderRule,
    get_folder_rule_for,
    load_folder_rules,
)
from renai.config.paths import (
    get_max_text_read_size,
    get_ocr_lang,
    get_subprocess_timeout,
)
from renai.config.providers import (
    get_allowed_categories,
    get_api_key,
    get_base_url,
    get_default_model,
    get_effective_model,
    get_effective_vision_model,
    get_effective_vision_provider,
    get_image_categories,
    load_all_eval_models,
    load_categories_from_file,
    load_eval_models,
    load_providers_config,
)

# PROVIDERS, CUSTOM_CONFIG, and EVAL_MODELS are resolved lazily via
# module-level __getattr__ to avoid import-time side effects.
from renai.config.settings import (
    AppSettings,
    ProviderConfig,
    ProviderSettings,
    app_settings,
    config_load_error,
    format_config_load_error,
    provider_settings,
)

__all__ = [
    "APP_DATA_DIR",
    # Constants
    "APP_NAME",
    "BASE_DIR",
    "CACHE_DIR",
    "CATEGORIES_DEFAULT_FILE",
    "CATEGORIES_FILE",
    "CATEGORIES_USER_FILE",
    "CONFIG_DIR",
    "CONFIG_FILE",
    "CUSTOM_CATEGORIES_FILE",
    "CUSTOM_CONFIG",  # pyright: ignore[reportUnsupportedDunderAll]
    "DATA_DIR",
    "DEBUG_DIR",
    "DEFAULT_CATEGORIES",
    "EVAL_LOG_FILE",
    "EVAL_MODELS",  # pyright: ignore[reportUnsupportedDunderAll]
    "EVAL_MODELS_DEFAULT_FILE",
    "EVAL_MODELS_USER_FILE",
    # Constants and helpers
    "FACTORY_DEFAULTS",
    "FOLDER_RULES_DEFAULT_FILE",
    "FOLDER_RULES_USER_FILE",
    "IMAGE_CATEGORIES",
    "PACKAGE_CONFIG_DIR",
    "PROVIDERS",  # pyright: ignore[reportUnsupportedDunderAll]
    "PROVIDERS_USER_FILE",
    "SECRETS_FILE",
    # Settings files
    "SETTINGS_DEFAULT_FILE",
    "SETTINGS_USER_FILE",
    "TESSERACT_PATH",
    "AppSettings",
    # Settings classes
    "FolderRule",
    "ProviderConfig",
    "ProviderSettings",
    "app_settings",
    "config_load_error",
    "format_config_load_error",
    "get_allowed_categories",
    "get_api_key",
    "get_base_url",
    "get_default_model",
    "get_effective_model",
    "get_effective_vision_model",
    "get_effective_vision_provider",
    "get_folder_rule_for",
    "get_image_categories",
    "get_image_extensions",
    "get_max_text_read_size",
    "get_ocr_lang",
    "get_subprocess_timeout",
    "get_tesseract_path",
    # Helper functions
    "initialize_directories",
    "load_all_eval_models",
    "load_categories_from_file",
    "load_eval_models",
    "load_folder_rules",
    "load_providers_config",
    "provider_settings",
]


# ---------------------------------------------------------------------------
# Lazy Module Attributes (PEP 562)
# ---------------------------------------------------------------------------
# Defer resolution of heavy/IO-bound attributes to first actual use.
# ---------------------------------------------------------------------------

_LAZY_NAMES = {"PROVIDERS", "CUSTOM_CONFIG", "EVAL_MODELS"}


def __getattr__(name: str) -> Any:
    """Lazily resolve heavy module attributes on first access (PEP 562)."""
    if name in _LAZY_NAMES:
        import renai.config.providers as _providers

        return getattr(_providers, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")


def __dir__() -> list[str]:
    """Include lazy attributes in dir() output for IDE discoverability."""
    module_attrs = list(globals().keys())
    return sorted(set(module_attrs) | _LAZY_NAMES)
