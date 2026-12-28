# How-to Guides

Task-focused recipes for common renAI workflows: vision vs. OCR fallbacks, image renaming, local LLMs, token budgeting,
and model evaluation.

> Return to the [README](https://github.com/ozgurulukir/renAI/blob/main/README.md), check the [CLI Reference](cli-reference.md), or browse the
> [Documentation Index](index.md).

## Choosing Between Vision Fallback and OCR

renAI always tries fast, zero-API-cost text extraction first for PDFs and e-books. When extracted text is below
`min_sufficient_text` (default: `100` characters), it triggers your chosen fallback:

| Aspect | Vision Fallback (`--fallback-mode vision`) | OCR Fallback (default / `--fallback-mode ocr`) |
| :--- | :--- | :--- |
| **How it works** | Renders up to `vision_max_pages` (default `3`) as images for a vision LLM | Renders head/tail pages and runs Tesseract locally |
| **Speed** | Fast for cover/title-page layouts | Slower (CPU-bound Tesseract + OpenCV) |
| **Scanned PDFs** | Good on clear covers; may miss dense scans | Optimized with `--ocr-enhanced --use-mutool` |
| **Language support** | Depends on the vision model | Configurable via `RENAI_OCR_LANG` (default `tur+eng`) |
| **API cost** | Image tokens | Text tokens only |

### Run with Vision Fallback

```bash
renai process "/path/to/books" \
  --fallback-mode vision \
  --vision-provider openai \
  --vision-model gpt-4o-mini
```

### Run with Enhanced OCR (for Low-Quality Scans)

```bash
renai process "/path/to/scans" --ocr-enhanced --use-mutool
```

If you prefer not to OCR low-text files automatically, quarantine them for manual inspection:

```bash
# Move insufficient-text PDFs to Needs_Scan/
renai process "/path/to/books" --fallback-mode move

# Move files where OCR also failed to Scan_Failures/
renai process "/path/to/books" --move-scan-failures
```

---

## Renaming Images & Mixed Folders

Use `--rename-images` to analyze image files (`.jpg`, `.png`, `.webp`, `.heic`, etc.) with a vision-capable model. Add
`--exif` to preserve capture dates when EXIF metadata is present.

```bash
# Rename images only (non-images in the folder still use normal text extraction)
renai process "/path/to/photos" --rename-images --exif \
  --vision-provider openai --vision-model gpt-4o-mini

# Mixed folder: vision fallback for scanned PDFs + vision renaming for images
renai process "/path/to/mixed" --fallback-mode vision --rename-images \
  --vision-provider openai --vision-model gpt-4o-mini
```

> In `--mode organize`, renamed images are placed into an `Images/` subfolder at the root directory.

---

## Using Local LLMs (Ollama, LM Studio, LocalAI)

For private or offline processing, point the `custom` provider at any OpenAI-compatible local server.

> **Model requirement:** renAI expects structured JSON output for metadata extraction. Models under ~7B parameters
> frequently produce malformed JSON and require more retries.

1. Start your local server (e.g., Ollama on `http://localhost:11434/v1`).
2. Configure the endpoint and model via environment variables (or `renai init`):

```bash
# Linux / macOS
export CUSTOM_API_BASE_URL="http://localhost:11434/v1"
export CUSTOM_MODEL="llama3.1:8b"
renai process "/path/to/books" --mode copy --provider custom
```

```powershell
# Windows PowerShell
$env:CUSTOM_API_BASE_URL = "http://localhost:11434/v1"
$env:CUSTOM_MODEL = "llama3.1:8b"
renai process "C:\Path\To\Books" --mode copy --provider custom
```

Common local OpenAI-compatible base URLs:

| Server | Default Base URL |
| :--- | :--- |
| Ollama | `http://localhost:11434/v1` |
| LM Studio | `http://localhost:1234/v1` |
| LocalAI | `http://localhost:8080/v1` |
| Text Generation WebUI | `http://localhost:5001/v1` |

See the [Privacy & Data Retention Guide](PRIVACY.md) for compliance and local data handling details.

---

## Controlling Token Usage & Head-Tail Sampling

By default (`--text-extraction head-tail`), renAI reads pages from the start of a document (`head_ratio = 0.7`, i.e., 70%
of `--text-length`) and from the end (`30%`). This captures the title page, copyright page, and back-cover ISBN/colophon
while skipping body chapters.

```bash
# Lower token usage to 5,000 characters for local or budget models
renai process "/path/to/books" --text-length 5000

# Read only the first 5 pages sequentially without tail sampling
renai process "/path/to/books" --text-extraction regular --extraction-pages 5
```

---

## Benchmarking Extractors & Evaluating Models

### Compare PDF Extractors

Compare installed PDF extraction backends (`pymupdf`, `pdfplumber`, `pypdf`, `pypdfium2`) on the first
`benchmark_sample_count` files (default: `3`):

```bash
renai process "/path/to/books" --benchmark
```

### Evaluate LLM Accuracy Across Models

Test every provider/model listed in `eval_models.toml` without modifying files. Results are written to `evaluation.log`
in your OS app data directory:

```bash
# Evaluate all providers defined in eval_models.toml
renai evaluate "/path/to/samples"

# Evaluate only one provider with 8 workers
renai evaluate "/path/to/samples" --provider deepinfra --workers 8
```

---

## Previewing Safely & Reverting Mistakes

1. Simulate first with `--dry-run`:

   ```bash
   renai process "/path/to/books" --mode organize --dry-run
   ```

2. Or test non-destructively with `--mode copy` (keeps original files intact):

   ```bash
   renai process "/path/to/books" --mode copy
   ```

3. If a `rename` or `organize` run produced unexpected results, revert the last run:

   ```bash
   renai undo
   ```
