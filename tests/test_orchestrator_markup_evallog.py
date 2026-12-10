"""Issue #254: Rich markup safety for dynamic strings; evaluation log robustness."""

import json
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from rich.console import Console
from rich.progress import Progress
from rich.text import Text

import renai.processors.orchestrator as orch
from renai.models import ProcessingResult
from renai.models.schemas import FallbackMode, ProcessingConfig
from renai.processors.evaluation_log import EvaluationLog
from renai.processors.orchestrator import RunContext
from renai.processors.terminal_ui import print_evaluation_summary, print_final_summary

# ---------------------------------------------------------------------------
# Markup safety: dynamic strings must render verbatim, never raise MarkupError
# ---------------------------------------------------------------------------


def test_status_display_filename_with_brackets_verbatim():
    """A file name like '[draft] report.pdf' must not lose its bracketed part."""
    display = orch.StatusDisplay(Progress())

    display.update("[draft] report.pdf")
    display.update(
        ProcessingResult(success=False, name="[draft] report.pdf", original_name="report.pdf")
    )

    console = Console(record=True, width=200)
    console.print(display)  # must not raise MarkupError
    exported = console.export_text()
    assert "[draft] report.pdf" in exported


def test_status_markup_lookalike_name_does_not_abort():
    """A markup-lookalike name must render verbatim, not raise MarkupError."""
    display = orch.StatusDisplay(Progress())
    display.update(
        ProcessingResult(
            success=False,
            name="[/oops] report.pdf",
            original_name="report.pdf",
        )
    )

    console = Console(record=True, width=200)
    console.print(display)
    assert "[/oops] report.pdf" in console.export_text()


def test_dry_run_summary_error_with_markup_is_safe(tmp_path):
    """The dry-run table must survive markup-lookalike errors and names."""
    results = [
        ProcessingResult(
            success=False,
            file_path=tmp_path / "[weird] name.pdf",
            name="target.pdf",
            original_name="[weird] name.pdf",
            category="[/oops] Books",
            error="[/oops] extraction failed",
        )
    ]

    with patch.object(orch, "console", Console(record=True, width=200)) as patched:
        print_final_summary(results, is_dry_run=True, console=patched)
        exported = patched.export_text()

    assert "[/oops] extraction failed" in exported
    assert "[weird] name.pdf" in exported


def test_evaluation_summary_dynamic_strings_are_safe():
    """Evaluation comparison tables render LLM-derived text and errors verbatim."""
    all_results = {
        "prov/model-1": [
            ProcessingResult(
                success=False,
                file_path=Path("[draft] book.pdf"),
                name="book.pdf",
                original_name="book.pdf",
                error="[/oops] boom",
            )
        ]
    }

    with patch.object(orch, "console", Console(record=True, width=200)) as patched:
        print_evaluation_summary(all_results, console=patched)
        exported = patched.export_text()

    assert "[draft] book.pdf" in exported
    assert "Error: [/oops] boom" in exported


def test_status_display_activities_are_plain_text_renderables():
    """Activities are stored as Text renderables, not markup strings."""
    display = orch.StatusDisplay(Progress())
    display.update(ProcessingResult(success=True, name="a.pdf", original_name="a.pdf"))

    assert len(display.activities) == 1
    assert isinstance(display.activities[0], Text)
    assert "SUCCESS" in display.activities[0].plain


# ---------------------------------------------------------------------------
# Evaluation log: per-run buffer, finally flush, failures, producing model
# ---------------------------------------------------------------------------


@pytest.mark.asyncio
async def test_log_evaluation_result_includes_error_field(tmp_path):
    """Entries carry an error field; failures can be logged with metadata=None."""
    log = EvaluationLog(log_file=tmp_path / "eval.jsonl")

    await log.log(Path("a.pdf"), "prov", "model-1", {"title": "A"})
    await log.log(Path("b.pdf"), "prov", "model-1", None, error="[/oops] boom")
    await log.flush()

    lines = [json.loads(line) for line in log.log_file.read_text(encoding="utf-8").splitlines()]
    assert lines[0]["metadata"] == {"title": "A"}
    assert lines[0]["error"] is None
    assert lines[1]["metadata"] is None
    assert lines[1]["error"] == "[/oops] boom"
    # Buffer is empty after a successful flush.
    assert log.buffer == []


@pytest.mark.asyncio
async def test_run_pipeline_flushes_fresh_log_in_finally():
    """Each run gets its own log, flushed in finally even on an interrupt."""
    processor = MagicMock()
    engine = MagicMock()
    engine.aclose = AsyncMock()
    processor.llm_engine = engine
    processor.visual_processor.llm_engine = None
    processor.setup_move_folders = AsyncMock()
    eval_log = MagicMock()
    eval_log.flush = AsyncMock()

    with (
        patch.object(orch, "EvaluationLog", return_value=eval_log),
        patch.object(
            orch,
            "setup_engines",
            new_callable=AsyncMock,
            return_value=RunContext(MagicMock(), engine, processor),
        ),
        patch.object(orch, "collect_files", side_effect=KeyboardInterrupt),
        patch.object(orch, "console"),
        pytest.raises(KeyboardInterrupt),
    ):
        await orch.run_pipeline(Path("docs"), provider="openai")

    # A fresh log is constructed per run, so no stale buffer can leak, and its
    # flush still ran in the finally block despite the interrupt.
    eval_log.flush.assert_awaited_once()


@pytest.mark.asyncio
async def test_eval_log_records_failures_and_producing_model():
    """Failures are logged with an error; vision-produced entries use the vision model."""
    f1 = Path("a.pdf")
    f2 = Path("b.pdf")
    processor = MagicMock()
    processor.process_file = AsyncMock(
        side_effect=[
            ProcessingResult(
                success=True,
                file_path=f1,
                name="a.pdf",
                original_name="a.pdf",
                metadata={"title": "A"},
                used_vision=True,
            ),
            ProcessingResult(
                success=False,
                file_path=f2,
                name="b.pdf",
                original_name="b.pdf",
                error="Extraction failed",
            ),
        ]
    )
    processor.vision_provider = "vision-prov"
    processor.vision_model = "vision-model"
    config = ProcessingConfig(mode="evaluate", workers=1, fallback_mode=FallbackMode.OCR)

    with (
        patch.object(orch, "Live") as mock_live,
        patch.object(EvaluationLog, "log", new_callable=AsyncMock) as mock_log,
    ):
        results = await orch._execute_processing_loop(
            processor, [f1, f2], "text-prov", "text-model", config
        )

    assert len(results) == 2
    mock_live.assert_called_once()
    assert mock_log.await_count == 2

    success_call = mock_log.await_args_list[0]
    # Vision produced this metadata: the vision engine must be recorded.
    assert success_call.args[1] == "vision-prov"
    assert success_call.args[2] == "vision-model"
    assert success_call.args[3] == {"title": "A"}
    assert success_call.kwargs.get("error") is None

    failure_call = mock_log.await_args_list[1]
    # Text engine handled this file; the failure is logged with its error.
    assert failure_call.args[1] == "text-prov"
    assert failure_call.args[2] == "text-model"
    assert failure_call.args[3] is None
    assert failure_call.kwargs.get("error") == "Extraction failed"


@pytest.mark.asyncio
async def test_log_evaluation_result_shim_writes_immediately(tmp_path):
    """The deprecated module helper warns and still writes without a later flush."""
    target = tmp_path / "legacy_eval.jsonl"
    with patch("renai.processors.evaluation_log.EVAL_LOG_FILE", target):
        with pytest.warns(DeprecationWarning):
            await orch.log_evaluation_result(Path("a.pdf"), "prov", "model", {"title": "A"})

    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    assert json.loads(lines[0])["file"] == "a.pdf"


@pytest.mark.asyncio
async def test_log_evaluation_result_emits_deprecation_warning(tmp_path):
    """The shim emits DeprecationWarning but the row is still written immediately."""
    target = tmp_path / "legacy_eval.jsonl"
    with patch("renai.processors.evaluation_log.EVAL_LOG_FILE", target):
        with pytest.warns(DeprecationWarning, match="deprecated"):
            await orch.log_evaluation_result(Path("a.pdf"), "prov", "model", {"title": "A"})

    lines = target.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 1
    row = json.loads(lines[0])
    assert row["file"] == "a.pdf"
    assert row["provider"] == "prov"
    assert row["model"] == "model"
    assert row["metadata"] == {"title": "A"}
    assert row["error"] is None


@pytest.mark.asyncio
async def test_flush_writes_batch_as_single_payload(tmp_path, monkeypatch):
    """A flushed batch lands as one payload: N rows in buffer order, all valid JSON."""
    log = EvaluationLog(log_file=tmp_path / "eval.jsonl")
    for i in range(3):
        error = "boom" if i == 0 else None
        await log.log(Path(f"f{i}.pdf"), "prov", f"model-{i}", {"title": f"T{i}"}, error=error)

    writes: list[str] = []
    real_open = Path.open

    def spy_open(self, *args, **kwargs):
        handle = real_open(self, *args, **kwargs)
        real_write = handle.write

        def spy_write(data: str) -> int:
            writes.append(data)
            return real_write(data)

        handle.write = spy_write
        return handle

    monkeypatch.setattr(Path, "open", spy_open)
    await log.flush()

    # The batch must land in exactly one f.write call (issue #334): the bytes
    # are identical to per-row writes, but one syscall cannot interleave with
    # another process's append on a local filesystem.
    assert len(writes) == 1
    assert writes[0].count("\n") == 3

    lines = log.log_file.read_text(encoding="utf-8").splitlines()
    assert len(lines) == 3
    rows = [json.loads(line) for line in lines]
    assert [row["file"] for row in rows] == ["f0.pdf", "f1.pdf", "f2.pdf"]
    assert [row["model"] for row in rows] == ["model-0", "model-1", "model-2"]
    assert [row["metadata"] for row in rows] == [{"title": "T0"}, {"title": "T1"}, {"title": "T2"}]
    assert [row["error"] for row in rows] == ["boom", None, None]
