"""Rich rendering for pipeline status, summaries, and comparison tables.

Rendering takes its ``Console`` explicitly so the orchestrator owns the single
console instance and callers can substitute a recording console in tests.
"""

from rich.console import Console, Group
from rich.panel import Panel
from rich.progress import Progress
from rich.table import Table
from rich.text import Text

from renai.config.constants import MAX_DISPLAY_NAME_LENGTH, MAX_RECENT_ACTIVITIES
from renai.messages import orchestrator as orch_msg
from renai.models import ProcessingResult

# Cap per-file error text in the summary failure table: raw API error payloads
# can run to hundreds of characters, and the reason line must stay scannable.
_FAILURE_ERROR_MAX_LEN = 300


def _shorten_error_message(message: str, max_len: int = _FAILURE_ERROR_MAX_LEN) -> str:
    """Collapse an error message to a single scannable line for the summary."""
    text = " ".join(message.split())
    if len(text) <= max_len:
        return text
    return text[:max_len].rstrip() + orch_msg.Summary.FAILURES_ERROR_SUFFIX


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


def print_final_summary(
    results: list[ProcessingResult],
    is_dry_run: bool = False,
    *,
    console: Console,
) -> None:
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


def print_evaluation_summary(
    all_eval_results: dict[str, list[ProcessingResult]],
    *,
    console: Console,
) -> None:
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
