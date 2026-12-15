# Contributing to renAI

Thank you for your interest in contributing to renAI! We welcome all contributions, from bug reports and documentation updates to new features and architectural improvements.

## 🛠️ Development Environment

This project uses [Astral uv](https://docs.astral.sh/uv/) for dependency management and project orchestration.

1. **Clone the repository:**

    ```bash
    git clone https://github.com/ozgurulukir/renAI.git
    cd renAI
    ```

2. **Synchronize dependencies:**

    ```bash
    uv sync --all-extras
    ```

3. **Activate the virtual environment:**

    ```bash
    # Windows
    .venv\Scripts\activate
    # macOS/Linux
    source .venv/bin/activate
    ```

## 🧪 Running Tests

We value stability. Please ensure all tests pass before submitting a pull request. Note that `mutool` render tests require `mupdf-tools` (or MuPDF's `mutool` binary on `PATH`).

```bash
uv run pytest tests/ -v
```

To run tests with coverage (CI enforces `--cov-fail-under=90`):

```bash
uv run pytest tests/ -v --tb=short --cov=src/renai --cov-report=term-missing --cov-fail-under=90
```

## 🧹 Code & Docs Quality

We use `ruff` for Python linting/formatting, `pyright` for type checking, and `rumdl` (configured in `.rumdl.toml`) for Markdown linting.

```bash
# Linting & Formatting (matching CI)
uv run ruff check src/ tests/ scripts/
uv run ruff format --check src/ tests/ scripts/

# Type Checking
uv run pyright src/renai

# Markdown Linting (pinned version, matching CI)
uvx rumdl@0.2.14 check .
```

## 🚀 Pull Request Process

1. **Create a branch** for your feature or bugfix: `git checkout -b feature/your-feature-name`.
2. **Commit your changes** following clear, descriptive messages.
3. **Push to your fork** and submit a Pull Request.
4. **Ensure CI passes**. Our GitHub Actions will automatically run tests and linting.

## 📝 Documentation

If you add a new feature, please update:

- `README.md` for user-facing changes.
- `docs/` pages for detailed reference material, linked from `docs/index.md`.
- `CHANGELOG.md` following the [Keep a Changelog](https://keepachangelog.com/) format.

---

> "Good code is a love letter to your future self. Clarity and kindness come before cleverness."
