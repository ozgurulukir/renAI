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
Direct-invocation coverage (#382) additionally runs the script by relative
(``scripts/...``, ``./scripts/...``) and symlinked argv paths with
``--help``, which exits after the imports so no benchmark tree is created,
plus a copied-out-of-tree run pinning the bootstrap guard's clear failure.
"""

import importlib.util
import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

from renai.processors.orchestrator import collect_files
from renai.processors.text_extractor import SUPPORTED_EXTENSIONS

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _REPO_ROOT / "scripts" / "benchmark_script.py"


def _run_in_subprocess(args, cwd: Path, home: Path) -> subprocess.CompletedProcess:
    """Run the interpreter under ``-S`` with site-packages-only ``PYTHONPATH``.

    ``-S`` skips site processing, so the editable install's ``.pth`` is
    never read and the script's own ``sys.path`` bootstrap is the only way
    ``renai`` resolves (#382 direct-invocation / copied-script tests).
    """
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
    paths = sysconfig.get_paths()
    pythonpath: list[str] = []
    for key in ("purelib", "platlib"):
        value = paths.get(key)
        if value and value not in pythonpath:
            pythonpath.append(value)
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    env["HOME"] = str(home)
    return subprocess.run(
        [sys.executable, "-S", *args],
        check=False,
        cwd=cwd,
        env=env,
        capture_output=True,
        text=True,
        timeout=30,
    )


def _assert_renai_imported_from_repo_src(result: subprocess.CompletedProcess) -> None:
    """Assert the subprocess imported ``renai`` from this repo's ``src/``."""
    prefix = "renai-file:"
    renai_file_line = next(
        (line for line in result.stdout.splitlines() if line.startswith(prefix)),
        "",
    )
    assert renai_file_line, result.stdout
    renai_file = Path(renai_file_line.removeprefix(prefix)).resolve()
    repo_src = _REPO_ROOT / "src"
    assert renai_file.is_relative_to(repo_src), (
        f"renai imported from {renai_file}, expected under {repo_src}"
    )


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
    code = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('bench', {str(_SCRIPT)!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules['bench'] = module\n"
        "spec.loader.exec_module(module)\n"
        "import renai\n"
        "print('import-ok')\n"
        "print(f'renai-file:{renai.__file__}')\n"
    )
    result = _run_in_subprocess(["-c", code], cwd=tmp_path, home=tmp_path)

    assert result.returncode == 0, result.stderr
    assert "import-ok" in result.stdout
    _assert_renai_imported_from_repo_src(result)


def _assert_help_output(result: subprocess.CompletedProcess) -> None:
    """``--help`` exits 0 after the bootstrap, without running the benchmark.

    Assumes an editable install: under ``-S`` the ``.pth`` is skipped so
    CI (editable) pins the bootstrap; under a non-editable install
    purelib could satisfy the import vacuously — the import tests'
    ``renai.__file__`` assertion is the pin there.
    """
    assert result.returncode == 0, result.stderr
    assert "Usage:" in result.stdout
    # Marker absence is load-bearing: if --help handling regresses, the
    # benchmark runs (and builds a 55k-file tree) yet still exits 0.
    assert "Collected 55000" not in result.stdout


def test_benchmark_script_direct_invocation_relative_help(tmp_path):
    """``python scripts/benchmark_script.py --help`` resolves ``src/`` (#382)."""
    result = _run_in_subprocess(
        ["scripts/benchmark_script.py", "--help"], cwd=_REPO_ROOT, home=tmp_path
    )
    _assert_help_output(result)


def test_benchmark_script_direct_invocation_relative_short_help(tmp_path):
    """``python scripts/benchmark_script.py -h`` resolves ``src/`` (#382)."""
    result = _run_in_subprocess(
        ["scripts/benchmark_script.py", "-h"], cwd=_REPO_ROOT, home=tmp_path
    )
    _assert_help_output(result)


def test_benchmark_script_direct_invocation_dot_relative_help(tmp_path):
    """``python ./scripts/benchmark_script.py --help`` resolves ``src/`` (#382)."""
    result = _run_in_subprocess(
        ["./scripts/benchmark_script.py", "--help"], cwd=_REPO_ROOT, home=tmp_path
    )
    _assert_help_output(result)


def test_benchmark_script_direct_invocation_symlink_help(tmp_path):
    """``Path(__file__).resolve()`` follows a symlink to the real script (#382)."""
    link = tmp_path / "benchmark_script_link.py"
    link.symlink_to(_SCRIPT)

    result = _run_in_subprocess([str(link), "--help"], cwd=tmp_path, home=tmp_path)
    _assert_help_output(result)


def test_benchmark_script_copied_out_of_tree_fails_with_clear_message(tmp_path):
    """A copy outside the repo tree fails with the bootstrap guard message (#382)."""
    copied = tmp_path / "benchmark_script_copy.py"
    shutil.copy(_SCRIPT, copied)

    result = _run_in_subprocess([str(copied), "--help"], cwd=tmp_path, home=tmp_path)

    assert result.returncode == 1
    assert "expected renai source" in result.stderr
    assert "does not exist" in result.stderr
    assert "ModuleNotFoundError" not in result.stderr
    assert "Traceback" not in result.stderr


def test_benchmark_script_copied_with_empty_sibling_src_fails_with_clear_message(tmp_path):
    """A copy beside an empty ``src/`` fails with the bootstrap guard message (#382)."""
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (tmp_path / "src").mkdir()
    copied = scripts_dir / "benchmark_script.py"
    shutil.copy(_SCRIPT, copied)

    result = _run_in_subprocess([str(copied), "--help"], cwd=tmp_path, home=tmp_path)

    assert result.returncode == 1
    assert "expected renai source" in result.stderr
    assert "does not exist" in result.stderr
    assert "ModuleNotFoundError" not in result.stderr
    assert "Traceback" not in result.stderr
