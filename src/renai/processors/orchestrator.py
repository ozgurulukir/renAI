import asyncio
import json
import logging
import threading
import time
import weakref
from pathlib import Path
from typing import Any

from rich.console import Console, Group
from rich.live import Live
from rich.markup import escape
from rich.panel import Panel
from rich.progress import (
    BarColumn,
    Progress,
    SpinnerColumn,
    TaskID,
    TaskProgressColumn,
    TextColumn,
    TimeRemainingColumn,
)
from rich.table import Table
from rich.text import Text

from renai.config import (
    PROVIDERS,
    get_api_key,
    get_effective_model,
    get_image_extensions,
    load_all_eval_models,
    load_eval_models,
)
from renai.config.constants import (
    EVAL_LOG_FILE,
    MAX_DISPLAY_NAME_LENGTH,
    MAX_RECENT_ACTIVITIES,
)
from renai.engines.llm import LLMCallPolicy, LLMEngine
from renai.engines.ocr import OCREngine
from renai.exceptions import ConfigurationError
from renai.extractors import EXTRACTOR_NAMES
from renai.file_ops.operations import begin_undo_run
from renai.logging_config import paused_console_logging
from renai.messages import orchestrator as orch_msg
from renai.models import ProcessingResult
from renai.models.schemas import FallbackMode, ProcessingConfig
from renai.processors.book import BookProcessor
from renai.utils.rate_limiter import AsyncRateLimiter

logger = logging.getLogger(__name__)

console = Console()

_eval_log_buffer: list[dict[str, Any]] = []
_eval_log_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Lock] = (
    weakref.WeakKeyDictionary()
)
_EVAL_LOG_BATCH_SIZE = 50


def _get_eval_log_lock() -> asyncio.Lock:
    """Return the eval-log lock bound to the current event loop.

    A module-level ``asyncio.Lock`` binds to the first loop that has to wait on
    it. Repeated ``asyncio.run`` calls (library hosts, tests) would then raise
    "is bound to a different event loop". Keep one lock per loop (weak-keyed so
    finished loops are collected) so each run gets its own.
    """
    loop = asyncio.get_running_loop()
    lock = _eval_log_locks.get(loop)
    if lock is None:
        lock = asyncio.Lock()
        _eval_log_locks[loop] = lock
    return lock


# Cap per-file error text in the summary failure table: raw API error payloads
# can run to hundreds of characters, and the reason line must stay scannable.
_FAILURE_ERROR_MAX_LEN = 300


def _shorten_error_message(message: str, max_len: int = _FAILURE_ERROR_MAX_LEN) -> str:
    """Collapse an error message to a single scannable line for the summary."""
    text = " ".join(message.split())
    if len(text) <= max_len:
        return text
    return text[:max_len].rstrip() + orch_msg.Summary.FAILURES_ERROR_SUFFIX


async def setup_engines(
    provider: str,
    model: str | None,
    config: ProcessingConfig,
) -> tuple[OCREngine, LLMEngine, BookProcessor]:
    """Initialize OCR, LLM, and book processor engines asynchronously."""
    # Initialize OCR engine; OCR is a CPU-bound process pool with its own knob
    # (ocr_workers) so it stays independent of the async `workers` LLM limit.
    ocr_engine = OCREngine(
        enhanced=config.ocr_enhanced,
        debug=config.debug_ocr,
        use_mutool=config.use_mutool,
        mutool_path=config.mutool_path,
        silent=False,
        max_workers=config.ocr_workers,
        dpi=config.ocr_dpi,
        enhanced_dpi=config.ocr_enhanced_dpi,
        head_pages=config.ocr_head_pages,
        tail_pages=config.ocr_tail_pages,
        psm=config.ocr_psm,
        ocr_lang=config.ocr_lang,
        subprocess_timeout=config.subprocess_timeout,
    )

    # Get provider configuration
    if provider not in PROVIDERS:
        raise ConfigurationError(
            orch_msg.Error.UNKNOWN_PROVIDER.format(provider, ", ".join(sorted(PROVIDERS)))
        )

    provider_config = PROVIDERS[provider]
    api_key = get_api_key(provider)
    if not api_key:
        raise ConfigurationError(orch_msg.Error.API_KEY_MISSING.format(provider))

    # Determine model to use
    model_name = model or get_effective_model(provider)

    # Initialize Rate Limiter
    rate_limiter = AsyncRateLimiter(rpm=config.llm_rpm_limit)

    # Config-to-engine translation happens here: engines read behavioral knobs
    # from an injected LLMCallPolicy, never from the settings singleton at
    # call time.
    call_policy = LLMCallPolicy(
        max_tokens=config.llm_max_tokens,
        temperature=config.llm_temperature,
        temperature_retry=config.llm_temperature_retry,
        max_retries=config.llm_max_retries,
        refine_mode=config.refine_metadata,
        timeout=config.llm_timeout,
        transport_max_attempts=config.llm_transport_max_attempts,
        backoff_initial=config.llm_backoff_initial,
        backoff_max=config.llm_backoff_max,
    )

    # Initialize Text LLM engine
    llm_engine = LLMEngine(
        provider=provider,
        api_key=api_key,
        base_url=provider_config.base_url,
        model_name=model_name,
        rate_limiter=rate_limiter,
        call_policy=call_policy,
    )

    # Determine vision provider & model
    from renai.config import get_effective_vision_model, get_effective_vision_provider

    vision_provider = config.vision_provider or get_effective_vision_provider()
    vision_model_name = config.vision_model or get_effective_vision_model(vision_provider)

    # Mirror the CLI's vision guard: only demand a working vision provider when
    # vision output is actually requested. Stale vision config must not break
    # text-only runs, so misconfiguration degrades silently in that case.
    vision_required = config.is_vision_required
    if vision_required and not (vision_provider and vision_model_name):
        raise ConfigurationError(orch_msg.Error.VISION_NOT_CONFIGURED)

    vision_llm_engine: LLMEngine | None = None
    if vision_provider and vision_model_name:
        if vision_provider == provider and vision_model_name == model_name:
            vision_llm_engine = llm_engine
        elif vision_provider in PROVIDERS:
            v_prov_config = PROVIDERS[vision_provider]
            v_api_key = get_api_key(vision_provider)
            if v_api_key:
                vision_rate_limiter = AsyncRateLimiter(rpm=config.llm_rpm_limit)
                vision_llm_engine = LLMEngine(
                    provider=vision_provider,
                    api_key=v_api_key,
                    base_url=v_prov_config.base_url,
                    model_name=vision_model_name,
                    rate_limiter=vision_rate_limiter,
                    call_policy=call_policy,
                )
            elif vision_required:
                raise ConfigurationError(orch_msg.Error.API_KEY_MISSING.format(vision_provider))
        elif vision_required:
            raise ConfigurationError(
                orch_msg.Error.UNKNOWN_PROVIDER.format(
                    vision_provider, ", ".join(sorted(PROVIDERS))
                )
            )

    # Initialize processor
    processor = BookProcessor(
        ocr_engine=ocr_engine,
        config=config,
        llm_engine=llm_engine,
        vision_llm_engine=vision_llm_engine,
    )

    return ocr_engine, llm_engine, processor


def collect_files(
    root_dir: Path,
    processor: BookProcessor,
    recursive: bool,
    rename_images: bool = False,
    stop_event: threading.Event | None = None,
) -> list[Path]:
    """Collect supported files from directory, excluding quarantine folders.

    Quarantine exclusion uses resolved-path comparison (see
    :class:`~renai.processors.text_extractor.Quarantine`), so user directories
    whose names merely contain a quarantine folder name (e.g.
    ``Needs_Scan_archive``) are still processed. The ``getattr`` fallback keeps
    test doubles that only stub ``supported_extensions`` usable.

    ``stop_event`` lets the awaiting task break a long walk on cancellation
    (Ctrl+C): the walk runs in a worker thread, so cancellation alone cannot
    interrupt it, and shutdown would otherwise wait for ``rglob`` to finish.
    """
    quarantine = getattr(processor.text_extractor, "quarantine", None)
    file_paths = []
    iterator = root_dir.rglob("*") if recursive else root_dir.iterdir()
    for entry in iterator:
        if stop_event is not None and stop_event.is_set():
            break
        if (
            entry.is_file()
            and (
                entry.suffix.lower() in processor.supported_extensions
                or (rename_images and entry.suffix.lower() in get_image_extensions())
            )
            and not (quarantine is not None and quarantine.contains(entry))
        ):
            file_paths.append(entry)
    return file_paths


class StatusDisplay:
    """Tracks stats for renAI processing."""

    def __init__(self, progress: Progress):
        self.processed = 0
        self.successful = 0
        self.failed = 0
        self.activities = []
        self.max_activities = MAX_RECENT_ACTIVITIES
        self.progress = progress

    def reset_counters(self) -> None:
        """Reset per-batch processed/success/failed counters."""
        self.processed = 0
        self.successful = 0
        self.failed = 0

    def update(self, result: ProcessingResult | str | Text):
        if isinstance(result, ProcessingResult):
            self.processed += 1
            if result.success:
                self.successful += 1
            else:
                self.failed += 1

            status = (
                Text("SUCCESS", style="green") if result.success else Text("FAILED", style="red")
            )
            display_name = getattr(result, "name", None) or getattr(result, "file_path", None)
            display_name = str(display_name) if display_name else "Unknown"
            # Aggressive truncation to prevent terminal row wrapping corruption
            if len(display_name) > MAX_DISPLAY_NAME_LENGTH:
                display_name = display_name[: MAX_DISPLAY_NAME_LENGTH - 3] + "..."
            res_text = Text.assemble(status, " ", display_name)
        elif isinstance(result, Text):
            status = Text("•", style="dim")
            res_text = Text.assemble(status, " ", result)
        else:
            status = Text("•", style="dim")
            display_name = str(result)
            # Aggressive truncation to prevent terminal row wrapping corruption
            if len(display_name) > MAX_DISPLAY_NAME_LENGTH:
                display_name = display_name[: MAX_DISPLAY_NAME_LENGTH - 3] + "..."
            # Dynamic strings (file names, LLM-derived text) are passed as plain
            # Text renderables so characters like "[" are displayed verbatim and
            # never parsed as Rich markup.
            res_text = Text.assemble(status, " ", display_name)

        self.activities.append(res_text)

        if len(self.activities) > MAX_RECENT_ACTIVITIES:
            self.activities.pop(0)

    def __rich__(self) -> Table:
        activity_table = Table.grid(expand=True)
        activity_table.add_column(no_wrap=True, overflow="ellipsis")
        for act in self.activities:
            activity_table.add_row(act)

        layout_table = Table.grid(expand=True)

        stats_line = orch_msg.Progress.STATS_LINE.format(
            self.processed, self.successful, self.failed
        )
        layout_table.add_row(
            Panel(
                Group(stats_line, "\n", self.progress),
                title=orch_msg.Progress.TITLE_TOTAL,
                border_style="green",
            )
        )
        layout_table.add_row(
            Panel(
                activity_table,
                title=orch_msg.Progress.TITLE_ACTIVITY,
                border_style="blue",
                padding=(1, 2),
            )
        )

        return layout_table


async def log_evaluation_result(
    file_path: Path,
    provider: str,
    model: str,
    metadata: Any,
    error: str | None = None,
) -> None:
    """Buffer evaluation result for batched async file writing.

    Failed extractions are logged too, with ``metadata`` set to ``None`` and
    the failure reason in ``error``, so a model that fails every file still
    leaves rows in the log.
    """
    entry = {
        "file": file_path.name,
        "provider": provider,
        "model": model,
        "metadata": metadata,
        "error": error,
    }
    async with _get_eval_log_lock():
        _eval_log_buffer.append(entry)
        if len(_eval_log_buffer) >= _EVAL_LOG_BATCH_SIZE:
            await _flush_eval_log_locked()


async def _flush_eval_log() -> None:
    """Write buffered evaluation entries to disk in a single I/O operation.

    Acquires the eval-log lock: concurrent library callers (or a flush racing
    a still-alive sibling task) must never double-write or strand entries.
    """
    async with _get_eval_log_lock():
        await _flush_eval_log_locked()


async def _flush_eval_log_locked() -> None:
    """Flush the buffer assuming the caller holds the eval-log lock.

    ``asyncio.Lock`` is not reentrant, so the batched logging path calls this
    variant inside its own locked section instead of the public wrapper.
    """
    if not _eval_log_buffer:
        return
    entries = _eval_log_buffer.copy()
    _eval_log_buffer.clear()
    try:

        def _write():
            with Path(EVAL_LOG_FILE).open("a", encoding="utf-8") as f:
                for entry in entries:
                    f.write(json.dumps(entry, ensure_ascii=False) + "\n")

        await asyncio.to_thread(_write)
    except Exception as e:
        logger.error(f"Failed to flush evaluation log: {e}")


async def _execute_processing_loop(
    processor: BookProcessor,
    file_paths: list[Path],
    provider: str,
    model: str | None,
    config: ProcessingConfig,
    progress_tracker: dict[str, int] | None = None,
) -> list[ProcessingResult]:
    """Execute the file processing loop with real-time progress visualization."""
    progress = Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        BarColumn(bar_width=None),
        TaskProgressColumn(),
        TimeRemainingColumn(),
        console=console,
        expand=True,
    )
    main_task = progress.add_task(orch_msg.Status.PROCESSING, total=len(file_paths))
    status_display = StatusDisplay(progress)
    semaphore = asyncio.Semaphore(config.workers)

    # KeyboardInterrupt is deliberately NOT caught here: it propagates to the
    # CLI layer, which owns the cancel message and exit code. Swallowing it
    # would make `evaluate` continue with the next model after Ctrl+C.
    #
    # Log records are paused while the display owns the terminal: per-file
    # failures log concise warnings and error lines (retry notices, failure
    # reasons), which would otherwise be written to the real stderr behind
    # Rich Live's back and garble the progress screen. Buffered records
    # replay right after the display closes, before the summary prints.
    with (
        paused_console_logging(),
        Live(
            status_display,
            console=console,
            refresh_per_second=4,
            screen=True,
        ) as live,
    ):
        if config.benchmark:
            await _run_benchmark_mode(
                processor,
                file_paths,
                status_display,
                live,
                progress=progress,
                main_task=main_task,
                sample_count=config.benchmark_sample_count,
            )
            return []

        # Standard Mode (Rename, Organize, Evaluate)
        async def _process_task(f_path: Path) -> ProcessingResult:
            async with semaphore:
                # Status rendering is best-effort: a display failure must not
                # keep this file (or its siblings) from being processed.
                try:
                    status_display.update(orch_msg.Status.SCANNING.format(f_path.name))
                except Exception as e:
                    logger.error("Failed to update status for %s: %s", f_path.name, e)
                    logger.debug("Status update details for %s", f_path.name, exc_info=True)

                # An unexpected crash in one file must not abort the batch: the
                # worker synthesizes a failure record with the same shape as
                # BookProcessor's own catch-all, so the file still lands in the
                # summary's Failed Files table and the progress bar advances.
                # Cancellation keeps propagating (deliberate Ctrl+C semantics).
                try:
                    # BookProcessor reads every behavioral knob from self.config
                    # (populated once at setup); only file_path varies per call.
                    res = await processor.process_file(f_path)
                except asyncio.CancelledError:
                    raise
                except Exception as e:
                    logger.error("Failed to process %s: %s", f_path.name, e)
                    logger.debug("Failure details for %s", f_path.name, exc_info=True)
                    res = ProcessingResult.failure(f_path.name, e)
                if config.mode == "evaluate":
                    # Record the engine that actually produced the metadata:
                    # vision fallback results carry the vision provider/model.
                    # A logging failure is reported but must not discard the
                    # file's real result or abort sibling workers.
                    try:
                        if getattr(res, "used_vision", False):
                            log_provider = getattr(processor, "vision_provider", provider)
                            log_model = getattr(processor, "vision_model", model or "unknown")
                        else:
                            log_provider = provider
                            log_model = model or "unknown"
                        await log_evaluation_result(
                            f_path,
                            log_provider,
                            log_model,
                            res.metadata if res.success else None,
                            error=None if res.success else res.error,
                        )
                    except Exception as e:
                        logger.error("Failed to log evaluation result for %s: %s", f_path.name, e)
                        logger.debug(
                            "Evaluation-log failure details for %s", f_path.name, exc_info=True
                        )

                # Progress bookkeeping is also best-effort. Keep the display
                # update separate from task advancement so a Rich failure
                # cannot stop the bar from advancing.
                try:
                    status_display.update(res)
                except Exception as e:
                    logger.error("Failed to update status for %s: %s", f_path.name, e)
                    logger.debug("Status update details for %s", f_path.name, exc_info=True)
                try:
                    progress.advance(main_task)
                    if progress_tracker is not None:
                        progress_tracker["processed"] = status_display.processed
                except Exception as e:
                    logger.error("Failed to update progress for %s: %s", f_path.name, e)
                    logger.debug("Progress update details for %s", f_path.name, exc_info=True)

                return res

        pending_tasks = [asyncio.ensure_future(_process_task(f)) for f in file_paths]
        return await asyncio.gather(*pending_tasks)


def _print_final_summary(results: list[ProcessingResult], is_dry_run: bool = False) -> None:
    """Print the final static summary card to the terminal."""
    if is_dry_run:
        table = Table(title=orch_msg.Summary.DRY_RUN_TABLE_TITLE)
        table.add_column(orch_msg.Summary.DRY_RUN_COL_ORIGINAL, style="cyan")
        table.add_column(orch_msg.Summary.DRY_RUN_COL_TARGET, style="green")
        table.add_column(orch_msg.Summary.DRY_RUN_COL_CATEGORY, style="magenta")
        table.add_column(orch_msg.Summary.DRY_RUN_COL_STATUS, style="bold")

        for r in results:
            orig_name = r.original_name or r.name or orch_msg.Summary.VALUE_UNKNOWN
            dest_name = (
                r.file_path.name if r.file_path else (r.name or orch_msg.Summary.VALUE_SKIPPED)
            )
            cat = r.category or orch_msg.Summary.VALUE_NO_CATEGORY
            # Dynamic strings (file names, error text) are passed as plain
            # Text renderables: brackets display verbatim and a markup-like
            # error string can never raise MarkupError and abort the command.
            status = (
                Text(orch_msg.Summary.STATUS_READY, style="green")
                if r.success
                else Text(str(r.error or orch_msg.Summary.STATUS_FAILED_WORD), style="red")
            )
            table.add_row(
                Text(str(orig_name)),
                Text(str(dest_name)),
                Text(str(cat)),
                status,
            )

        console.print()
        console.print(table)
        console.print()

    success_count = sum(1 for r in results if r.success)
    error_count = len(results) - success_count

    summary_table = Table.grid(padding=(0, 1))
    summary_table.add_column(justify="left", style="white")
    summary_table.add_column(justify="right", style="cyan")
    title_suffix = " (DRY-RUN)" if is_dry_run else ""
    summary_table.add_row(
        orch_msg.Summary.SUCCESS_BADGE, orch_msg.Summary.SUCCESS_COUNT.format(success_count)
    )
    if error_count > 0:
        summary_table.add_row(
            orch_msg.Summary.FAILED_BADGE, orch_msg.Summary.FAILED_COUNT.format(error_count)
        )

    console.print()
    console.print(
        Panel(
            summary_table,
            title=f"{orch_msg.Summary.TITLE}{title_suffix}",
            border_style="yellow" if is_dry_run else ("green" if error_count == 0 else "yellow"),
            padding=(1, 2),
            expand=False,
        )
    )

    if error_count > 0 and not is_dry_run:
        # In non-dry-run modes there is no per-file results table, so without
        # this table the failure reasons would surface only in the stderr log
        # stream, which is easy to miss under the Live progress display.
        failures_table = Table(title=orch_msg.Summary.FAILURES_TITLE, expand=False)
        failures_table.add_column(orch_msg.Summary.FAILURES_FILE_HEADER, style="cyan")
        failures_table.add_column(orch_msg.Summary.FAILURES_ERROR_HEADER, style="bold")

        for r in results:
            if r.success:
                continue
            file_name = (
                r.original_name
                or r.name
                or (r.file_path.name if r.file_path else None)
                or orch_msg.Summary.VALUE_UNKNOWN
            )
            error_text = _shorten_error_message(str(r.error or orch_msg.Summary.STATUS_FAILED_WORD))
            failures_table.add_row(Text(str(file_name)), Text(error_text, style="red"))

        console.print()
        console.print(failures_table)
        console.print()


async def _close_llm_engines(processor: BookProcessor) -> None:
    """Release the HTTP clients of every engine the pipeline built.

    Best-effort: a failing close must not mask the pipeline's own outcome.
    Identity-deduplicated: when vision shares the text engine's provider and
    model, ``setup_engines`` reuses the same ``LLMEngine`` instance, so the
    set here collapses both references into a single close.
    """
    vision_engine = getattr(processor.visual_processor, "llm_engine", None)
    engines = {processor.llm_engine, vision_engine} - {None}
    for engine in engines:
        aclose = getattr(engine, "aclose", None)
        if aclose is None:
            continue
        try:
            await aclose()
        except Exception as e:  # teardown must not raise
            logger.debug("Failed to close LLM engine client: %s", e)


async def run_pipeline(
    root_dir: Path,
    provider: str,
    model: str | None = None,
    config: ProcessingConfig | None = None,
    progress_tracker: dict[str, int] | None = None,
) -> list[ProcessingResult]:
    """Core processing pipeline orchestration.

    Headless-friendly: ``config`` may be a plain ``ProcessingConfig`` — the
    pipeline reads no settings singleton at call time; every knob (engine
    construction, benchmark sampling) arrives through ``config``, whose
    settings-derived values are populated exclusively by
    ``ProcessingConfig.from_app_settings``. Callers wanting settings defaults
    build their config through that classmethod.
    """
    if config is None:
        config = ProcessingConfig()

    # Every file moved by this pipeline shares one undo run id, so a later
    # `renai undo` reverts exactly this run (issue #243).
    begin_undo_run()

    # 1. Setup
    _ocr_engine, _llm_engine, processor = await setup_engines(
        provider,
        model,
        config,
    )

    try:
        # Per-run buffer: stale entries from an interrupted earlier run in the
        # same process must never leak into this run's log.
        _eval_log_buffer.clear()

        await processor.setup_move_folders(root_dir)

        # 2. Collection (KeyboardInterrupt propagates to the CLI, which owns exit UX).
        # The directory walk is blocking I/O (rglob over potentially large or
        # network trees), so it runs off the event loop like every other
        # filesystem step in the pipeline. The stop event lets a cancelled run
        # break the worker out instead of blocking shutdown until the walk ends.
        stop_event = threading.Event()
        try:
            file_paths = await asyncio.to_thread(
                collect_files,
                root_dir,
                processor,
                config.recursive,
                config.rename_images,
                stop_event,
            )
        except asyncio.CancelledError:
            stop_event.set()
            raise
        if progress_tracker is not None:
            progress_tracker["total"] = len(file_paths)

        console.print()

        # 3. Execution Loop
        results = await _execute_processing_loop(
            processor,
            file_paths,
            provider,
            model,
            config,
            progress_tracker=progress_tracker,
        )

        # 4. Final Summary Card (Static, will stay in terminal history)
        if not config.benchmark and results:
            _print_final_summary(results, is_dry_run=config.dry_run)

        return results
    finally:
        # Flushing in `finally` guarantees buffered evaluation entries reach
        # disk even on KeyboardInterrupt or an unexpected mid-loop error.
        await _flush_eval_log()
        await _close_llm_engines(processor)


async def _run_benchmark_mode(
    processor: BookProcessor,
    file_paths: list[Path],
    status_display: StatusDisplay,
    live: Live,
    progress: Progress | None = None,
    main_task: TaskID | None = None,
    sample_count: int = 3,
) -> None:
    """Run PDF extraction benchmark across multiple libraries."""
    # Derived from the extractor registry (SSoT) so a new backend is
    # benchmarked automatically instead of being silently skipped.
    extractors_to_test = EXTRACTOR_NAMES
    benchmark_data = []
    if sample_count < len(file_paths):
        logger.info(
            "Benchmarking on the first %d of %d files (benchmark_sample_count)",
            sample_count,
            len(file_paths),
        )
        file_paths = file_paths[:sample_count]

    if progress is not None and main_task is not None:
        progress.update(main_task, total=len(extractors_to_test) * len(file_paths))

    for ext_name in extractors_to_test:
        status_display.reset_counters()
        bench_msg = Text.from_markup(orch_msg.Benchmark.TESTING.format(escape(ext_name)))
        status_display.update(bench_msg)

        processor.swap_extractor(ext_name)

        start_t = time.perf_counter()
        success_count = 0

        for f_path in file_paths:
            extracted = await processor.benchmark_extract(f_path)
            if extracted:
                success_count += 1
            status_display.update(
                ProcessingResult(
                    success=extracted,
                    name=f_path.name,
                    original_name=f_path.name,
                )
            )
            if progress is not None and main_task is not None:
                progress.advance(main_task)

        duration = time.perf_counter() - start_t
        benchmark_data.append(
            {
                "extractor": ext_name,
                "time": f"{duration:.2f}s",
                "success": f"{success_count}/{len(file_paths)}",
            }
        )
        status_display.update(
            Text.from_markup(orch_msg.Benchmark.COMPLETED.format(escape(ext_name), duration))
        )

    # Show Benchmark Result Table outside live
    live.stop()
    bench_table = Table(title=orch_msg.Benchmark.TABLE_TITLE)
    bench_table.add_column("Extractor", style="cyan")
    bench_table.add_column("Time", style="magenta")
    bench_table.add_column("Success Rate", style="green")

    for data in benchmark_data:
        bench_table.add_row(data["extractor"], data["time"], data["success"])

    console.print("\n")
    console.print(bench_table)
    console.print("\n")


async def run_evaluation_pipeline(
    root_dir: Path,
    provider_filter: str | None = None,
    workers: int = 4,
) -> None:
    """Run evaluation for multiple models asynchronously."""
    target_models = _resolve_target_models(provider_filter)

    if not target_models:
        console.print(orch_msg.Eval.NO_MODELS)
        return

    console.print(orch_msg.Eval.HEADER)
    console.print(orch_msg.Eval.TARGET.format(escape(str(root_dir))))
    console.print(orch_msg.Eval.MODEL_COUNT.format(len(target_models)))

    all_eval_results: dict[str, list[ProcessingResult]] = {}

    for provider, model_name in target_models:
        console.print(orch_msg.Eval.PER_PROVIDER.format(escape(provider), escape(model_name)))

        try:
            results = await run_pipeline(
                root_dir=root_dir,
                provider=provider,
                model=model_name,
                config=ProcessingConfig.from_app_settings(
                    mode="evaluate",
                    workers=workers,
                    recursive=False,
                    fallback_mode=FallbackMode.OCR,
                    # Evaluate must never quarantine or relocate files, regardless
                    # of settings: from_app_settings derives skip_ocr_checks from
                    # skip_needs_ocr, so both quarantine knobs are forced off here
                    # (BookProcessor re-enforces the same invariants, issue #245).
                    move_scan_failures=False,
                    skip_ocr_checks=False,
                ),
            )
        except ConfigurationError as exc:
            console.print(
                Text.assemble(
                    ("Skipping ", "yellow"),
                    (f"{provider}/{model_name}", "bold yellow"),
                    (f": {exc}", "red"),
                )
            )
            all_eval_results[f"{provider}/{model_name}"] = []
            continue
        all_eval_results[f"{provider}/{model_name}"] = results
        console.print(orch_msg.Eval.RESULTS_LOGGED.format(escape(str(EVAL_LOG_FILE))))

    _print_evaluation_summary(all_eval_results)


def _resolve_target_models(provider_filter: str | None) -> list[tuple[str, str]]:
    """Resolve configured models to a list of (provider, model_name) pairs."""
    target_models: list[tuple[str, str]] = []
    if provider_filter:
        models = load_eval_models(provider_filter)
        for m in models:
            target_models.append((provider_filter, m))
    else:
        all_models = load_all_eval_models()
        for prov, models in all_models.items():
            for m in models:
                target_models.append((prov, m))
    return target_models


def _print_evaluation_summary(all_eval_results: dict[str, list[ProcessingResult]]) -> None:
    """Group and print evaluation comparison tables for each file."""
    from collections import defaultdict

    file_map = defaultdict(list)
    for model_key, results in all_eval_results.items():
        for res in results:
            if res.file_path:
                file_map[res.file_path.name].append((model_key, res))

    if not file_map:
        return

    console.print(orch_msg.Eval.COMPARISON_TITLE)
    for file_name, runs in file_map.items():
        table = Table(
            title=Text.assemble(("File: ", "bold"), (file_name, "cyan")),
            show_header=True,
            header_style="bold magenta",
            border_style="dim",
        )
        table.add_column("Model/Provider", style="yellow")
        table.add_column("Status", justify="center")
        table.add_column("Extracted Title")
        table.add_column("Author")
        table.add_column("Category")
        table.add_column("Year", justify="center")

        for model_key, res in runs:
            status = Text("SUCCESS", style="green") if res.success else Text("FAILED", style="red")
            title_cell = Text("")
            author_cell = Text("")
            category_cell = Text("")
            year_cell = Text("")

            if res.success and res.metadata:
                title_cell = Text(str(res.metadata.get("title") or "")[:40])
                author_cell = Text(str(res.metadata.get("author") or "")[:30])
                category_cell = Text(str(res.metadata.get("category") or "")[:20])
                year_cell = Text(str(res.metadata.get("year") or ""))
            elif res.error:
                title_cell = Text(f"Error: {res.error}"[:40], style="dim red")

            # LLM-derived metadata and error strings go in as plain Text so
            # markup-lookalike content renders verbatim (issue #254).
            table.add_row(
                Text(str(model_key)),
                status,
                title_cell,
                author_cell,
                category_cell,
                year_cell,
            )
        console.print(table)
        console.print()
