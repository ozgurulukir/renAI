"""Per-run evaluation-log buffering and batched persistence.

The buffer and its lock live on an :class:`EvaluationLog` instance rather than
as module globals, so concurrent or repeated programmatic pipeline runs cannot
inherit stale entries or share a lock bound to a dead event loop.

Persistence contract: in-process serialization is via the per-loop/per-file
write lock, and each flushed batch is appended as a single buffered payload
write, so a typically-sized batch never interleaves with another process's
batch on local filesystems (batches larger than the write buffer may split;
see ``docs/CACHING_STRATEGY.md``). Cross-process ordering of batches is
unspecified, and network filesystems make no guarantees.
"""

import asyncio
import json
import logging
import threading
import weakref
from pathlib import Path
from typing import Any

from renai.config.constants import EVAL_LOG_FILE

logger = logging.getLogger(__name__)

EVAL_LOG_BATCH_SIZE = 50

# Per-event-loop, per-file write locks shared by every EvaluationLog pointed at
# the same file. Concurrent pipeline runs must not interleave JSONL writes, but
# a lock is tied to the loop that created it, so finished loops are collected.
_file_locks: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, dict[Path, asyncio.Lock]] = (
    weakref.WeakKeyDictionary()
)
_file_locks_guard = threading.Lock()


def _file_lock(log_file: Path) -> asyncio.Lock:
    loop = asyncio.get_running_loop()
    key = log_file.resolve()
    with _file_locks_guard:
        by_file = _file_locks.setdefault(loop, {})
        lock = by_file.get(key)
        if lock is None:
            lock = asyncio.Lock()
            by_file[key] = lock
        return lock


class EvaluationLog:
    """Owns one run's buffered evaluation rows, lock, and flush operation."""

    def __init__(
        self,
        log_file: Path | str | None = None,
        batch_size: int = EVAL_LOG_BATCH_SIZE,
    ) -> None:
        self._buffer: list[dict[str, Any]] = []
        self._log_file = Path(log_file) if log_file is not None else Path(EVAL_LOG_FILE)
        self._batch_size = batch_size
        # Locks are resolved per running loop by ``lock()`` so repeated
        # asyncio.run calls cannot reuse a lock bound to a dead loop.

    @property
    def buffer(self) -> list[dict[str, Any]]:
        """The pending rows (exposed for diagnostics and tests)."""
        return self._buffer

    @property
    def log_file(self) -> Path:
        """Destination file for flushed rows."""
        return self._log_file

    def lock(self) -> asyncio.Lock:
        """The shared write lock for this file on the running loop."""
        return _file_lock(self._log_file)

    async def log(
        self,
        file_path: Path,
        provider: str,
        model: str,
        metadata: Any,
        error: str | None = None,
    ) -> None:
        """Buffer one evaluation row, flushing when the batch is full."""
        entry = {
            "file": file_path.name,
            "provider": provider,
            "model": model,
            "metadata": metadata,
            "error": error,
        }
        async with self.lock():
            self._buffer.append(entry)
            if len(self._buffer) >= self._batch_size:
                await self._flush_locked()

    async def flush(self) -> None:
        """Write all buffered rows in one I/O operation under the lock."""
        async with self.lock():
            await self._flush_locked()

    async def _flush_locked(self) -> None:
        """Flush assuming the caller already holds the lock (not reentrant)."""
        if not self._buffer:
            return
        entries = self._buffer.copy()
        self._buffer.clear()
        try:

            def _write() -> None:
                payload = "".join(json.dumps(entry, ensure_ascii=False) + "\n" for entry in entries)
                with self._log_file.open("a", encoding="utf-8") as f:
                    f.write(payload)

            await asyncio.to_thread(_write)
        except Exception as e:
            logger.error(f"Failed to flush evaluation log: {e}")
