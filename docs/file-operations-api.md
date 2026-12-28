# File Operations API

This reference documents the exception contract of the file-ops helpers exported from `renai`
and `renai.file_ops`.

> Return to the [README](https://github.com/ozgurulukir/renAI/blob/main/README.md) or browse the [Documentation Index](index.md).

## Exported helpers

```python
from renai import safe_copy_file, safe_move_file  # or: from renai.file_ops import ...
```

- `safe_move_file(source, dest, *, ...)` — move a file after duplicate detection,
  root-boundary checks, and dry-run gating. Records an undo entry.
- `safe_copy_file(source, dest, *, ...)` — copy a file with the same safety checks.
  The source stays in place, so no undo entry is recorded.

Both return the final destination `Path`: the requested path, or a collision-free sibling
when a same-named file already exists. For copies, an identical destination is returned
without transferring anything. Moves never leave the source behind: a same-content
destination resolves to a unique sibling so the input folder is always drained (#285).

## Exception contract

Pre-flight failures are `renai.exceptions.RenAIError` subclasses, so pipeline callers can catch
one hierarchy; transfer errors are re-raised unchanged. `FileOperationError` is **not** an
`OSError`; the missing-source case is therefore represented by a subclass that is both.

| Condition | Raised exception | Also catchable as | `file_path` |
| :--- | :--- | :--- | :---: |
| Source does not exist | `MissingSourceError` | `FileNotFoundError`, `OSError` | Source path |
| Escapes `root_dir` / `source_root` | `FileOperationError` | `RenAIError` | — |
| Undo entry cannot be recorded | `FileOperationError` | `RenAIError` | — |
| Underlying transfer fails | Original OS exception | — | — |

`MissingSourceError.file_path` always holds the missing source path, so log analysis can
classify the failure. Transfer errors are re-raised unchanged; they are not wrapped.

## Compatibility decision

`MissingSourceError` subclasses both `FileOperationError` and `FileNotFoundError`, so existing
downstream code that catches `FileNotFoundError` or `OSError` keeps working. No deprecation
period is needed for those callers. New code should catch `FileOperationError` (or
`RenAIError`) to cover every file-op failure, including boundary and undo failures that have
no builtin equivalent.

```python
from renai import safe_move_file
from renai.exceptions import FileOperationError

try:
    safe_move_file(source, dest, root_dir=out_dir)
except FileNotFoundError as exc:
    # Still works: a missing source is a MissingSourceError.
    print("missing source", exc.file_path)
except FileOperationError as exc:
    # Covers missing sources, boundary violations, and undo failures.
    print("file operation failed", exc)
```

## Root boundaries and dry runs

Pass `root_dir` to constrain the destination and `source_root` to constrain the source. Both
are checked with `ensure_within_root` before any filesystem work, so a traversal attempt fails
even in `dry_run=True` mode. Dry runs return the would-be destination without touching the
filesystem.

## Undo journal

`safe_move_file` records an undo entry before the transfer and removes it if the transfer
fails, so a reported move is always undoable. The journal lives inside the cache directory
(`<cache_dir>/undo_journal.jsonl`) and is scoped by run ID. See the
[CLI Reference](cli-reference.md) for `renai undo`.
