"""Extraction benchmark mode for the processing pipeline."""

from __future__ import annotations

import logging
import time
from typing import TYPE_CHECKING

from rich.markup import escape
from rich.table import Table
from rich.text import Text

from renai.extractors import EXTRACTOR_NAMES
from renai.messages import orchestrator as orch_msg
from renai.models import ProcessingResult

if TYPE_CHECKING:
    from pathlib import Path

    from rich.console import Console
    from rich.live import Live
    from rich.progress import Progress, TaskID

    from renai.processors.book import BookProcessor
    from renai.processors.terminal_ui import StatusDisplay

logger = logging.getLogger(__name__)


async def run_benchmark_mode(
    processor: BookProcessor,
    file_paths: list[Path],
    status_display: StatusDisplay,
    live: Live,
    *,
    console: Console,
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

    # Show Benchmark Result Table outside live.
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
