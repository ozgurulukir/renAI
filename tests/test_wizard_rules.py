"""Direct tests for the prompt-free wizard decision rules.

wizard_rules.py owns validation, bounds, and default resolution with no
questionary/Rich imports, so these tests need no interactive mocking.
"""

from pathlib import Path

from renai.config.settings import AppSettings
from renai.processors import wizard_rules


def test_is_valid_base_url_rejects_non_http_schemes():
    assert wizard_rules._is_valid_base_url(None) is False
    assert wizard_rules._is_valid_base_url(123) is False
    assert wizard_rules._is_valid_base_url("ftp://example.com") is False
    assert wizard_rules._is_valid_base_url("https://") is False  # bare scheme
    assert wizard_rules._is_valid_base_url("   ") is False


def test_is_valid_base_url_accepts_http_s_and_strips():
    assert wizard_rules._is_valid_base_url("https://api.example.com/v1") is True
    assert wizard_rules._is_valid_base_url("  http://localhost:8000/v1  ") is True


def test_validate_base_url_returns_message_on_invalid():
    result = wizard_rules._validate_base_url("nope")
    assert isinstance(result, str)
    assert result == wizard_rules.msg.Provider.INVALID_BASE_URL


def test_validate_non_empty_model_rejects_blank():
    assert wizard_rules._validate_non_empty_model("") is not True
    assert wizard_rules._validate_non_empty_model("   ") is not True
    assert wizard_rules._validate_non_empty_model("gpt-4o") is True


def test_resolve_prompt_default_model_non_vision_uses_option_extra():
    options = [{"name": "openai", "extra": "gpt-4o"}]
    assert wizard_rules._resolve_prompt_default_model("openai", options, [], False) == "gpt-4o"
    assert wizard_rules._resolve_prompt_default_model("groq", options, [], False) == ""


def test_resolve_prompt_default_model_vision_falls_back_to_first_choice():
    options = [{"name": "openai", "extra": "gpt-4o"}]
    # Default present in choices: kept.
    assert (
        wizard_rules._resolve_prompt_default_model("openai", options, ["gpt-4o", "o3"], True)
        == "gpt-4o"
    )
    # Default absent from vision choices: first choice wins.
    assert wizard_rules._resolve_prompt_default_model("openai", options, ["o3"], True) == "o3"
    # No choices at all: empty default.
    assert wizard_rules._resolve_prompt_default_model("openai", options, [], True) == ""


def test_workers_bounds_match_appsettings_constraints():
    lower, upper = wizard_rules._workers_bounds()
    metadata = AppSettings.model_fields["workers"].metadata
    seen: dict[str, int] = {}
    for constraint in metadata:
        ge = getattr(constraint, "ge", None)
        le = getattr(constraint, "le", None)
        if ge is not None:
            seen["ge"] = ge
            assert lower == ge
        if le is not None:
            seen["le"] = le
            assert upper == le
    # Both bounds must actually be present: asserting only inside the
    # branches would pass vacuously if the metadata shape changed.
    assert seen == {"ge": 1, "le": 32}


def test_validate_workers_input_rejects_out_of_range():
    lower, upper = wizard_rules._workers_bounds()
    assert wizard_rules._validate_workers_input("abc") is not True
    assert wizard_rules._validate_workers_input(str(lower - 1)) is not True
    assert wizard_rules._validate_workers_input(str(upper + 1)) is not True
    assert wizard_rules._validate_workers_input(str(lower)) is True
    assert wizard_rules._validate_workers_input(str(upper)) is True


def test_load_packaged_default_models_missing_file(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(wizard_rules, "PACKAGE_CONFIG_DIR", tmp_path)
    assert wizard_rules._load_packaged_default_models() == {}


def test_load_packaged_default_models_malformed_toml(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(wizard_rules, "PACKAGE_CONFIG_DIR", tmp_path)
    (tmp_path / "settings.default.toml").write_text("not [valid toml")
    assert wizard_rules._load_packaged_default_models() == {}


def test_load_packaged_default_models_reads_string_defaults(tmp_path: Path, monkeypatch):
    monkeypatch.setattr(wizard_rules, "PACKAGE_CONFIG_DIR", tmp_path)
    (tmp_path / "settings.default.toml").write_text(
        '[providers.openai]\ndefault_model = "gpt-4o-mini"\n[providers.custom]\nno_default = true\n'
    )
    assert wizard_rules._load_packaged_default_models() == {"openai": "gpt-4o-mini"}
