"""Smoke test pinning the ``collect_files`` processor contract for the benchmark script.

``scripts/benchmark_script.py`` drives the real ``collect_files`` with a
hand-rolled ``MockProcessor``. When the processor interface grew a
``quarantine_contains`` query (#364), the script crashed at runtime and no
test noticed because nothing exercised it. This test builds ``MockProcessor``
exactly as the script does and runs ``collect_files`` over a small tree, so
the next interface drift fails here instead of in a manual benchmark run.
"""

import importlib.util
from pathlib import Path

from renai.processors.orchestrator import collect_files

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "benchmark_script.py"


def _load_benchmark_module():
    spec = importlib.util.spec_from_file_location("benchmark_script_smoke", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def test_mock_processor_satisfies_collect_files_contract(tmp_path):
    """MockProcessor must expose every attribute collect_files queries."""
    module = _load_benchmark_module()
    processor = module.MockProcessor()

    assert processor.supported_extensions == {".pdf", ".epub", ".mobi", ".docx", ".txt", ".md"}
    assert processor.quarantine_contains(tmp_path / "anything.pdf") is False

    (tmp_path / "root_file.txt").touch()
    (tmp_path / "ignored.xyz").touch()
    sub_dir = tmp_path / "sub"
    sub_dir.mkdir()
    (sub_dir / "nested.pdf").touch()

    collected = collect_files(tmp_path, processor, recursive=True)

    assert set(collected) == {tmp_path / "root_file.txt", sub_dir / "nested.pdf"}
