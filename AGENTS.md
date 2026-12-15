# AGENTS.md

Guidance for coding agents working on **renAI** (Python 3.12+ async CLI tool that renames and organizes PDFs, e-books, Office docs, plain text, and images via LLMs and OCR).

## Project Overview

- **Package**: `renai` (`src/renai/`, `src-layout` with Hatchling, version in `src/renai/__init__.py`)
- **CLI Entry Point**: `renai.cli:app` (Typer)
- **Docs**: User guides and references live in [`docs/`](docs/index.md) and [`README.md`](README.md); internal settings schema lives in `src/renai/config/settings.default.toml`.

### Core Pipeline & Module Seams

```text
CLI (cli.py)
  -> Orchestrator (processors/orchestrator.py)
       |-- setup_engines() -> OCREngine, LLMEngine, BookProcessor
       |-- collect_files() -> excludes Quarantine dirs via resolved paths
       -> BookProcessor (processors/book.py) [per-file async]
            |-- TextExtractor (processors/text_extractor.py)
            |     |-- PDF backends (extractors/pdf_extractors.py: pymupdf, pdfplumber, pypdf, pypdfium2)
            |     |-- OCREngine (engines/ocr.py) + PageRenderer seam (engines/render.py: mutool / pymupdf)
            |-- VisualProcessor (processors/visual.py) -> PageRenderer + vision LLM
            |-- LLMEngine (engines/llm.py) -> two-pass extraction + Senior Editor refinement
            |-- Cache (cache/manager.py + cache/middleware.py) [SQLite WAL, SHA256-keyed, single-flight]
            |-- Filename Builder (filename/builder.py) -> strict BaseMetadata templates/patterns
            |-- FileOrganizer (file_ops/organizer.py) -> safe_move_file / safe_copy_file (file_ops/operations.py)
```

## Setup Commands

Requires Python 3.12+ and [`uv`](https://docs.astral.sh/uv/) (`uv.lock` is authoritative).

```bash
uv sync --all-extras          # Full local environment (includes optional pdf-extra backends)
uv sync --group dev           # Dev tools (pytest, ruff, pyright, optional PDF backends)
uv sync --group test          # Minimal test environment (CI)
uv sync --group lint          # Lint/typecheck environment (CI)
```

Optional system binaries:

- `tesseract-ocr` for OCR fallback tests/runs.
- `mupdf-tools` (`mutool`) so `mutool` rendering characterization tests run instead of skipping (`test_page_render_characterization.py`).

## Development Workflow

```bash
uv run renai --help
uv run renai process "path/to/files" --mode copy --dry-run
uv run renai init             # Interactive setup wizard
RENAI_LOG_LEVEL=DEBUG uv run renai process "path/to/files" --dry-run
```

- **Environment overrides**: Every `AppSettings` field maps to `RENAI_<FIELD>` (see `src/renai/config/settings.default.toml`). Provider keys use `<PROVIDER>_API_KEY`.
- **Logging**: Configured in `logging_config.py` onto `sys.stderr` (`JsonFormatter` or console; `_LiveAwareStderrHandler` buffers logs while Rich `Live` is open so terminal UI stays intact).

## Testing Instructions

`pyproject.toml` configures `pytest` with `asyncio_mode = "auto"` and `pythonpath = ["src"]` (no `@pytest.mark.asyncio` needed).

```bash
uv run pytest tests/ -v
uv run pytest tests/ -v --tb=short --cov=src/renai --cov-report=term-missing --cov-fail-under=90
uv run pytest tests/test_cache_manager.py -v
```

### Test Conventions & Gotchas

- **Conditional mocking (`tests/conftest.py`)**: `mock_if_missing` allows tests to run in minimal CI environments; keep heavy third-party imports mocked or guarded when adding tests.
- **Directory isolation**: `_isolate_app_dirs` (`autouse=True`) redirects `APP_DATA_DIR`, `CACHE_DIR`, `DATA_DIR`, `CONFIG_DIR`, and `DEBUG_DIR` to `tmp_path` so tests never touch user data or `undo_journal.jsonl`.
- **LRU cache resets**: Functions like `load_folder_rules()` and `global_categories_signature()` in `config/folder_rules.py` use `@lru_cache`; call `.cache_clear()` in tests that mutate rules or categories.
- **Local fixtures**: Keep test helpers local to each test file instead of modifying shared test harnesses unless strictly required.

## Code Style & Architecture Guidelines

Formatting, Ruff rule selection, and Pyright settings live in `pyproject.toml` and `pyrightconfig.json` (100-char Python lines, 120-char Markdown in `.rumdl.toml`, Python 3.12, Pyright `standard`). Follow these codebase-specific contracts:

- **Config import path**: Import settings from `renai.config` (the old `renai.settings` shim was removed).
- **Single config population path**: `ProcessingConfig.from_app_settings` (`models/schemas.py`) is the sole translator from `app_settings` + CLI overrides into `ProcessingConfig`.
- **No call-time globals in engines**: `setup_engines` (`processors/orchestrator.py`) injects resolved `LLMCallPolicy` and construction-time knobs into `LLMEngine`, `OCREngine`, and `PageRenderer`; engines read their own attributes rather than `app_settings`.
- **Lazy package & config exports**: `renai/__init__.py` and `renai/config/providers.py` resolve heavy submodules and `PROVIDERS` / `CUSTOM_CONFIG` / `EVAL_MODELS` via PEP 562 `__getattr__` to avoid import cycles and import-time I/O.
- **Internal `FallbackMode.NONE` sentinel**: Accepted in settings/env for backward compatibility and used by benchmarks to skip side effects, but remapped to `FallbackMode.OCR` in `BookProcessor` and rejected on the CLI (`--fallback-mode none`).
- **SSoT metadata schemas**: `BookMetadata` and `ImageMetadata` (`models/schemas.py`) are the single source of truth; prompt JSON schemas derive from `model_json_schema()`, and `filename/builder.py` accepts validated models only.
- **Folder rules & cache provenance**: `config/folder_rules.py` matches rules by deepest path prefix; cache rows store `_prod_provider`, `_prod_model`, `_is_vision_doc`, `_rule_sig`, and `_version_fp` (`PRAGMA user_version = 2`, capped at 5,000 rows per table).
- **Centralized user strings**: Place all CLI, orchestrator, setup, config, and error analysis strings in `src/renai/messages/` (`cli.py`, `config.py`, `errors.py`, `orchestrator.py`, `setup.py`) rather than hardcoding terminal text.
- **Custom exceptions**: Raise subclasses of `RenAIError` (`exceptions.py`); keep `typer.Exit` strictly inside `cli.py` so the processing pipeline remains usable as a library.
- **Async I/O discipline**: Wrap blocking filesystem, hashing, PDF extraction, and subprocess calls with `asyncio.to_thread()` or `asyncio.create_subprocess_exec()`; use `spawn` multiprocessing for OCR preprocessing.

## Security Considerations

- **Root-boundary checks**: Always route moves/copies through `safe_move_file` / `safe_copy_file` (`file_ops/operations.py`), which enforce `ensure_within_root` before dry-run or physical I/O.
- **Symlink & size guards**: `TextExtractor` skips symlinks and caps Office files at 50 MiB; `VisualProcessor` caps vision images at 50 MiB.
- **Secrets & atomic writes**: `ProviderSettings.__repr_args__` redacts `*_api_key` fields; `setup.py` writes `secrets.toml` via `tempfile.mkstemp` with `0o600` permissions; `ensure_secure_dir()` secures app directories. **Validators must never interpolate values into messages** (`raise ValueError(f"... {value}")`): pydantic error text is logged and shown to users, so a secret-bearing input would leak into logs users attach to bug reports (issue #390). `format_config_load_error` scrubs known `input`/`ctx` strings from messages as a backstop, but validators must not put values in messages in the first place.
- **Prompt injection defense**: `neutralise_closing_tags` (`engines/prompts.py`) defuses embedded `</document_content>` and `</initial_metadata>` sequences before prompt wrapping.
- **External executables**: `OCREngine._validate_mutool` resolves and validates the `mutool` executable before spawning `PageRenderer` subprocesses.

## Build and CI

CI workflow (`.github/workflows/ci.yml`) runs on `push` (`main`, `develop`) and `pull_request` (`main`):

- **test**: `uv sync --frozen --group test` -> `uv run pytest tests/ -v --tb=short --cov=src/renai --cov-report=xml --cov-report=term-missing --cov-fail-under=90` (with `mupdf-tools` installed).
- **lint**: `uv sync --frozen --group lint` -> `uv run ruff check src/ tests/ scripts/` + `uv run ruff format --check src/ tests/ scripts/` + `uv run pyright src/renai`.
- **test-macos**: macOS subset (`tests/test_folder_rules.py`, `tests/test_provider_keys_and_config.py`) on `macos-latest`; `test_folder_rules.py` provides the APFS case-folding coverage Ubuntu CI cannot reproduce, and the provider-keys suite is included as a related config suite.
- **build**: `uv build` (verified clean `sdist` allowlist in `pyproject.toml`, wheel install + `renai --help`, bundled `prompts/*.txt` and `config/*.default.toml`).
- **Markdown**: `uvx rumdl@0.2.14 check .` (rules in `.rumdl.toml`; version pinned so CI and local runs agree).

## Pull Request & Commit Guidelines

- Use Conventional Commits (`feat:`, `fix:`, `docs:`, `chore:`) stating **what** changed and **why**.
- Run before committing or opening a PR:

  ```bash
  uv run ruff check src/ tests/ scripts/ && uv run ruff format --check src/ tests/ scripts/ && uv run pyright src/renai && uv run pytest tests/ -v --cov=src/renai --cov-fail-under=90 && uvx rumdl@0.2.14 check .
  ```

- When changing CLI flags, settings, or user-visible behavior, update `README.md`, relevant [`docs/`](docs/index.md) pages, and `CHANGELOG.md`.

<!-- gitnexus:start -->
# GitNexus — Code Intelligence

This project is indexed by GitNexus as **renAI** (2131 symbols, 3726 relationships, 134 execution flows).

> Index stale? Run `node .gitnexus/run.cjs analyze --index-only` from the project root — it auto-selects an available runner. No `.gitnexus/run.cjs` yet? Bootstrap with `npx`, `bunx`, or `pnpm dlx` — e.g. `bunx gitnexus@latest analyze` (npm 11 npx crash; #1939).

## Always Do

- **MUST run impact before editing.** Use `impact({target: "symbolName", direction: "upstream"})` or `node .gitnexus/run.cjs impact "symbolName" --direction upstream --repo .`; report callers, processes, and risk. Never substitute grep for graph analysis.
- **MUST analyze graph changes before committing.** Use `detect_changes({scope: "all"})` (MCP) or `node .gitnexus/run.cjs detect-changes --scope all --repo .` (CLI fallback). `partial: true` or `truncated: true` is not a clean check — a zero means unseen, not unaffected; re-run it. For regression review: `detect_changes({scope: "compare", base_ref: "main"})` or `node .gitnexus/run.cjs detect-changes --scope compare --base-ref "main" --repo .`.
- MUST warn on HIGH/CRITICAL `risk` pre-edit; never use `riskSharedAxes` to waive a HIGH/CRITICAL `risk` warning. Compare File/symbol: MCP File omits axes; Graph-RAG expands File.
- **MUST treat `risk: UNKNOWN` as unresolved, not as low.** An empty caller set is not evidence the symbol is unused — it can also mean the callers are not resolvable by the index (plain-object property access, dynamic dispatch, cross-language calls). `impact` pairs `UNKNOWN` with a `riskNote` saying so. Confirm with a text search before treating the symbol as safe to change or delete; do not proceed on the strength of a zero.
- **MUST use `query({search_query: "concept"})` for concepts/flows, `context({name: "symbolName"})` for a named symbol, or `impact` for blast radius, on read-only callers, dependencies, imports, or execution flow.** Graph first; text search only for empty/`UNKNOWN`/literals.
- For security review, `explain({target: "fileOrSymbol"})` lists taint findings (source→sink flows; needs `analyze --pdg`).

## Never Do

- NEVER edit a function, class, or method before MCP/CLI impact analysis.
- NEVER ignore HIGH or CRITICAL risk warnings from impact analysis, and never read `UNKNOWN` as an all-clear — it means the walk could not answer, which is the one verdict that requires confirming by other means.
- NEVER rename symbols with find-and-replace — use `rename` which understands the call graph.
- NEVER commit before MCP/CLI graph change analysis.

## Resources

| Resource | Use for |
| --- | --- |
| `gitnexus://repo/renAI/context` | Codebase overview, check index freshness |
| `gitnexus://repo/renAI/clusters` | All functional areas |
| `gitnexus://repo/renAI/processes` | All execution flows |
| `gitnexus://repo/renAI/process/{name}` | Step-by-step execution trace |

## CLI

| Task | Read this skill file |
| --- | --- |
| Understand architecture / "How does X work?" | `.claude/skills/gitnexus-exploring/SKILL.md` |
| Blast radius / "What breaks if I change X?" | `.claude/skills/gitnexus-impact-analysis/SKILL.md` |
| Trace bugs / "Why is X failing?" | `.claude/skills/gitnexus-debugging/SKILL.md` |
| Rename / extract / split / refactor | `.claude/skills/gitnexus-refactoring/SKILL.md` |
| Tools, resources, schema reference | `.claude/skills/gitnexus-guide/SKILL.md` |
| Index, status, clean, wiki CLI commands | `.claude/skills/gitnexus-cli/SKILL.md` |

<!-- gitnexus:end -->
