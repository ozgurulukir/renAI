"""Settings-backed runtime values that used to live in ``constants.py``.

``settings.py`` imports pure constants at module level, so anything that reads
the settings singleton must live in a separate module. Keeping that edge here
means ``constants.py`` has no settings import at all and the former cycle is
gone. Importers continue to use the ``renai.config`` package re-exports.
"""

from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from renai.config.settings import AppSettings


def _app_settings() -> "AppSettings":
    """Lazy accessor for the settings singleton; never imported at module level."""
    from renai.config.settings import app_settings

    return app_settings


def get_ocr_lang() -> str:
    """Get OCR language from application settings (CLI env vars / user TOML / defaults)."""
    return _app_settings().ocr_lang


def get_max_text_read_size() -> int:
    """Get maximum text read size from application settings."""
    return _app_settings().max_text_read_size


def get_subprocess_timeout() -> int:
    """Get subprocess timeout from application settings."""
    return _app_settings().subprocess_timeout


__all__ = [
    "get_max_text_read_size",
    "get_ocr_lang",
    "get_subprocess_timeout",
]
