---
hide:
  - navigation
  - toc
---

<!-- rumdl-disable MD033 MD041 -->
<div class="renai-home" markdown>

<section class="renai-hero" markdown>

<p class="renai-hero__eyebrow">v2.6.0 &middot; Python 3.12+ &middot; MIT License</p>

# renAI — AI-Powered Document & Image Organizer

<p class="renai-hero__lead" markdown>
An async-first Python CLI that automatically **renames and organizes digital files** — PDFs, EPUBs, MOBI,
Office documents, plain text, and images — using Large Language Models (LLMs) and Optical Character Recognition (OCR).
</p>

<p class="renai-hero__sub" markdown>
Files from archives, scanners, or cameras often arrive with cryptic names. renAI extracts structured metadata
(`title`, `subtitle`, `author`, `year`, `category`, `language`, and more), validates it against strict Pydantic
schemas, and produces clean, searchable filenames.
</p>

<p class="renai-hero__actions" markdown>
[Get Started](installation.md){ .md-button .md-button--primary }
[CLI Reference](cli-reference.md){ .md-button }
[:fontawesome-brands-github: GitHub](https://github.com/ozgurulukir/renAI){ .md-button }
</p>

</section>
<!-- rumdl-enable MD033 MD041 -->

## Key features

<!-- rumdl-disable-next-line MD033 -->
<div class="grid cards" markdown>

-   :material-file-document-outline:{ .lg .middle } **Multi-format extraction**

    ---

    Reads `.pdf`, `.epub`, `.mobi`, `.docx`, `.pptx`, `.xlsx`, `.txt`, and `.md` — plus images with `--rename-images`.

-   :material-folder-move-outline:{ .lg .middle } **Four operating modes**

    ---

    `rename` in place, `organize` into category folders, `copy` a renamed copy, or `evaluate` without touching files.

-   :material-eye-outline:{ .lg .middle } **Smart fallbacks**

    ---

    Text extraction first, then local Tesseract OCR, a vision LLM, or quarantine — depending on `--fallback-mode`.

-   :material-shield-check-outline:{ .lg .middle } **Safe by default**

    ---

    `--dry-run` previews, `--mode copy` keeps originals, root-bounded file ops, and `renai undo` reverts the last run.

-   :material-database-outline:{ .lg .middle } **SQLite WAL caching**

    ---

    SHA256-keyed text and metadata caches with provenance validation skip already-processed files on re-runs.

-   :material-cloud-outline:{ .lg .middle } **Cloud or local providers**

    ---

    DeepInfra, OpenRouter, OpenAI, `models.dev` catalog providers, and local servers (Ollama, LM Studio, LocalAI).

</div>

## Quickstart

```bash
# 1. Install (Python 3.12+ and uv required)
git clone https://github.com/ozgurulukir/renAI.git
cd renAI
uv sync --all-extras

# 2. Run the interactive setup wizard (provider + API key)
uv run renai init

# 3. Preview non-destructively, then process for real
uv run renai process "/path/to/books" --mode rename --dry-run
uv run renai process "/path/to/books" --mode organize
```

See [Installation](installation.md) for prerequisites (Tesseract, optional `mutool`), and
[Usage](usage.md) for every command and flag.

## What a run looks like

```console
$ renai process ~/Downloads/books --mode organize --dry-run
...
10f3a2b1…  scan001.pdf
  → Title:   The Design of Everyday Things
  → Author:  Don Norman
  → Year:    2013
  → Result:  The Design of Everyday Things -- Don Norman -- (2013).pdf  →  Non-Fiction/
```

<!-- rumdl-disable-next-line MD033 -->
<p class="renai-caption">Illustrative output — actual terminal rendering uses a live Rich UI.</p>

## Default naming patterns

<!-- rumdl-disable-next-line MD033 -->
<div class="renai-patterns" markdown>

| Source | Default pattern |
| :--- | :--- |
| **Documents (text extraction)** | `Title -- Subtitle -- Series #Vol -- 'Edition' -- Author -- (Year).ext` |
| **Documents (vision fallback)** | `Title -- Series #Vol -- Author -- (Year) -- (Language).ext` |
| **Images (`--rename-images`)** | `Description -- [Date] -- (Language).ext` (`[Date]` included with `--exif`) |

</div>

Missing fields are omitted, and lengths are bounded by `max_filename_length` (default 200).

## Explore the documentation

<!-- rumdl-disable MD007 -->
<!-- rumdl-disable-next-line MD033 -->
<div class="grid cards" markdown>

-   :material-rocket-launch-outline:{ .lg .middle } **Getting started**

    ---

    - [Installation](installation.md)
    - [Usage](usage.md)
    - [How-to guides](guides.md)

-   :material-cog-outline:{ .lg .middle } **Reference**

    ---

    - [Configuration](configuration.md)
    - [CLI reference](cli-reference.md)
    - [Caching strategy](CACHING_STRATEGY.md)
    - [File operations API](file-operations-api.md)

-   :material-sitemap-outline:{ .lg .middle } **Concepts**

    ---

    - [Architecture](architecture.md)
    - [Privacy & data retention](PRIVACY.md)
    - [Development insights](insights.md)
    - [FAQ & troubleshooting](faq.md)

</div>
<!-- rumdl-enable MD007 -->

!!! tip "Current release"
    This documentation targets **renAI 2.6.0** (`renai --version`). See the
    [full changelog on GitHub](https://github.com/ozgurulukir/renAI/blob/main/CHANGELOG.md) for release history.

<!-- rumdl-disable-next-line MD033 -->
</div>
