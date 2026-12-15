"""Smoke test pinning the ``collect_files`` processor contract for the benchmark script.

``scripts/benchmark_script.py`` drives the real ``collect_files`` with a
hand-rolled ``MockProcessor``. When the processor interface grew a
``quarantine_contains`` query (#364), the script crashed at runtime and no
test noticed because nothing exercised it. This test builds ``MockProcessor``
exactly as the script does and runs ``collect_files`` over a small tree, so
the next interface drift fails here instead of in a manual benchmark run.

Scope: the in-process contract only, plus a subprocess import check
(#374) that defeats both pytest's ``pythonpath`` and the editable
install's ``.pth`` — either mask alone would hide a broken ``sys.path``
bootstrap. The subprocess test only pins that the script *imports*
standalone (bootstrap + imports); it does not run the benchmark.
"""

import importlib.util
import os
import subprocess
import sys
import sysconfig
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


def test_benchmark_script_imports_standalone_in_subprocess(tmp_path):
    """The script's bootstrap must make ``renai`` importable on its own (#374).

    Runs the script's import path in a fresh interpreter from an unrelated
    cwd. ``-S`` skips site processing, so the editable install's ``.pth``
    (which normally puts ``src/`` on ``sys.path``) is never read;
    ``PYTHONPATH`` supplies only site-packages (third-party deps). The
    ``sys.path`` bootstrap in ``scripts/benchmark_script.py`` is then the
    only way ``renai`` resolves — breaking it fails here while the
    in-process test above keeps passing under pytest's masks. Import-only
    (no ``__main__`` run): fast, hermetic, no benchmark tree created.
    """
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
    paths = sysconfig.get_paths()
    pythonpath: list[str] = []
    for key in ("purelib", "platlib"):
        value = paths.get(key)
        if value and value not in pythonpath:
            pythonpath.append(value)
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    env["HOME"] = str(tmp_path)

    code = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('bench', {str(_SCRIPT)!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules['bench'] = module\n"
        "spec.loader.exec_module(module)\n"
        "print('import-ok')\n"
    )
    result = subprocess.run(
        [sys.executable, "-S", "-c", code],
        check=False,
        cwd=tmp_path,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )

    assert result.returncode == 0, result.stderr
    assert "import-ok" in result.stdout
