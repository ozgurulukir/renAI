from dataclasses import dataclass
from pathlib import Path


@dataclass
class ProcessingResult:
    """Standardized result of a single file processing operation."""

    success: bool
    file_path: Path | None = None
    name: str | None = None
    original_name: str | None = None
    category: str | None = None
    file_hash: str | None = None
    metadata: dict | None = None  # To satisfy existing code/tests
    error: str | None = None
    used_vision: bool = False  # True when the vision engine produced the metadata

    @classmethod
    def failure(cls, name: str | None, error: str | BaseException) -> "ProcessingResult":
        """Build the canonical failure result used by the processor and orchestrator.

        Keeping this shape in one place stops the two catch-all paths from
        drifting apart (for example one gaining a field the summary relies on).
        """
        return cls(success=False, name=name, original_name=name, error=str(error))
