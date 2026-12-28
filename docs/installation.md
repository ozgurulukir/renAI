# Installation

## Prerequisites

| Requirement | Notes |
| :--- | :--- |
| **Python 3.12+** | `renai` requires `>=3.12` (see `pyproject.toml`). |
| **[uv](https://docs.astral.sh/uv/)** | Recommended package manager; `uv.lock` is authoritative. |
| **Tesseract OCR** | Required for the OCR fallback on scanned PDFs. |
| **mutool (optional)** | Part of [MuPDF](https://mupdf.com/releases/index.html) (`mupdf-tools` on Debian/Ubuntu) for high-quality PDF page rendering. |

### Installing Tesseract

```bash
# Ubuntu / Debian
sudo apt-get install tesseract-ocr

# macOS
brew install tesseract
```

On Windows, use the
[UB-Mannheim Tesseract builds](https://github.com/UB-Mannheim/tesseract/wiki/Tesseract-at-UB-Mannheim), or set the
`TESSERACT_PATH` environment variable to the executable.

## Install from source

```bash
git clone https://github.com/ozgurulukir/renAI.git
cd renAI
uv sync --all-extras
```

`--all-extras` also installs the optional PDF backends (`pdf-extra`: `pdfplumber`, `pypdf`, `pypdfium2`).

To run `renai` globally from any directory (editable install with optional PDF extractors):

```bash
uv tool install -e ".[pdf-extra]"
```

## Configure

Run the interactive setup wizard to choose a provider, validate your API key, and generate config files in your OS
app data directory (`~/.local/share/renAI` on Linux, `~/Library/Application Support/renAI` on macOS,
`%LOCALAPPDATA%\renAI` on Windows):

```bash
uv run renai init
```

Alternatively, configure via environment variables alone — see
[Configuration](configuration.md#api-keys-get_api_key) for the precedence rules.

## Verify the install

```bash
uv run renai --version   # renAI version 2.6.0
uv run renai --help
uv run renai providers   # lists configured providers and default models
```

## First run (safe previews)

```bash
# Preview what would happen — no files are renamed, moved, or quarantined
uv run renai process "/path/to/books" --mode rename --dry-run

# Or keep originals intact and write renamed copies
uv run renai process "/path/to/books" --mode copy
```

Then rename in place or organize into category subfolders:

```bash
uv run renai process "/path/to/books" --mode rename
uv run renai process "/path/to/books" --mode organize
```

!!! warning "Back up before destructive runs"
    `rename` and `organize` modify filenames and locations. Test first with `--dry-run` or `--mode copy`.
    `renai undo` reverts the newest recorded run (up to 100 runs retained).

## Documentation-site dependencies (contributors)

The documentation site (this site) uses MkDocs Material, declared as the `docs` dependency group in `pyproject.toml`:

```bash
uv sync --group docs
uv run --only-group docs mkdocs serve   # preview locally
uv run --only-group docs mkdocs build --strict
```
