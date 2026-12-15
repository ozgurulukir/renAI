"""Smoke test pinning the ``collect_files`` processor contract for the benchmark script.

``scripts/benchmark_script.py`` drives the real ``collect_files`` with a
hand-rolled ``MockProcessor``. When the processor interface grew a
``quarantine_contains`` query (#364), the script crashed at runtime and no
test noticed because nothing exercised it. This test builds ``MockProcessor``
exactly as the script does and runs ``collect_files`` over a small tree, so
the next interface drift fails here instead of in a manual benchmark run.

Scope: the in-process contract only. The script's standalone ``sys.path``
bootstrap (run as ``python scripts/benchmark_script.py`` from a shell) is
masked under pytest's ``pythonpath``, so standalone runnability is not
pinned here — only that ``MockProcessor`` satisfies every attribute
``collect_files`` queries, on both the default and ``rename_images`` paths.
"""

import importlib.util
import sys
from pathlib import Path

from renai.processors.orchestrator import collect_files
from renai.processors.text_extractor import SUPPORTED_EXTENSIONS

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "benchmark_script.py"


def _load_benchmark_module():
    spec = importlib.util.spec_from_file_location("benchmark_script_smoke", _SCRIPT)
    assert spec is not None and spec.loader is not None
    module = importlib.util.module_from_spec(spec)
    # Register before exec so dataclasses/type-hint lookups in the script
    # can resolve the module by name.
    sys.modules[spec.name] = module
    try:
        spec.loader.exec_module(module)
    finally:
        sys.modules.pop(spec.name, None)
    return module


def test_mock_processor_satisfies_collect_files_contract(tmp_path):
    """MockProcessor must expose every attribute collect_files queries."""
    module = _load_benchmark_module()
    processor = module.MockProcessor()

    # The mock tracks the production extension set, not a copied subset.
    assert processor.supported_extensions == SUPPORTED_EXTENSIONS
    assert processor.quarantine_contains(tmp_path / "anything.pdf") is False

    (tmp_path / "root_file.txt").touch()
    (tmp_path / "ignored.xyz").touch()
    (tmp_path / "photo.jpg").touch()
    sub_dir = tmp_path / "sub"
    sub_dir.mkdir()
    (sub_dir / "nested.pdf").touch()

    collected = collect_files(tmp_path, processor, recursive=True)
    assert set(collected) == {tmp_path / "root_file.txt", sub_dir / "nested.pdf"}

    # The rename_images branch queries the global image extensions instead.
    collected_images = collect_files(tmp_path, processor, recursive=True, rename_images=True)
    assert set(collected_images) == {
        tmp_path / "root_file.txt",
        tmp_path / "photo.jpg",
        sub_dir / "nested.pdf",
    }
