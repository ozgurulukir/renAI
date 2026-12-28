# Architecture

renAI is a Python 3.12+ async CLI (Typer) with a strict layered pipeline. This page describes how a file travels from
the command line to a renamed, organized destination.

## Pipeline at a glance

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

Entry point: `renai.cli:app` (the `renai` console script). The orchestrator sets up engines once, collects files
(excluding quarantine directories by resolved path), and runs per-file processing concurrently under a semaphore
(`--workers`, 1–32).

## Extraction chain

1. **Format routing** (`processors/text_extractor.py`): PDFs go to the configured extractor backend; EPUB/MOBI/Office/
   plain-text go through MarkItDown or plain reads. Symlinks are skipped; Office files are capped at 50 MiB.
2. **PDF backends** (`extractors/pdf_extractors.py`): `pymupdf` (default), `pdfplumber`, `pypdf`, `pypdfium2`
   (`--extractor`). `--benchmark` compares installed backends on a sample.
3. **Head–tail sampling**: by default renAI reads the start and end of a document (`head_ratio = 0.7` of
   `--text-length`, `--text-extraction head-tail`) to capture titles, copyright pages, and ISBNs while skipping body
   text. `regular` reads sequentially.
4. **Sufficiency check**: text below `min_sufficient_text` (default 100 chars) triggers the configured
   `--fallback-mode`:
   - `ocr` (default behavior — settings sentinel `none` is remapped to OCR): Tesseract via `engines/ocr.py`, with
     optional OpenCV preprocessing (`--ocr-enhanced`) and page rendering via the `PageRenderer` seam
     (`engines/render.py`: `mutool` or PyMuPDF).
   - `vision`: sampled page images (`processors/visual.py`, up to `--vision-max-pages`, default 3) go to a vision LLM.
   - `move`: insufficient-text files are quarantined to `Needs_Scan/`; `--move-scan-failures` additionally moves
     fallback failures to `Scan_Failures/`.

## Metadata extraction & validation

`LLMEngine` (`engines/llm.py`, with transport in `llm_transport.py`, prompts in `prompts.py`, JSON repair in
`json_repair.py`, and schema validation in `metadata_validator.py`) performs a two-pass extraction:

1. Initial structured extraction into the Pydantic schemas — `BookMetadata` for documents, `ImageMetadata` for images
   (`models/schemas.py` is the single source of truth; prompt JSON schemas derive from `model_json_schema()`).
2. A context-free "Senior Editor" refinement pass when title/author need it (`refine_metadata = "auto"` by default).

Embedded `</document_content>` / `</initial_metadata>` sequences are neutralised before prompt wrapping (prompt
injection defense). Invalid JSON is repaired and retried with the retry temperature before failing.

## Caching

Two SHA256-keyed caches live in a SQLite WAL database (`cache.db`), written by `cache/manager.py` and mediated by
`cache/middleware.py` (single-flight request deduplication):

- **Text cache** — extracted text per file, keyed by content hash, fallback mode, and a settings fingerprint
  (extraction length, head ratio, extractor, OCR knobs, quarantine flags, …).
- **Metadata cache** — LLM-produced metadata, with provenance validation: the producing provider/model
  (`_prod_provider` / `_prod_model`), vision flag (`_is_vision_doc`), category-universe signature (`_rule_sig`), and a
  version fingerprint over the app version, prompt templates, and schema JSON. Rows are capped at 5,000 per table.

See [Caching strategy](CACHING_STRATEGY.md) for key grammar and invalidation rules. `renai cache --yes` clears both.

## Filename building & file operations

`filename/builder.py` renders validated metadata into filenames — built-in patterns by default, or per-folder
`folder_rules.toml` templates (`{title}`, `{author}`, `{year}`, `{series_volume}`, …). Empty fields collapse cleanly
and the total length is bounded by `max_filename_length`.

All moves/copies go through `safe_move_file` / `safe_copy_file` (`file_ops/operations.py`), which enforce
root-boundary checks (`ensure_within_root`) before any I/O — including in dry-run mode — resolve collisions without
overwriting, and record undo entries (`undo_journal.jsonl`). `renai undo` replays the newest run's journal in
reverse. See the [File operations API](file-operations-api.md) for the exception contract
(`MissingSourceError`, `FileOperationError`).

## Configuration seams

- Settings flow through one population path: `ProcessingConfig.from_app_settings` in `models/schemas.py` translates
  `AppSettings` + CLI overrides into the frozen `ProcessingConfig` the pipeline consumes.
- Engines receive construction-time knobs (`LLMCallPolicy`, OCR settings, renderer) injected by `setup_engines()` —
  they never read global settings at call time.
- Per-folder rules (`config/folder_rules.py`) match by deepest path prefix and feed both category selection
  (`categories.toml`, per-language `en`/`tr`) and filename templates; rule changes update cache signatures so stale
  rows are re-extracted automatically.

For layering and every knob, see [Configuration](configuration.md). For design rationale, see
[Development insights](insights.md) and [Privacy](PRIVACY.md).
