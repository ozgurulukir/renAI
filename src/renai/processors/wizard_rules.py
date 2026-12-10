"""
wizard_rules.py - Prompt-free decision rules for the interactive init wizard.

Validation, bounds, and default-resolution logic that the questionary-bound
steps in :mod:`renai.processors.setup_steps` consult. Like
:mod:`renai.processors.model_catalog`, this module must not drag in Rich,
questionary, or typer: the decisions are testable and reusable without an
interactive terminal.

Patch seam: the functions moved here from ``setup_steps`` resolve their
globals in this module, so tests must patch ``wizard_rules`` targets (e.g.
``PACKAGE_CONFIG_DIR``, ``select_default_model``), not the ``setup_steps``
re-export names.
"""

import tomllib

from renai.messages import setup as msg

from ..config import PACKAGE_CONFIG_DIR
from ..config.settings import AppSettings
from .model_catalog import select_default_model

KNOWN_PROVIDER_BASE_URLS: dict[str, str] = {
    "openai": "https://api.openai.com/v1",
    "deepinfra": "https://api.deepinfra.com/v1/openai",
    "openrouter": "https://openrouter.ai/api/v1",
    "deepseek": "https://api.deepseek.com/v1",
    "google": "https://generativelanguage.googleapis.com/v1beta/openai",
    "groq": "https://api.groq.com/openai/v1",
    "mistral": "https://api.mistral.ai/v1",
    "together": "https://api.together.xyz/v1",
    "perplexity": "https://api.perplexity.ai",
}


def _is_valid_base_url(url: str | None) -> bool:
    """Return True if *url* is a non-empty http:// or https:// URL."""
    if not isinstance(url, str):
        return False
    stripped = url.strip()
    return stripped.startswith(("http://", "https://")) and len(stripped) > len("https://")


def _validate_base_url(text: str) -> bool | str:
    """Validate that a base URL prompt answer is a non-empty http(s) URL."""
    if not _is_valid_base_url(text):
        return msg.Provider.INVALID_BASE_URL
    return True


def _validate_non_empty_model(text: str) -> bool | str:
    """Validate that a model prompt answer is non-empty after stripping whitespace."""
    if not text or not text.strip():
        return msg.Provider.INVALID_MODEL
    return True


def _load_packaged_default_models() -> dict[str, str]:
    """Load packaged default_model per provider from ``settings.default.toml``."""
    default_file = PACKAGE_CONFIG_DIR / "settings.default.toml"
    if not default_file.exists():
        return {}
    try:
        with default_file.open("rb") as f:
            data = tomllib.load(f)
    except Exception:
        return {}
    providers = data.get("providers")
    if not isinstance(providers, dict):
        return {}
    result: dict[str, str] = {}
    for name, entry in providers.items():
        if isinstance(entry, dict) and isinstance(entry.get("default_model"), str):
            result[name] = entry["default_model"]
    return result


def _build_provider_options(
    catalog: dict, all_devs: list[str], providers_catalog: dict | None = None
) -> list[dict]:
    """Build list of provider option dicts without popular/non-popular priority separation."""
    providers_catalog = providers_catalog or {}
    combined_devs = set(all_devs)
    if providers_catalog:
        combined_devs.update(providers_catalog.keys())

    sorted_devs = sorted(combined_devs)
    packaged_defaults = _load_packaged_default_models()

    provider_options = []
    desc_map = {
        "openai": "Official OpenAI models (GPT-4o, GPT-4o-mini)",
        "deepseek": "DeepSeek API endpoints (R1, Chat)",
        "google": "Google Gemini API via OpenAI compatibility",
        "mistral": "Mistral AI API endpoints",
        "deepinfra": msg.Provider.DEEPINFRA_DESC,
        "openrouter": msg.Provider.OPENROUTER_DESC,
    }

    for dev in sorted_devs:
        p_info = providers_catalog.get(dev, {})
        if (
            providers_catalog
            and dev in providers_catalog
            and not _is_valid_base_url(p_info.get("api"))
            and dev not in KNOWN_PROVIDER_BASE_URLS
        ):
            continue

        p_name = p_info.get("name", dev.capitalize())
        desc = desc_map.get(dev, f"Models by {p_name} from models.dev")
        default_model = select_default_model(
            dev,
            catalog,
            providers_catalog,
            vision_only=False,
            packaged_defaults=packaged_defaults,
        )

        provider_options.append({"name": dev, "desc": desc, "extra": default_model})

    if "custom" not in combined_devs:
        provider_options.append(
            {
                "name": "custom",
                "desc": msg.Provider.CUSTOM_DESC,
                "extra": "llama3",
            }
        )
    return provider_options


def _resolve_prompt_default_model(
    selected_provider: str,
    provider_options: list,
    display_choices: list[str],
    vision_only: bool,
) -> str:
    """Resolve the pre-filled default model for the model selection prompt."""
    default_model = ""
    for opt in provider_options:
        if opt["name"] == selected_provider:
            default_model = opt["extra"]
            break

    if not vision_only:
        return default_model
    if not display_choices:
        return ""
    return default_model if default_model in display_choices else display_choices[0]


def _workers_bounds() -> tuple[int, int]:
    """Return the allowed (min, max) worker range from AppSettings constraints."""
    metadata = AppSettings.model_fields["workers"].metadata
    lower = 1
    upper = 32
    for constraint in metadata:
        ge = getattr(constraint, "ge", None)
        le = getattr(constraint, "le", None)
        if ge is not None:
            lower = ge
        if le is not None:
            upper = le
    return lower, upper


def _validate_workers_input(text: str) -> bool | str:
    """Validate the workers prompt answer against the configured allowed range."""
    if not text.isdecimal():
        return msg.Settings.WORKERS_INVALID
    try:
        value = int(text)
    except ValueError:
        return msg.Settings.WORKERS_INVALID
    lower, upper = _workers_bounds()
    if not lower <= value <= upper:
        return msg.Settings.WORKERS_RANGE_INVALID.format(lower, upper)
    return True
