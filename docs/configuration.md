# Configuration Reference

renAI uses a Zero-Code Defaults configuration system built on `pydantic-settings` and TOML files, allowing zero-config
operation out of the box while supporting layered overrides.

> Return to the [README](https://github.com/ozgurulukir/renAI/blob/main/README.md) or browse the [Documentation Index](index.md).

## Configuration Directory Locations

All user data, cache, logs, and configuration files live in a flat OS-specific directory managed by `platformdirs`:

| OS | Base Config / Data Directory | Cache Directory |
| :--- | :--- | :--- |
| **Linux** | `~/.local/share/renAI` | `~/.local/share/renAI/Cache` |
| **macOS** | `~/Library/Application Support/renAI` | `~/Library/Application Support/renAI/Cache` |
| **Windows** | `%LOCALAPPDATA%\renAI` | `%LOCALAPPDATA%\renAI\Cache` |

Key files inside this directory:

- `settings.toml`: User overrides for `AppSettings` and `[providers.<name>]` tables.
- `secrets.toml`: API keys (`<provider>_api_key`) and `<provider>_model` selections written by `renai init`.
- `categories.toml`: Custom document and image category lists per language (`en`, `tr`).
- `folder_rules.toml`: Per-folder category restrictions and custom filename templates.
- `eval_models.toml`: Provider/model matrix used by `renai evaluate`.
- `*.default.toml`: Reference copies propagated from the package during `renai init`.
- `evaluation.log`: Output log written by `renai evaluate`.
- `ocr_debug/`: Preprocessed images saved when `--debug-ocr` is enabled.

---

## Precedence Hierarchy

### Application Settings (`AppSettings`)

1. **CLI flags** (e.g., `--workers`, `--provider`)
2. **Environment variables** (`RENAI_*` prefix)
3. **User TOML**: `settings.toml` (deep-merged onto `[providers.*]`)
4. **Package defaults**: [`settings.default.toml`](https://github.com/ozgurulukir/renAI/blob/main/src/renai/config/settings.default.toml)

If `settings.toml` contains a syntax or validation error, renAI stops startup and reports the offending file or field
rather than silently running on defaults.

### API Keys (`get_api_key`)

1. **Environment variables**: `<PROVIDER>_API_KEY` (e.g., `DEEPINFRA_API_KEY`, `OPENROUTER_API_KEY`, `OPENAI_API_KEY`,
   `CUSTOM_API_KEY`)
2. **`secrets.toml`**: `<provider>_api_key` (e.g., `deepinfra_api_key`, `groq_api_key`)
3. **`settings.toml`**: `[providers.<name>].api_key`

Whitespace-only key values count as unset at every source, and surrounding whitespace is stripped before use — a
blank higher-precedence value therefore falls through to the next source instead of shadowing a real key.

> **Warning — the `not-required` sentinel:** `CUSTOM_API_KEY` defaults to `not-required` for keyless local servers
> (Ollama, LM Studio, LocalAI). If your custom endpoint requires authentication, you must set `CUSTOM_API_KEY` or
> `custom_api_key` in `secrets.toml` to a real key.

---

## Environment Variables

### General & Unprefixed Provider Variables

| Variable | Description | Default |
| :--- | :--- | :--- |
| `RENAI_LOG_LEVEL` | Logging verbosity (`DEBUG`, `INFO`, `WARNING`, `ERROR`, `CRITICAL`). | `INFO` |
| `TESSERACT_PATH` | Explicit path to the `tesseract` executable (checked before `PATH`). | Auto-detected |
| `DEEPINFRA_API_KEY` | DeepInfra API key. | Unset |
| `OPENROUTER_API_KEY` | OpenRouter API key. | Unset |
| `OPENAI_API_KEY` | OpenAI API key. | Unset |
| `CUSTOM_API_KEY` | Custom provider API key (see sentinel warning above). | `not-required` |
| `CUSTOM_API_BASE_URL` | Base URL for the `custom` provider. | `http://localhost:8000/v1` |
| `CUSTOM_MODEL` | Fallback model name for the `custom` provider. | `llama3` |

### `RENAI_*` Settings Reference

Every `AppSettings` field can be overridden via `RENAI_<FIELD_UPPER>` (source of truth:
[`settings.default.toml`](https://github.com/ozgurulukir/renAI/blob/main/src/renai/config/settings.default.toml)).

#### Provider & Model Selection

| Field | Env Var | Default | Constraints / Notes |
| :--- | :--- | :--- | :--- |
| `provider` | `RENAI_PROVIDER` | `"deepinfra"` | Any key in `[providers.*]` (`deepinfra`, `openrouter`, `openai`, `custom`, or catalog providers added via `renai init`). |
| `model` | `RENAI_MODEL` | `null` | Overrides provider default model. |
| `vision_provider` | `RENAI_VISION_PROVIDER` | `null` | Defaults to `provider` when unset. |
| `vision_model` | `RENAI_VISION_MODEL` | `null` | Must be vision-capable for `--fallback-mode vision` or `--rename-images`. |

#### Extraction & Sampling

| Field | Env Var | Default | Constraints / Notes |
| :--- | :--- | :--- | :--- |
| `workers` | `RENAI_WORKERS` | `4` | `1..32` concurrent async pipeline workers. |
| `extractor` | `RENAI_EXTRACTOR` | `"pymupdf"` | `pymupdf`, `pdfplumber`, `pypdf`, `pypdfium2`. |
| `text_length` | `RENAI_TEXT_LENGTH` | `10000` | `100..100000` target characters sent to LLM. |
| `text_extraction` | `RENAI_TEXT_EXTRACTION` | `"head-tail"` | `head-tail` or `regular` (`mixed` normalizes to `head-tail`). |
| `head_ratio` | `RENAI_HEAD_RATIO` | `0.7` | `0.3..0.9` fraction of budget taken from document head. |
| `extraction_pages` | `RENAI_EXTRACTION_PAGES` | `10` | `>= 1` max pages read per side. |
| `min_sufficient_text` | `RENAI_MIN_SUFFICIENT_TEXT` | `100` | `>= 10` minimum characters before triggering fallback. |
| `max_text_read_size` | `RENAI_MAX_TEXT_READ_SIZE` | `1000000` | `>= 1000` max characters read from `.txt`/`.md` files. |
| `max_filename_length` | `RENAI_MAX_FILENAME_LENGTH` | `200` | `50..255` UTF-8 budget for generated filenames. |
| `recursive` | `RENAI_RECURSIVE` | `true` | Recurse into subdirectories. |
| `show_warnings` | `RENAI_SHOW_WARNINGS` | `true` | Display pre-run confirmation panel for destructive modes. |

#### LLM Policy & Transport

| Field | Env Var | Default | Constraints / Notes |
| :--- | :--- | :--- | :--- |
| `llm_max_tokens` | `RENAI_LLM_MAX_TOKENS` | `1024` | `>= 256` max response tokens. |
| `llm_rpm_limit` | `RENAI_LLM_RPM_LIMIT` | `60` | `>= 0` requests per minute (`0` = unlimited). |
| `llm_temperature` | `RENAI_LLM_TEMPERATURE` | `0.3` | `0.0..2.0` initial extraction temperature. |
| `llm_temperature_retry` | `RENAI_LLM_TEMPERATURE_RETRY` | `0.5` | `0.0..2.0` retry temperature on JSON validation errors. |
| `llm_max_retries` | `RENAI_LLM_MAX_RETRIES` | `2` | `>= 0` JSON-validation retries (`0` = 1 attempt, 0 retries). |
| `refine_metadata` | `RENAI_REFINE_METADATA` | `"auto"` | `auto` (refine only if title/author missing or placeholder), `always`, `never`. |
| `llm_timeout` | `RENAI_LLM_TIMEOUT` | `120.0` | `> 0` HTTP request timeout in seconds. |
| `llm_transport_max_attempts` | `RENAI_LLM_TRANSPORT_MAX_ATTEMPTS` | `5` | `>= 1` transport attempts for 429 / 5xx / connection errors. |
| `llm_backoff_initial` | `RENAI_LLM_BACKOFF_INITIAL` | `2.0` | `> 0` initial exponential backoff delay (seconds). |
| `llm_backoff_max` | `RENAI_LLM_BACKOFF_MAX` | `60.0` | `> 0` maximum backoff delay (seconds). |

#### OCR, Vision, Fallbacks & Tools

| Field | Env Var | Default | Constraints / Notes |
| :--- | :--- | :--- | :--- |
| `fallback_mode` | `RENAI_FALLBACK_MODE` | `"none"` | `none` (internal sentinel remapped to `ocr`), `ocr`, `vision`, `move`. |
| `move_scan_failures` | `RENAI_MOVE_SCAN_FAILURES` | `false` | Move files failing fallback extraction to `Scan_Failures/`. |
| `skip_needs_ocr` | `RENAI_SKIP_NEEDS_OCR` | `false` | Quarantine insufficient-text files to `Needs_Scan/` instead of OCR. |
| `ocr_enhanced` | `RENAI_OCR_ENHANCED` | `false` | Enable OpenCV preprocessing and `ocr_enhanced_dpi`. |
| `ocr_workers` | `RENAI_OCR_WORKERS` | `4` | `1..32` CPU process pool size for OCR. |
| `ocr_dpi` | `RENAI_OCR_DPI` | `150` | `>= 72` render DPI for standard OCR. |
| `ocr_enhanced_dpi` | `RENAI_OCR_ENHANCED_DPI` | `300` | `>= 72` render DPI for enhanced OCR. |
| `ocr_head_pages` | `RENAI_OCR_HEAD_PAGES` | `5` | `1..50` first pages sampled during OCR. |
| `ocr_tail_pages` | `RENAI_OCR_TAIL_PAGES` | `3` | `1..50` last pages sampled during OCR. |
| `ocr_psm` | `RENAI_OCR_PSM` | `3` | `0..13` Tesseract page segmentation mode. |
| `ocr_lang` | `RENAI_OCR_LANG` | `"tur+eng"` | Tesseract language string. |
| `debug_ocr` | `RENAI_DEBUG_OCR` | `false` | Save OCR debug images to `ocr_debug/`. |
| `use_mutool` | `RENAI_USE_MUTOOL` | `false` | Use `mutool` to render PDF pages for OCR. |
| `mutool_path` | `RENAI_MUTOOL_PATH` | `"mutool"` | Path to `mutool` binary. |
| `subprocess_timeout` | `RENAI_SUBPROCESS_TIMEOUT` | `60` | `>= 1` timeout (seconds) for external tools. |
| `rename_images` | `RENAI_RENAME_IMAGES` | `false` | Rename image files using vision LLM. |
| `exif` | `RENAI_EXIF` | `false` | Include EXIF date in image filenames. |
| `vision_image_max_size` | `RENAI_VISION_IMAGE_MAX_SIZE` | `1024` | `>= 512` max pixel edge for vision images. |
| `vision_image_quality` | `RENAI_VISION_IMAGE_QUALITY` | `85` | `1..100` JPEG quality for vision payloads. |
| `vision_dpi` | `RENAI_VISION_DPI` | `150` | `>= 72` render DPI for PDF vision sampling. |
| `vision_max_pages` | `RENAI_VISION_MAX_PAGES` | `3` | `1..10` max PDF pages sampled for vision mode. |
| `benchmark_sample_count` | `RENAI_BENCHMARK_SAMPLE_COUNT` | `3` | `>= 1` sample size for `--benchmark`. |

---

## Custom Providers (`settings.toml`)

Built-in provider tables (`deepinfra`, `openrouter`, `openai`) are defined in `settings.default.toml`. You can add new
providers or override endpoints in `settings.toml`:

```toml
[providers.groq]
base_url = "https://api.groq.com/openai/v1"
default_model = "llama-3.3-70b-versatile"
```

Store the corresponding key in `secrets.toml` (`groq_api_key = "..."`) or `GROQ_API_KEY` in your environment.

---

## Custom Categories (`categories.toml`)

Create `categories.toml` in your user config directory to replace the built-in category lists (first-found-wins:
`categories.toml` -> `categories.default.toml` -> package defaults). Both `categories` (documents) and
`image_categories` (for `--rename-images`) are supported per language (`en`, `tr`):

```toml
[en]
categories = ["Article", "Fiction", "Textbook", "Manual", "Research", "Other"]
image_categories = ["Photo", "Screenshot", "Diagram", "Document", "Other"]

[tr]
categories = ["Makale", "Kurgu", "Ders Kitabı", "Kılavuz", "Araştırma", "Diğer"]
image_categories = ["Fotoğraf", "Screenshot", "Diyagram", "Belge", "Diğer"]
```

Editing the global category list updates `global_categories_signature`, automatically invalidating stale metadata cache
rows so files are reclassified under the new categories.

---

## Folder Rules (`folder_rules.toml`)

Create `folder_rules.toml` in your user config directory (template:
[`folder_rules.default.toml`](https://github.com/ozgurulukir/renAI/blob/main/src/renai/config/folder_rules.default.toml)) to customize categories and filename
templates per folder.

- **Prefix matching**: Subfolders inherit the rule; when multiple rules match, the deepest path wins. Matching is
  case-insensitive on Windows and macOS, and exact on Linux.
- **Layered loading**: First existing file wins (`folder_rules.toml` -> `folder_rules.default.toml` -> package default).
  An existing user file with no valid rules disables packaged defaults.

### Rule Keys

| Key | Description |
| :--- | :--- |
| `path` | **(Required)** Target folder prefix (`~` is expanded). |
| `categories` | Replaces the global document category list (flat list or `[rules.categories]` table with `tr`/`en`). |
| `image_categories` | Replaces the global image category list (flat list or `[rules.image_categories]`). |
| `doc_template` | Filename template for text-extracted documents. |
| `vision_template` | Filename template for vision-fallback documents. |
| `image_template` | Filename template for image files. |

### Template Tokens & Behavior

Supported tokens: `{title}`, `{subtitle}`, `{edition}`, `{author}`, `{year}`, `{series}`, `{volume}`, `{publisher}`,
`{isbn}`, `{doi}`, `{translator}`, `{page_count}`, `{description}`, `{visual_context}`, `{exif_date}`, plus
composites `{language}` (`tr`/`en`), `{category}`, and `{series_volume}` (`Series #3` or `Vol. 3`).

- Empty fields collapse cleanly (`()`, `[]`, and repeated ` -- ` separators are stripped).
- Do not include a file extension in templates; the original extension is appended automatically.
- Only simple `{name}` tokens are accepted (format specs, conversions, or unknown tokens cause that template to be
  ignored with a warning while keeping the rule's categories).
- If a template renders empty, renAI falls back to the built-in pattern.
- Changing a rule's categories updates `rule_cache_signature` and invalidates stale metadata cache entries for that
  folder automatically.

```toml
[[rules]]
path = "~/Documents/Academic"
categories = ["Thesis", "Article", "Research"]
doc_template = "{author} -- {title} -- ({year})"

[[rules]]
path = "/data/archive/comics"
vision_template = "{title} -- {series_volume} -- ({year})"
[rules.categories]
en = ["Comic"]
tr = ["Çizgi Roman"]

[[rules]]
path = "~/Pictures/Screenshots"
image_categories = ["Screenshot"]
image_template = "{description} -- ({language})"
```

---

## Evaluation Models (`eval_models.toml`)

Define the provider/model matrix tested by `renai evaluate` (first-found-wins: `eval_models.toml` ->
`eval_models.default.toml` -> package defaults):

```toml
[deepinfra]
models = ["meta-llama/Llama-3.3-70B-Instruct", "meta-llama/Meta-Llama-3.1-405B-Instruct"]

[openai]
models = ["gpt-4o-mini", "gpt-4o"]
```
