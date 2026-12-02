# renAI Documentation

Welcome to the documentation for **renAI**, the AI-powered document and image organizer.

> Return to the [Main README](../README.md).

## Documentation Map (Diátaxis)

### How-to Guides

Task-oriented recipes for solving specific workflows:

- [How-to Guides](guides.md) - Vision fallback vs. OCR, image renaming, local LLMs (Ollama / LM Studio), head-tail
  sampling, benchmarking, and safe previews.

### Reference

Exact technical specifications and configuration options:

- [CLI Reference](cli-reference.md) - All `renai` commands, options, operating modes, filename patterns, and exit
  codes.
- [Configuration Reference](configuration.md) - Settings precedence, environment variables, `settings.toml`,
  `secrets.toml`, `categories.toml`, `folder_rules.toml`, and `eval_models.toml`.
- [Caching Strategy](CACHING_STRATEGY.md) - SQLite WAL cache keys, provenance validation, invalidation rules, and
  troubleshooting.
- [File Operations API](file-operations-api.md) - Exception contract for `safe_move_file` / `safe_copy_file`, the
  `MissingSourceError` compatibility subclass, and root-boundary guarantees.
- [Privacy & Data Retention](PRIVACY.md) - Data sent to LLM providers, local vs. cloud guidance, and compliance.

### Explanation

Architecture context and technical rationale:

- [Development Insights](insights.md) - Design lessons and architectural decisions discovered during development.

### Project & Community

- [README](../README.md) - Project overview, quickstart installation, and feature highlights.
- [Contributing](../CONTRIBUTING.md) - Development setup, testing, linting (`ruff`, `pyright`, `rumdl`), and PR flow.
- [Security Policy](../SECURITY.md) - Supported versions, vulnerability reporting, and API key handling.
- [Changelog](../CHANGELOG.md) - Release history.
