import asyncio
import json
import logging
from contextlib import nullcontext
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from rich.console import Console
from rich.table import Table

from renai.models import ProcessingResult
from renai.models.schemas import ProcessingConfig
from renai.processors.benchmark import run_benchmark_mode
from renai.processors.evaluation_log import EVAL_LOG_BATCH_SIZE, EvaluationLog
from renai.processors.orchestrator import (
    RunContext,
    console as orch_console,
    run_evaluation_pipeline,
)
from renai.processors.terminal_ui import print_final_summary


class _ExplodingTracker(dict):
    """Progress tracker that rejects updates, to exercise the worker's last line."""

    def __setitem__(self, key, value):
        raise RuntimeError("tracker exploded")


class _FakeClock:
    """Deterministic time.perf_counter stand-in for timing-sensitive tests.

    Returns scripted per-call values first, then falls back to a monotonic
    +1s tick forever. Unlike exact ``side_effect`` lists, an unexpected extra
    call can never exhaust the script (StopIteration inside the code under
    test); timing assertions, when present, read the scripted prefix only.
    """

    def __init__(self, script: list[float] | None = None) -> None:
        self._script = list(script or [])
        self._tick = 0.0

    def __call__(self) -> float:
        if self._script:
            return self._script.pop(0)
        self._tick += 1.0
        return self._tick


@pytest.mark.asyncio
async def test_run_pipeline_creates_fresh_eval_log_per_run(tmp_path):
    """Concurrent/programmatic runs must not share a buffered evaluation log."""
    import renai.processors.orchestrator as orch

    processor = MagicMock()
    processor.setup_move_folders = AsyncMock()
    processor.process_file = AsyncMock(
        return_value=ProcessingResult(success=True, name="a.pdf", original_name="a.pdf")
    )
    instances: list[MagicMock] = []

    def make_log():
        log = MagicMock()
        log.flush = AsyncMock()
        instances.append(log)
        return log

    config = ProcessingConfig(mode="rename", workers=1)
    with (
        patch.object(orch, "EvaluationLog", side_effect=make_log),
        patch.object(
            orch,
            "setup_engines",
            AsyncMock(return_value=RunContext(MagicMock(), MagicMock(), processor)),
        ),
        patch.object(orch, "collect_files", return_value=[tmp_path / "a.pdf"]),
        patch.object(orch, "console"),
    ):
        await orch.run_pipeline(tmp_path, provider="openai", config=config)
        await orch.run_pipeline(tmp_path, provider="openai", config=config)

    assert len(instances) == 2
    assert instances[0] is not instances[1]
    assert all(log.flush.await_count == 1 for log in instances)


@pytest.mark.asyncio
async def test_run_pipeline_headless_with_plain_processing_config(tmp_path):
    """run_pipeline must be callable headless with a plain ProcessingConfig.

    No app_settings dependency is allowed in the pipeline body: the config
    passed by the caller is used as-is (identity, not a model_copy repopulated
    from settings), and BookProcessor reads its knobs from that config.
    """
    import renai.processors.orchestrator as orch

    test_file = tmp_path / "a.pdf"
    test_file.write_text("content")

    processor = MagicMock()
    processor.setup_move_folders = AsyncMock()
    processor.process_file = AsyncMock(
        return_value=ProcessingResult(success=True, name="a.pdf", original_name="a.pdf")
    )

    config = ProcessingConfig(mode="rename", workers=1, max_filename_length=180)

    with (
        patch.object(
            orch,
            "setup_engines",
            AsyncMock(return_value=RunContext(MagicMock(), MagicMock(), processor)),
        ) as mock_setup,
        patch.object(orch, "collect_files", return_value=[test_file]),
        patch.object(orch, "console"),
    ):
        results = await orch.run_pipeline(tmp_path, provider="openai", config=config)

    assert len(results) == 1 and results[0].success
    # The caller's config object is used verbatim — no settings repopulation.
    setup_call = mock_setup.call_args
    assert setup_call is not None
    assert setup_call.args[2] is config
    # BookProcessor gets only the file path; behavior comes from its config.
    await_call = processor.process_file.await_args
    assert await_call is not None
    assert await_call.args == (test_file,)
    processor.setup_move_folders.assert_awaited_once_with(tmp_path)


@pytest.mark.asyncio
async def test_process_loop_isolates_task_exception(tmp_path):
    """One worker task crashing must not abort the batch: the loop synthesizes a
    failed ProcessingResult for the crashing file and the sibling still processes.

    The synthesized failure mirrors BookProcessor.process_file's own catch-all
    shape (success=False, name/original_name set, error=str(exc)) so it renders
    in the same summary failure table.
    """
    import renai.processors.orchestrator as orch

    broken = tmp_path / "broken.pdf"
    broken.write_text("content")
    healthy = tmp_path / "healthy.pdf"
    healthy.write_text("content")

    processor = MagicMock()
    processor.setup_move_folders = AsyncMock()
    # Patch seam is the injected processor instance (the worker wrapper is a
    # closure inside _execute_processing_loop and cannot be patched). Call
    # order is deterministic: workers=1 and tasks are created in list order.
    processor.process_file = AsyncMock(
        side_effect=[
            RuntimeError("boom: simulated task crash"),
            ProcessingResult(success=True, name="healthy.pdf", original_name="healthy.pdf"),
        ]
    )

    config = ProcessingConfig(mode="rename", workers=1)

    with (
        patch.object(
            orch,
            "setup_engines",
            AsyncMock(return_value=RunContext(MagicMock(), MagicMock(), processor)),
        ),
        patch.object(orch, "collect_files", return_value=[broken, healthy]),
        # A real Console (not a MagicMock) keeps Rich's Progress timing math
        # working across multiple advance() calls.
        patch.object(orch, "console", Console(width=200)),
        patch.object(ProcessingResult, "failure", wraps=ProcessingResult.failure) as mock_failure,
    ):
        results = await orch.run_pipeline(tmp_path, provider="openai", config=config)

    # Both catch-all paths build failures through the shared factory.
    mock_failure.assert_called_once()
    assert mock_failure.call_args is not None
    assert mock_failure.call_args.args[0] == "broken.pdf"
    assert isinstance(mock_failure.call_args.args[1], RuntimeError)
    assert len(results) == 2
    by_name = {r.name: r for r in results}
    failed = by_name["broken.pdf"]
    assert failed.success is False
    assert failed.error is not None and "boom" in failed.error
    assert failed.original_name == "broken.pdf"
    assert by_name["healthy.pdf"].success is True


@pytest.mark.asyncio
async def test_process_loop_logs_task_exception(tmp_path, caplog):
    """A swallowed task crash is still logged at ERROR by the orchestrator
    logger, matching the loop's other error paths (e.g. eval-log failures)."""
    import renai.processors.orchestrator as orch

    broken = tmp_path / "broken.pdf"
    broken.write_text("content")
    healthy = tmp_path / "healthy.pdf"
    healthy.write_text("content")

    processor = MagicMock()
    processor.setup_move_folders = AsyncMock()
    processor.process_file = AsyncMock(
        side_effect=[
            RuntimeError("boom: simulated task crash"),
            ProcessingResult(success=True, name="healthy.pdf", original_name="healthy.pdf"),
        ]
    )

    config = ProcessingConfig(mode="rename", workers=1)

    with (
        patch.object(
            orch,
            "setup_engines",
            AsyncMock(return_value=RunContext(MagicMock(), MagicMock(), processor)),
        ),
        patch.object(orch, "collect_files", return_value=[broken, healthy]),
        patch.object(orch, "console", Console(width=200)),
    ):
        with caplog.at_level(logging.ERROR, logger="renai.processors.orchestrator"):
            results = await orch.run_pipeline(tmp_path, provider="openai", config=config)

    # The unexpected exception must surface in the log stream together with
    # the file it crashed on (caplog is independent of the Live-display
    # stderr buffering, so it captures records logged while Live is open).
    assert "broken.pdf" in caplog.text
    assert "boom: simulated task crash" in caplog.text
    assert len(results) == 2


@pytest.mark.asyncio
async def test_run_benchmark():
    """Benchmark mode must time extraction-only passes, not process_file cache hits."""
    processor = MagicMock()
    processor.ocr_engine = MagicMock()
    processor.target_length = 1000
    # Alternate success/failure so the success tally is derived per file
    processor.benchmark_extract = AsyncMock(side_effect=[True, False] * 4)

    file_paths = [Path("file1.pdf"), Path("file2.pdf")]

    mock_status_display = MagicMock()
    mock_live = MagicMock()

    with (
        patch("renai.processors.orchestrator.console.print") as mock_print,
        patch("time.perf_counter", _FakeClock(script=[0, 1, 0, 2, 0, 3, 0, 4])),
    ):
        await run_benchmark_mode(
            processor, file_paths, mock_status_display, mock_live, console=orch_console
        )

        # 4 extractors * 2 files = 8 extraction-only calls — no metadata path
        assert processor.benchmark_extract.call_count == 8
        processor.process_file.assert_not_called()
        mock_live.stop.assert_called_once()

        # Verify the benchmark table was printed
        assert mock_print.call_count > 0
        # The last print should be the table, or one of them at least
        table_found = False
        for call_args in mock_print.call_args_list:
            if call_args[0] and isinstance(call_args[0][0], Table):
                table_found = True
                assert "Benchmark Results" in call_args[0][0].title
                break
        assert table_found


@pytest.mark.asyncio
async def test_run_benchmark_limits_files_to_sample_count():
    """benchmark_sample_count must slice the file list before timing."""
    processor = MagicMock()
    processor.ocr_engine = MagicMock()
    processor.target_length = 1000
    processor.benchmark_extract = AsyncMock(return_value=True)

    file_paths = [Path(f"file{i}.pdf") for i in range(5)]
    mock_status_display = MagicMock()
    mock_live = MagicMock()

    with (
        patch("renai.processors.orchestrator.console.print"),
        patch("time.perf_counter", _FakeClock(script=[0, 1] * 4)),
    ):
        await run_benchmark_mode(
            processor,
            file_paths,
            mock_status_display,
            mock_live,
            console=orch_console,
            sample_count=2,
        )

        # 4 extractors * 2 sampled files, not the full list of 5
        assert processor.benchmark_extract.call_count == 8


@pytest.mark.asyncio
async def test_run_evaluation_pipeline_no_models():
    """Test evaluation pipeline when no models match the filter."""
    with patch("renai.processors.orchestrator._resolve_target_models", return_value=[]):
        with patch("renai.processors.orchestrator.console.print") as mock_print:
            await run_evaluation_pipeline(Path.cwd(), provider_filter="invalid_provider", workers=2)
            mock_print.assert_called_once()


@pytest.mark.asyncio
async def test_run_evaluation_pipeline_success():
    """Test evaluation pipeline with valid models."""
    mock_models = [("openai", "gpt-4")]
    with patch("renai.processors.orchestrator._resolve_target_models", return_value=mock_models):
        with patch("renai.processors.orchestrator.run_pipeline", return_value=[]) as mock_run:
            with patch("renai.processors.orchestrator.console.print"):
                with patch(
                    "renai.processors.orchestrator.print_evaluation_summary"
                ) as mock_summary:
                    await run_evaluation_pipeline(Path.cwd(), provider_filter=None, workers=2)

                    # Verify run_pipeline is called with specific and correct config boundaries
                    assert mock_run.call_count == 1
                    kwargs = mock_run.call_args.kwargs
                    assert kwargs["root_dir"] == Path.cwd()
                    assert kwargs["provider"] == "openai"
                    assert kwargs["model"] == "gpt-4"
                    assert kwargs["config"].mode == "evaluate"
                    assert kwargs["config"].workers == 2

                    mock_summary.assert_called_once_with({"openai/gpt-4": []}, console=orch_console)


@pytest.mark.asyncio
async def test_print_final_summary_organize():
    """Test final summary renders a grid whose counts match the results exactly."""
    from rich.panel import Panel
    from rich.table import Table

    from renai.messages import orchestrator as orch_msg
    from renai.models import ProcessingResult

    # Asymmetric counts (2 success / 1 failure) so a swapped or miscounted
    # tally cannot satisfy both assertions at once.
    results = [
        ProcessingResult(success=True, name="a.pdf", category="Science"),
        ProcessingResult(success=True, name="b.pdf", category="History"),
        ProcessingResult(success=False, name="fail.pdf", error="error"),
    ]
    with patch("renai.processors.orchestrator.console.print") as mock_print:
        print_final_summary(results, is_dry_run=False, console=orch_console)

        # The failure table (new) prints after the panel, so locate the panel
        # among the print calls instead of assuming it is the last one.
        printed_panel = next(
            call.args[0]
            for call in mock_print.call_args_list
            if call.args and isinstance(call.args[0], Panel)
        )
        assert isinstance(printed_panel, Panel)
        assert isinstance(printed_panel.renderable, Table)

        cells = []
        for col in printed_panel.renderable.columns:
            cells.extend(list(col.cells))
        rendered = [str(c) for c in cells]

        assert orch_msg.Summary.SUCCESS_BADGE in rendered
        assert orch_msg.Summary.SUCCESS_COUNT.format(2) in rendered
        assert orch_msg.Summary.FAILED_BADGE in rendered
        assert orch_msg.Summary.FAILED_COUNT.format(1) in rendered


@pytest.mark.asyncio
async def test_close_llm_engines_dedupes_shared_engine():
    """Vision reusing the text engine must collapse to a single aclose call."""
    from renai.processors.orchestrator import _close_llm_engines

    processor = MagicMock()
    shared = MagicMock()
    shared.aclose = AsyncMock()
    processor.llm_engine = shared
    processor.visual_processor.llm_engine = shared

    await _close_llm_engines(processor)
    shared.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_close_llm_engines_survives_failing_close():
    """A raising aclose is swallowed: teardown must not mask pipeline outcome."""
    from renai.processors.orchestrator import _close_llm_engines

    processor = MagicMock()
    engine = MagicMock()
    engine.aclose = AsyncMock(side_effect=RuntimeError("pool already closed"))
    processor.llm_engine = engine
    processor.visual_processor.llm_engine = None

    await _close_llm_engines(processor)  # must not raise


@pytest.mark.asyncio
async def test_run_context_aclose_owns_teardown():
    """RunContext.aclose releases every LLM engine attached to its processor."""
    processor = MagicMock()
    shared = MagicMock()
    shared.aclose = AsyncMock()
    processor.llm_engine = shared
    processor.visual_processor.llm_engine = shared
    ctx = RunContext(MagicMock(), shared, processor)

    await ctx.aclose()
    shared.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_pipeline_closes_engines_on_failure():
    """Engine teardown runs in a finally: even a processing-loop crash closes clients."""
    from renai.exceptions import ExtractionError
    from renai.processors import orchestrator as orch

    processor = MagicMock()
    engine = MagicMock()
    engine.aclose = AsyncMock()
    processor.llm_engine = engine
    processor.visual_processor.llm_engine = None
    processor.setup_move_folders = AsyncMock()

    with (
        patch.object(
            orch,
            "setup_engines",
            new_callable=AsyncMock,
            return_value=RunContext(MagicMock(), engine, processor),
        ),
        patch.object(orch, "collect_files", return_value=[]),
        patch.object(
            orch,
            "_execute_processing_loop",
            new_callable=AsyncMock,
            side_effect=ExtractionError("boom"),
        ),
        patch.object(orch, "console"),
        pytest.raises(ExtractionError),
    ):
        await orch.run_pipeline(Path("docs"), provider="openai")

    engine.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_run_pipeline_accepts_plain_tuple_setup_substitute():
    """A plain 3-tuple setup_engines substitute keeps working (library seam).

    Regression pin: reading the processor via attribute access broke tuple
    substitutes before the try/finally even started, leaking their engines.
    """
    from renai.exceptions import ExtractionError
    from renai.processors import orchestrator as orch

    processor = MagicMock()
    engine = MagicMock()
    engine.aclose = AsyncMock()
    processor.llm_engine = engine
    processor.visual_processor.llm_engine = None
    processor.setup_move_folders = AsyncMock()

    with (
        patch.object(
            orch,
            "setup_engines",
            new_callable=AsyncMock,
            return_value=(MagicMock(), engine, processor),
        ),
        patch.object(orch, "collect_files", return_value=[]),
        patch.object(
            orch,
            "_execute_processing_loop",
            new_callable=AsyncMock,
            side_effect=ExtractionError("boom"),
        ),
        patch.object(orch, "console"),
        pytest.raises(ExtractionError),
    ):
        await orch.run_pipeline(Path("docs"), provider="openai")

    engine.aclose.assert_awaited_once()


@pytest.mark.asyncio
async def test_record_evaluation_degrades_on_missing_vision_attrs(tmp_path, caplog):
    """A processor without vision identity degrades to a logged per-file failure.

    _record_evaluation reads the producing-engine identity explicitly (no
    getattr fallback); a malformed processor must be logged, never abort
    the batch.
    """
    from renai.processors.orchestrator import _record_evaluation

    processor = MagicMock(spec=["vision_provider", "vision_model"])
    del processor.vision_provider
    del processor.vision_model
    result = ProcessingResult(
        file_path=tmp_path / "a.pdf",
        success=True,
        metadata={},
        used_vision=True,
    )
    log = EvaluationLog()

    with caplog.at_level(logging.ERROR):
        await _record_evaluation(log, tmp_path / "a.pdf", result, processor, "openai", "gpt-4o")

    assert "Failed to log evaluation result" in caplog.text


@pytest.mark.asyncio
async def test_record_evaluation_uses_vision_identity_for_vision_results(tmp_path):
    """Vision results are logged under the processor's vision provider/model."""
    from renai.processors.orchestrator import _record_evaluation

    processor = MagicMock(spec=["vision_provider", "vision_model"])
    processor.vision_provider = "anthropic"
    processor.vision_model = "claude-vision"
    result = ProcessingResult(
        file_path=tmp_path / "a.pdf",
        success=True,
        metadata={},
        used_vision=True,
    )
    log = EvaluationLog()
    logged: dict = {}

    async def fake_log(file_path, provider, model, metadata, error=None):
        logged.update(provider=provider, model=model)

    log.log = fake_log  # type: ignore[method-assign]
    await _record_evaluation(log, tmp_path / "a.pdf", result, processor, "openai", "gpt-4o")

    assert logged == {"provider": "anthropic", "model": "claude-vision"}


def test_collect_files_stops_when_event_set(tmp_path):
    """A set stop event breaks the walk immediately (cancellation seam for the
    off-loop directory scan)."""
    import threading

    from renai.processors.orchestrator import collect_files

    (tmp_path / "book.pdf").write_bytes(b"%PDF-")
    processor = MagicMock()
    processor.supported_extensions = {".pdf"}

    stop_event = threading.Event()
    stop_event.set()

    assert collect_files(tmp_path, processor, recursive=True, stop_event=stop_event) == []


def test_collect_files_does_not_skip_substring_named_dirs(tmp_path):
    """A directory whose name merely CONTAINS a quarantine name must be processed (#195).

    Regression: collect_files used a substring check ("Needs_Scan" not in
    str(entry)), so any user path that merely contained the substring — e.g. a
    folder named ``Needs_Scan_archive`` — was silently skipped. Exclusion is
    now resolved-path based via the Quarantine value object.
    """
    from renai.processors.orchestrator import collect_files
    from renai.processors.text_extractor import Quarantine

    archive_dir = tmp_path / "Needs_Scan_archive"
    archive_dir.mkdir()
    keep_file = archive_dir / "book.pdf"
    keep_file.write_bytes(b"%PDF-")

    failures_dir = tmp_path / "Scan_Failures"
    failures_dir.mkdir()
    quarantined = failures_dir / "broken.pdf"
    quarantined.write_bytes(b"%PDF-")

    processor = MagicMock()
    processor.supported_extensions = {".pdf"}
    quarantine = Quarantine(
        needs_scan_dir=tmp_path / "Needs_Scan",
        scan_failures_dir=failures_dir,
    )
    processor.text_extractor.quarantine = quarantine
    # The double must expose the query collect_files consumes; a bare
    # MagicMock would auto-create a truthy quarantine_contains and exclude
    # every file.
    processor.quarantine_contains = quarantine.contains

    collected = collect_files(tmp_path, processor, recursive=True)

    assert keep_file in collected
    assert quarantined not in collected


def test_quarantine_contains_resolved_paths(tmp_path):
    """Quarantine.contains matches the dirs themselves, their contents, and nothing else."""
    from renai.processors.text_extractor import Quarantine

    needs_scan = tmp_path / "Needs_Scan"
    needs_scan.mkdir()
    quarantine = Quarantine(needs_scan_dir=needs_scan, scan_failures_dir=None)

    assert quarantine.contains(needs_scan)
    assert quarantine.contains(needs_scan / "nested" / "file.pdf")
    assert not quarantine.contains(tmp_path / "Needs_Scan_archive")
    assert not quarantine.contains(tmp_path / "book.pdf")

    # Empty quarantine contains nothing.
    assert not Quarantine().contains(needs_scan)


class TestEvalLog:
    """EvaluationLog owns its buffer, lock, and flush — no module globals."""

    @pytest.fixture
    def log(self, tmp_path):
        return EvaluationLog(log_file=tmp_path / "eval_log.jsonl")

    @pytest.mark.asyncio
    async def test_log_buffers_below_threshold(self, log):
        """Entries accumulate in the buffer and only flush at the batch threshold."""
        for i in range(EVAL_LOG_BATCH_SIZE - 1):
            await log.log(Path(f"b{i}.pdf"), "prov", "model", {"t": i})

        assert len(log.buffer) == EVAL_LOG_BATCH_SIZE - 1
        assert not log.log_file.exists()

    @pytest.mark.asyncio
    async def test_log_flushes_at_threshold(self, log):
        """Hitting the batch size triggers a flush that empties the buffer."""
        for i in range(EVAL_LOG_BATCH_SIZE + 3):
            await log.log(Path(f"b{i}.pdf"), "prov", "model", {"t": i})

        # The threshold flush wrote 50 entries; the remaining 3 stay buffered for
        # the end-of-run flush.
        assert len(log.buffer) == 3
        lines = log.log_file.read_text(encoding="utf-8").splitlines()
        assert len(lines) == EVAL_LOG_BATCH_SIZE
        assert json.loads(lines[0])["file"] == "b0.pdf"

    @pytest.mark.asyncio
    async def test_flush_writes_and_clears(self, log):
        """A manual flush writes every buffered entry as JSON lines."""
        for i in range(3):
            await log.log(Path(f"f{i}.pdf"), "p", "m", {"title": f"t{i}"})
        assert len(log.buffer) == 3

        await log.flush()

        lines = log.log_file.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 3
        assert json.loads(lines[0]) == {
            "file": "f0.pdf",
            "provider": "p",
            "model": "m",
            "metadata": {"title": "t0"},
            "error": None,
        }
        assert log.buffer == []

    @pytest.mark.asyncio
    async def test_flush_noop_when_empty(self, log):
        """Flushing an empty buffer writes nothing."""
        await log.flush()
        assert not log.log_file.exists()

    @pytest.mark.asyncio
    async def test_flush_failure_is_logged_and_does_not_raise(self, log, caplog):
        """A write failure logs the error instead of raising into the pipeline."""
        await log.log(Path("x.pdf"), "p", "m", {})

        with (
            caplog.at_level(logging.ERROR, logger="renai.processors.evaluation_log"),
            patch("renai.processors.evaluation_log.Path.open", side_effect=OSError("disk full")),
        ):
            await log.flush()

        assert "Failed to flush evaluation log" in caplog.text

    @pytest.mark.asyncio
    async def test_concurrent_flushes_write_each_entry_exactly_once(self, log):
        """Racing flushes serialize on the log's lock: no duplicate or stranded rows."""
        for i in range(5):
            await log.log(Path(f"c{i}.pdf"), "p", "m", {"t": i})

        await asyncio.gather(log.flush(), log.flush())

        lines = log.log_file.read_text(encoding="utf-8").splitlines()
        assert len(lines) == 5
        assert [json.loads(line)["file"] for line in lines] == [
            "c0.pdf",
            "c1.pdf",
            "c2.pdf",
            "c3.pdf",
            "c4.pdf",
        ]
        assert log.buffer == []

    def test_lock_rebinds_across_event_loops(self, log):
        """Repeated asyncio.run calls must not reuse a lock bound to a dead loop."""

        async def capture():
            return log.lock()

        first = asyncio.run(capture())
        second = asyncio.run(capture())

        assert first is not second


@pytest.mark.asyncio
async def test_benchmark_sample_count_comes_from_config_not_settings():
    """The benchmark sample count travels through ProcessingConfig; the pipeline
    module must not read the settings singleton at call time."""
    import renai.processors.orchestrator as orch

    processor = MagicMock()
    file_paths = [Path(f"s{i}.pdf") for i in range(6)]
    config = ProcessingConfig(mode="rename", benchmark=True, benchmark_sample_count=4)

    with (
        patch.object(orch, "run_benchmark_mode", new_callable=AsyncMock) as mock_bench,
        patch.object(orch, "console", Console(width=200)),
    ):
        results = await orch._execute_processing_loop(processor, file_paths, "openai", None, config)

    assert results == []
    assert mock_bench.call_args.kwargs["sample_count"] == 4
    # The call-time settings read is gone from the pipeline module entirely.
    assert not hasattr(orch, "app_settings")


def test_processing_result_failure_factory():
    """The factory is the single source of truth for the catch-all failure shape."""
    result = ProcessingResult.failure("a.pdf", RuntimeError("boom"))
    assert result == ProcessingResult(
        success=False, name="a.pdf", original_name="a.pdf", error="boom"
    )
    assert ProcessingResult.failure("b.pdf", "text error").error == "text error"


@pytest.mark.parametrize("failing_seam", ["status", "progress", "tracker"])
@pytest.mark.asyncio
async def test_ui_failure_does_not_cancel_batch(tmp_path, caplog, failing_seam):
    """A display/progress failure for one file is logged; siblings still finish.

    The worker's result is preserved even when only its bookkeeping fails, so
    the file does not spuriously appear as a failure in the final summary.
    """
    import renai.processors.orchestrator as orch

    files = [tmp_path / f"{i}.pdf" for i in range(2)]
    for file_path in files:
        file_path.write_text("content")

    processor = MagicMock()
    processor.process_file = AsyncMock(
        side_effect=[
            ProcessingResult(success=True, name=f.name, original_name=f.name) for f in files
        ]
    )

    status_patch = nullcontext()
    if failing_seam == "status":
        display = MagicMock()
        display.update.side_effect = RuntimeError("status exploded")
        status_patch = patch.object(orch, "StatusDisplay", return_value=display)

    progress_patch = nullcontext()
    if failing_seam == "progress":
        fake_progress = MagicMock()
        fake_progress.add_task.return_value = "main"
        fake_progress.advance.side_effect = RuntimeError("progress exploded")
        progress_patch = patch.object(orch, "Progress", return_value=fake_progress)

    tracker = _ExplodingTracker() if failing_seam == "tracker" else None

    with (
        patch.object(orch, "Live"),
        patch.object(orch, "console", Console(width=200)),
        status_patch,
        progress_patch,
        caplog.at_level(logging.ERROR, logger="renai.processors.orchestrator"),
    ):
        results = await orch._execute_processing_loop(
            processor,
            files,
            "openai",
            None,
            ProcessingConfig(mode="rename", workers=1),
            progress_tracker=tracker,
        )

    assert [result.success for result in results] == [True, True]
    assert [result.name for result in results] == [file_path.name for file_path in files]
    assert "exploded" in caplog.text


@pytest.mark.asyncio
async def test_book_processor_uses_failure_factory(tmp_path):
    """The processor's catch-all also builds its result through the factory."""
    from renai.processors.book import BookProcessor

    processor = BookProcessor(ocr_engine=MagicMock(), config=ProcessingConfig(mode="rename"))
    target = tmp_path / "broken.pdf"

    with (
        patch("renai.processors.book.get_file_hash", side_effect=RuntimeError("boom")),
        patch.object(ProcessingResult, "failure", wraps=ProcessingResult.failure) as mock_failure,
    ):
        result = await processor.process_file(target)

    mock_failure.assert_called_once()
    assert mock_failure.call_args.args[0] == "broken.pdf"
    assert isinstance(mock_failure.call_args.args[1], RuntimeError)
    assert result.success is False
    assert result.name == "broken.pdf"
    assert result.error == "boom"


def test_distinct_eval_logs_for_same_file_share_a_lock(tmp_path):
    """Concurrent pipeline runs must serialize writes to one evaluation log."""

    async def capture():
        first = EvaluationLog(log_file=tmp_path / "shared.jsonl")
        second = EvaluationLog(log_file=tmp_path / "shared.jsonl")
        return first.lock(), second.lock()

    first_lock, second_lock = asyncio.run(capture())
    assert first_lock is second_lock


@pytest.mark.asyncio
async def test_processing_loop_flushes_a_log_it_owns():
    """A direct private-loop caller must not strand sub-batch rows."""
    import renai.processors.orchestrator as orch

    fake_log = MagicMock()
    fake_log.flush = AsyncMock()
    processor = MagicMock()

    with (
        patch.object(orch, "EvaluationLog", return_value=fake_log),
        patch.object(orch, "Live"),
        patch.object(orch, "console", Console(width=200)),
    ):
        await orch._execute_processing_loop(
            processor, [], "openai", None, ProcessingConfig(mode="rename", workers=1)
        )

    fake_log.flush.assert_awaited_once()
