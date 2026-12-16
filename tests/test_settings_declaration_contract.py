"""Executable declaration contract for renAI options (derived from AppSettings).

Every renAI option is declared on four independent surfaces:

1. ``AppSettings`` (``config/settings.py``) — the authoritative Python field:
   name, default, and bounds. This is also the *fallback layer* the
   malformed-TOML recovery path (``model_construct``) relies on, so it must
   stay in sync with the shipped TOML even though the TOML is the runtime
   primary source via ``TomlConfigSettingsSource``.
2. ``settings.default.toml`` — the shipped factory defaults (44 active keys;
   3 fields deliberately present only as comments).
3. ``docs/configuration.md`` — the user-facing ``RENAI_<FIELD>`` env-var
   reference (hand-maintained).
4. ``ProcessingConfig.from_app_settings`` — the single translator mapping
   settings into the pipeline config (43 of 47 scalar fields; 4 escapes).

This module is a verification seam: production behavior is unchanged, and the
whole contract is derived from ``AppSettings.model_fields`` so that adding a
knob updates the expectations automatically. When one of these tests fails,
the fix is usually one line on the surface named in the test id:

- ``test_toml_*`` failure → add/fix the key in ``settings.default.toml``.
- ``test_docs_*`` failure → add/fix the row in ``docs/configuration.md``.
- ``test_translator_*`` failure → map the field in ``from_app_settings``
  (or record it in ``ESCAPES`` if it deliberately bypasses the translator).

Deliberate exceptions live in the module-level tables below; extend them
(with a justification) rather than weakening an assertion.
"""

import ast
import inspect
import re
import textwrap
from pathlib import Path
from typing import Any, Literal, get_args, get_origin

import pytest

from renai.config.constants import FACTORY_DEFAULTS
from renai.config.settings import AppSettings
from renai.models.schemas import ProcessingConfig

DOCS_FILE = Path(__file__).resolve().parents[1] / "docs" / "configuration.md"

# Fields that are not scalar knobs and never appear as a flat TOML key.
NON_SCALAR_FIELDS = frozenset({"providers"})

# Fields whose TOML line is a commented-out example: no active key, Python
# default stays None, docs row still exists.
COMMENTED_TOML_FIELDS = frozenset({"model", "vision_provider", "vision_model"})

# Scalar fields that deliberately bypass ProcessingConfig.from_app_settings,
# with the reason each escape exists (re-checked by
# test_escape_justifications_still_apply so a stale entry fails loud).
ESCAPES = {
    "show_warnings": "read directly by the CLI warning panel (cli.py display_warnings)",
    "max_text_read_size": "read via the config.paths.get_max_text_read_size accessor",
    "provider": "per-run pipeline parameter, resolved in cli.py (no ProcessingConfig field)",
    "model": "per-run pipeline parameter, resolved in cli.py (no ProcessingConfig field)",
}

# Settings field -> ProcessingConfig field renames inside the translator.
RENAMES = {"exif": "add_exif_date", "skip_needs_ocr": "skip_ocr_checks"}


# =============================================================================
# Contract readers (derive every expectation from AppSettings.model_fields)
# =============================================================================


def _scalar_fields() -> dict[str, Any]:
    """The scalar option universe: name -> FieldInfo, derived from the model."""
    return {
        name: info
        for name, info in AppSettings.model_fields.items()
        if name not in NON_SCALAR_FIELDS
    }


def _field(name: str) -> Any:
    return _scalar_fields()[name]


def _default(name: str, info: Any) -> Any:
    if info.is_required():
        pytest.fail(f"{name!r} has no Python default; every scalar option must declare one")
    return info.get_default(call_default_factory=True)


def _env_name(name: str, info: Any = None) -> str:
    """Derive RENAI_<FIELD> from the env prefix; honor a string alias if set."""
    base = name
    if info is not None:
        alias = info.validation_alias or info.alias
        if isinstance(alias, str):
            base = alias
    prefix = AppSettings.model_config.get("env_prefix", "")
    return f"{prefix}{base.upper()}"


def _docs_rows() -> dict[str, dict[str, str]]:
    """Parse the RENAI_* reference tables from docs/configuration.md.

    Returns {field_name: {"env": ..., "default": ..., "notes": ...}} scoped to
    the ``### RENAI_* Settings Reference`` section (ends at the next ``##``).
    """
    section: list[str] = []
    in_section = False
    for line in DOCS_FILE.read_text(encoding="utf-8").splitlines():
        if line.startswith("### ") and "RENAI_" in line:
            in_section = True
            continue
        if in_section and line.startswith("## "):
            break
        if in_section:
            section.append(line)

    rows: dict[str, dict[str, str]] = {}
    for line in section:
        if not line.startswith("|"):
            continue
        cells = [cell.strip() for cell in line.strip("|").split("|", 3)]
        if len(cells) != 4 or set(cells[0]) <= {"-", ":", " "} or cells[0] == "Field":
            continue  # separator/header rows and non-table lines
        field, env, default, notes = cells
        rows[field.strip("`")] = {
            "env": env.strip("`"),
            "default": default.strip("`"),
            "notes": notes,
        }
    return rows


def _format_bound(value: Any) -> str:
    return str(value)


def _bound_tokens(info: Any) -> list[str]:
    """Canonical bound tokens the docs tables use (`1..32`, `>= 1`, `> 0`)."""
    ge = le = gt = lt = None
    for constraint in info.metadata:
        ge = getattr(constraint, "ge", ge)
        le = getattr(constraint, "le", le)
        gt = getattr(constraint, "gt", gt)
        lt = getattr(constraint, "lt", lt)
    if ge is not None and le is not None:
        return [f"{_format_bound(ge)}..{_format_bound(le)}"]
    if ge is not None:
        return [f">= {_format_bound(ge)}"]
    if gt is not None:
        return [f"> {_format_bound(gt)}"]
    if le is not None:
        return [f"<= {_format_bound(le)}"]
    if lt is not None:
        return [f"< {_format_bound(lt)}"]
    return []


def _literal_tokens(info: Any) -> list[str]:
    if get_origin(info.annotation) is not Literal:
        return []
    return [str(choice) for choice in get_args(info.annotation)]


def _constraint_tokens(info: Any) -> list[str]:
    return [*_bound_tokens(info), *_literal_tokens(info)]


def _translator_mapped_keys() -> set[str]:
    """Settings fields mapped inside from_app_settings' literal fields dict."""
    source = textwrap.dedent(inspect.getsource(ProcessingConfig.from_app_settings))
    tree = ast.parse(source)
    for node in ast.walk(tree):
        value = getattr(node, "value", None)
        if not isinstance(value, ast.Dict):
            continue
        if isinstance(node, ast.AnnAssign):
            targets = [node.target.id] if isinstance(node.target, ast.Name) else []
        elif isinstance(node, ast.Assign):
            targets = [t.id for t in node.targets if isinstance(t, ast.Name)]
        else:
            continue
        if "fields" not in targets:
            continue
        return {
            key.value
            for key in value.keys
            if isinstance(key, ast.Constant) and isinstance(key.value, str)
        }
    pytest.fail(
        "ProcessingConfig.from_app_settings no longer builds a literal 'fields' dict; "
        "update tests/test_settings_declaration_contract.py to the new shape."
    )


# =============================================================================
# Set-level contract: the surfaces agree on WHICH fields exist
# =============================================================================


class TestDeclarationUniverse:
    """Set-level contract: all four surfaces agree on WHICH fields exist."""

    def test_toml_active_keys_match_scalar_universe(self):
        expected = set(_scalar_fields()) - COMMENTED_TOML_FIELDS
        assert set(FACTORY_DEFAULTS) - {"providers"} == expected

    def test_docs_rows_match_scalar_universe(self):
        assert set(_docs_rows()) == set(_scalar_fields())

    def test_translator_coverage_matches_scalar_universe(self):
        # Mapped keys are ProcessingConfig-side names; RENAMES accounts for the
        # settings fields whose config field carries a different name.
        expected = {RENAMES.get(name, name) for name in set(_scalar_fields()) - set(ESCAPES)}
        mapped = _translator_mapped_keys()
        assert mapped == expected
        for config_key in mapped:
            assert config_key in ProcessingConfig.model_fields

    def test_escape_justifications_still_apply(self):
        for name, reason in ESCAPES.items():
            assert name in _scalar_fields()
            assert reason
            # An escape means "not translated by from_app_settings"; the field
            # may still legitimately exist on ProcessingConfig for other uses.
            assert name not in _translator_mapped_keys()


# =============================================================================
# Value-level contract: the surfaces agree on WHAT each field declares
# =============================================================================


@pytest.mark.parametrize("name", sorted(set(_scalar_fields()) - COMMENTED_TOML_FIELDS))
def test_toml_default_matches_field_default(name):
    assert FACTORY_DEFAULTS[name] == _default(name, _field(name))


@pytest.mark.parametrize("name", sorted(_scalar_fields()))
def test_docs_env_name_matches_derived(name):
    assert _docs_rows()[name]["env"] == _env_name(name, _field(name))


@pytest.mark.parametrize("name", sorted(_scalar_fields()))
def test_docs_default_matches_field_default(name):
    doc_default = _docs_rows()[name]["default"]
    if doc_default == "null":
        literal: Any = None
    elif doc_default == "true":
        literal = True
    elif doc_default == "false":
        literal = False
    else:
        try:
            literal = ast.literal_eval(doc_default)
        except (ValueError, SyntaxError):
            pytest.fail(
                f"{name!r}: docs Default cell must be a Python literal, got {doc_default!r}"
            )
    assert literal == _default(name, _field(name))


@pytest.mark.parametrize(
    "name", sorted(n for n, info in _scalar_fields().items() if _constraint_tokens(info))
)
def test_docs_constraint_note_matches_field_bounds(name):
    """Docs Notes cells must carry the canonical constraint form.

    Canonical tokens: `A..B` (ge+le), `>= A` (ge), `> A` (gt), and the bare
    Literal choices. Rewording the prose is fine as long as the canonical
    token survives — it encodes the constraint *direction*, which a
    direction-blind number check cannot.
    """
    notes = _docs_rows()[name]["notes"]
    info = _field(name)
    for token in _bound_tokens(info):
        # No digit/dot immediately before: `11..32` must not satisfy `1..32`.
        pattern = rf"(?<![\d.]){re.escape(token)}\b"
        assert re.search(pattern, notes), (
            f"docs Notes cell for {name!r} must mention the canonical bound {token!r}"
        )
    for token in _literal_tokens(info):
        assert re.search(rf"\b{re.escape(token)}\b", notes), (
            f"docs Notes cell for {name!r} must mention the choice {token!r}"
        )
