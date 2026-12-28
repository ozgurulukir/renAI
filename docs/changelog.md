# Changelog

Release history is maintained in the repository's `CHANGELOG.md`, following
[Keep a Changelog](https://keepachangelog.com/) and [Semantic Versioning](https://semver.org/).

- **Full changelog:** <https://github.com/ozgurulukir/renAI/blob/main/CHANGELOG.md>
- **Current release:** 2.6.0 (`renai --version` prints `renAI version 2.6.0`)
- **Releases & downloads:** <https://github.com/ozgurulukir/renAI/releases>

## Recent highlights (2.6.0)

- Cache subsystem deep interface (`Cache(cache_root)`: `read_text`, `write_text`, `read_metadata`, `write_metadata`,
  `clear`) over the SQLite WAL store with legacy fallback and corruption reset (#310).
- `LLMEngine` decomposition into transport, prompts, JSON repair, and metadata validation seams (#311).
- Orchestrator decomposition: terminal UI, benchmark mode, and per-run buffered evaluation log (#309).
- `undo-last` hidden from `--help` (remains a working alias for `undo`).
- `MissingSourceError` compatibility subclass for file-operation helpers.

See the linked changelog for the complete, versioned history including the `[Unreleased]` section.
