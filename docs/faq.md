# FAQ & Troubleshooting

## Installation & setup

### `renai` is not found after installing

If you installed with `uv tool install`, make sure `~/.local/bin` (or the uv tools directory) is on your `PATH`.
Inside the repo, always invoke via `uv run renai …`. Verify with `uv run renai --version` (prints
`renAI version 2.6.0`).

### OCR never runs / scanned PDFs end up in `Needs_Scan/`

The OCR fallback needs the `tesseract` binary. Install it (`sudo apt-get install tesseract-ocr` on Debian/Ubuntu,
`brew install tesseract` on macOS) or point `TESSERACT_PATH` at the executable. Check with `tesseract --version`.
For low-quality scans, try `--ocr-enhanced --use-mutool` (requires `mutool` from `mupdf-tools`).

### Where are config files stored?

In your OS app data directory (`platformdirs`): `~/.local/share/renAI` on Linux,
`~/Library/Application Support/renAI` on macOS, `%LOCALAPPDATA%\renAI` on Windows. This holds `settings.toml`,
`secrets.toml`, `categories.toml`, `folder_rules.toml`, `eval_models.toml`, the `cache.db` SQLite cache, and the undo
journal. See [Configuration](configuration.md#configuration-directory-locations).

## Providers & API keys

### Which key is being used?

Precedence for API keys: environment (`<PROVIDER>_API_KEY`) → `secrets.toml` → `settings.toml` `[providers.*]`.
Blank/whitespace-only values count as unset and fall through. See
[Configuration → API keys](configuration.md#api-keys-get_api_key).

### My local server (Ollama/LM Studio) is rejected / asks for a key

`CUSTOM_API_KEY` defaults to the `not-required` sentinel for keyless local servers. If your endpoint requires auth,
set a real `CUSTOM_API_KEY` or `custom_api_key` in `secrets.toml`. Also confirm `CUSTOM_API_BASE_URL` ends with `/v1`
(e.g. `http://localhost:11434/v1`).

### The vision guard aborts my run

With `--fallback-mode vision` or `--rename-images`, renAI validates that the effective vision provider/model is
vision-capable (via the `models.dev` catalog) and exits with code `1` if the model is unconfigured or explicitly
non-vision. Set `--vision-provider`/`--vision-model` (or `RENAI_VISION_PROVIDER`/`RENAI_VISION_MODEL`) to a
vision-capable model. If the catalog cannot be loaded at all, the guard warns instead of aborting.

### Local models produce invalid JSON / retries exhaust

renAI requires structured JSON output. Models under ~7B parameters frequently fail to produce valid JSON reliably.
Prefer a larger local model, or a cloud provider. You can raise `RENAI_LLM_MAX_RETRIES` and check
`RENAI_LOG_LEVEL=DEBUG` output.

## Processing behaviour

### Nothing happens / files are skipped

- Symlinks are skipped during extraction by design.
- Images are skipped unless `--rename-images` is set.
- Office files over 50 MiB are skipped by the size guard.
- Quarantine directories (`Needs_Scan/`, `Scan_Failures/`) are excluded from collection so re-runs do not reprocess
  them.

### A file was not renamed as expected

Run with `--mode evaluate` or `--dry-run` to see the extracted metadata without side effects. Check, in order:

1. `--update-metadata` if you suspect a stale cache row.
2. `folder_rules.toml` templates for that folder — a template renders first; empty renders fall back to the built-in
   pattern.
3. Category lists (`categories.toml`) — editing them invalidates affected cache rows automatically.

### How do I undo a run?

`renai undo` reverts the newest `rename`/`organize` run recorded in `undo_journal.jsonl` (up to 100 runs retained).
`copy` and `--dry-run` runs never touch sources and are not recorded. Destinations that already exist are never
overwritten; conflicts are skipped with a warning.

### Exit code 1 / 130

- `1`: setup/configuration error, rejected flag (e.g. `--fallback-mode none` on the CLI), cancelled confirmation, any
  failed file during `process`, or a failed `undo`.
- `130`: you pressed Ctrl+C during `process` or `evaluate`.

## Caching

### Results look stale after changing settings

Changing text knobs (e.g. `head_ratio`, OCR settings, `--text-length`) fingerprints into the text cache key and the
metadata version fingerprint, so affected rows re-extract automatically. To force a clean slate:
`renai cache --yes`. See [Caching strategy](CACHING_STRATEGY.md).

### Where is the cache? Can I clear just part of it?

The cache is the `cache.db` SQLite (WAL) database in your app data directory (plus legacy file fallbacks).
`renai cache` clears text + metadata caches and OCR debug images; a corrupt `cache.db` is removed and recreated.

## Privacy

### What leaves my machine?

Extracted text (up to `--text-length`, default 10,000 chars) and — in vision mode — sampled page/image payloads are
sent to the configured LLM provider, along with your category list. Folder-rule paths stay local. Use the `custom`
provider with a local server (Ollama, LM Studio, LocalAI) to keep everything on-machine. Details:
[Privacy & data retention](PRIVACY.md).

## Still stuck?

- Re-run with `RENAI_LOG_LEVEL=DEBUG uv run renai process … --dry-run` and read the log lines (they go to stderr;
  secrets are redacted).
- Check `--help` for the exact flag spelling: `uv run renai process --help`.
- Open an issue: <https://github.com/ozgurulukir/renAI/issues>
