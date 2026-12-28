# Usage

Every command and flag below is taken from the real `--help` output of renAI 2.6.0
(`renai --help`, `renai process --help`, etc.). For the exhaustive option tables with defaults, see the
[CLI Reference](cli-reference.md); for settings precedence see [Configuration](configuration.md).

## Commands at a glance

| Command | Purpose |
| :--- | :--- |
| `renai process [DIRECTORY]` | Process files in a directory (default: `.`). |
| `renai evaluate [DIRECTORY]` | Evaluate multiple models and providers on sample files. |
| `renai providers` | List available LLM providers. |
| `renai cache [--yes \| -y]` | Clear the cache directory. |
| `renai init` | Initialize the renAI setup wizard. |
| `renai undo` | Undo operations from the most recent renaming or organizing run. |

Global options: `--version` / `-v` (show version and exit), `--help`.

## `renai process`

```bash
renai process [DIRECTORY] [OPTIONS]
```

Processes supported files in `DIRECTORY` (defaults to `.`). Supported documents: `.pdf`, `.epub`, `.mobi`, `.docx`,
`.pptx`, `.xlsx`, `.txt`, `.md`; images (`.jpg`, `.jpeg`, `.png`, `.gif`, `.bmp`, `.webp`, `.tiff`, `.tif`, `.heic`,
`.heif`) when `--rename-images` is enabled. Symlinks are skipped during extraction.

### Operating modes (`--mode` / `-m`)

| Mode | Behavior | Destructive? | Undo recorded? |
| :--- | :---: | :---: | :---: |
| `rename` (default) | Renames files in place inside their current directory. | Yes | Yes |
| `organize` | Renames and moves files into root-level category folders (images go into `Images/`). | Yes | Yes |
| `copy` | Writes a renamed copy next to the original; the source file is kept. | No | No |
| `evaluate` | Extracts metadata without moving, renaming, or quarantining files. | No | No |

### Key options

| Option | Values / notes |
| :--- | :--- |
| `--provider`, `-p` | LLM provider (`deepinfra`, `openrouter`, `openai`, `custom`, …). |
| `--model` | Specific model name override. |
| `--workers`, `-w` | Concurrency level, `1..32`. |
| `--dry-run` | Simulate without renaming or moving files. |
| `--recursive` / `--no-recursive` | Process subdirectories (default: recursive). |
| `--update-metadata` | Ignore cache and force fresh LLM extraction. |
| `--fallback-mode` | `ocr`, `vision`, or `move` when text extraction is insufficient (`none` is internal-only and rejected on the CLI). |
| `--move-scan-failures` | Move failed files to `Scan_Failures/`. |
| `--extractor` | PDF extractor: `pymupdf`, `pdfplumber`, `pypdf`, `pypdfium2`. |
| `--text-length` | Max characters sent to the LLM. |
| `--text-extraction` | `head-tail` or `regular`. |
| `--extraction-pages` | Pages for text extraction. |
| `--ocr-enhanced` / `--no-ocr-enhanced` | Advanced OCR preprocessing. |
| `--debug-ocr` | Save OCR debug images. |
| `--use-mutool` / `--no-mutool`, `--mutool-path` | Use `mutool` for PDF page rendering. |
| `--rename-images` | Enable vision-based image renaming. |
| `--exif` | Use EXIF date in image filenames. |
| `--benchmark` | Benchmark PDF extractors on a sample of files. |
| `--vision-max-pages` | Max pages sampled for vision PDF extraction. |
| `--vision-provider`, `--vision-model` | Provider/model for vision operations. |

### Examples

```bash
# Safe preview
renai process "/path/to/books" --mode rename --dry-run

# Organize into category folders
renai process "/path/to/books" --mode organize

# Scanned PDFs via vision, images via vision
renai process "/path/to/mixed" --fallback-mode vision --rename-images \
  --vision-provider openai --vision-model gpt-4o-mini

# Scanned PDFs via enhanced OCR
renai process "/path/to/scans" --ocr-enhanced --use-mutool

# Quarantine insufficient-text files instead of OCR
renai process "/path/to/books" --fallback-mode move
```

## `renai evaluate`

```bash
renai evaluate [DIRECTORY] [--provider PROVIDER] [--workers N]
```

Runs competitive metadata extraction across the models listed in `eval_models.toml` without modifying files. Results
are written to `evaluation.log` in the app data directory.

```bash
renai evaluate "/path/to/samples"
renai evaluate "/path/to/samples" --provider deepinfra --workers 8
```

## `renai providers`

```bash
renai providers
```

Prints a table of registered providers and their default models.

## `renai cache`

```bash
renai cache            # asks for confirmation on interactive terminals
renai cache --yes      # skip the prompt (-y)
```

Clears cached text, metadata, and OCR debug files (and resets a corrupt `cache.db`).

## `renai init`

```bash
renai init
```

Launches the interactive setup wizard: copies `*.default.toml` reference files into the user config directory, prompts
for providers/API keys/models, checks for `tesseract` and `mutool`, and saves `settings.toml` and `secrets.toml`
(`secrets.toml` is written with `0o600` permissions).

## `renai undo`

```bash
renai undo
```

Reverts file moves and renames from the newest run recorded in `undo_journal.jsonl` (up to the most recent 100 runs
are retained). `copy` and `--dry-run` runs are not recorded. A hidden `undo-last` alias exists for backward
compatibility. Existing destination files are never overwritten; conflicts are skipped with a warning.

## Exit codes

| Code | Meaning |
| :---: | :--- |
| `0` | Success. |
| `1` | Setup/configuration error, rejected flag, cancelled confirmation, any failed file in `process`, or failed revert in `undo`. |
| `130` | Interrupted with Ctrl+C (`process` / `evaluate`). |

## Workflows

- **Vision vs. OCR, local LLMs, token tuning, benchmarking:** see [How-to guides](guides.md).
- **Custom categories and per-folder templates:** see [Configuration → Folder rules](configuration.md#folder-rules-folder_rulestoml).
- **Troubleshooting:** see [FAQ & troubleshooting](faq.md).
