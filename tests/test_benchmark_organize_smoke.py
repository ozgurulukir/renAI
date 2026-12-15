"""Subprocess smoke tests for ``scripts/benchmark_organize.py`` (#377).

The script bootstraps ``src/`` onto ``sys.path`` itself so it can run
standalone. The bootstrap must resolve ``src/`` from ``__file__`` (like
``benchmark_script.py``, #374), not from the cwd: resolving from cwd both
fails from an unrelated directory and would put an attacker-controlled
``src/renai/...`` under the cwd at ``sys.path[0]``.

These tests run the script's import path in a fresh interpreter from an
unrelated cwd. ``-S`` skips site processing, so the editable install's
``.pth`` (which normally puts ``src/`` on ``sys.path``) is never read;
``PYTHONPATH`` supplies only site-packages (third-party deps). The
``sys.path`` bootstrap in the script is then the only way ``renai``
resolves. Under a non-editable install ``renai`` also lives in purelib,
so the subprocess prints ``renai.__file__`` and the standalone test
asserts it resolves under this repo's ``src/``. Import-only (no
``__main__`` run) for the original pins: the benchmark itself writes
large temp files and is not exercised here. Direct-invocation coverage
(#382) additionally runs the script by relative (``scripts/...``,
``./scripts/...``) and symlinked argv paths with ``--help``, which exits
after the imports so no benchmark files are written, plus a
copied-out-of-tree run pinning the bootstrap guard's clear failure.
"""

import os
import shutil
import subprocess
import sys
import sysconfig
from pathlib import Path

_REPO_ROOT = Path(__file__).resolve().parent.parent
_SCRIPT = _REPO_ROOT / "scripts" / "benchmark_organize.py"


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


def _run_import_in_subprocess(cwd: Path) -> subprocess.CompletedProcess:
    code = (
        "import importlib.util, sys\n"
        f"spec = importlib.util.spec_from_file_location('bench_org', {str(_SCRIPT)!r})\n"
        "module = importlib.util.module_from_spec(spec)\n"
        "sys.modules['bench_org'] = module\n"
        "spec.loader.exec_module(module)\n"
        "import renai\n"
        "print('import-ok')\n"
        "print(f'renai-file:{renai.__file__}')\n"
    )
    return _run_in_subprocess(["-c", code], cwd=cwd, home=cwd)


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


def test_benchmark_organize_imports_standalone_in_subprocess(tmp_path):
    """The script imports ``renai`` from an unrelated cwd (#377)."""
    result = _run_import_in_subprocess(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "import-ok" in result.stdout
    _assert_renai_imported_from_repo_src(result)


def test_benchmark_organize_does_not_import_renai_from_cwd(tmp_path):
    """A ``src/renai`` planted under the cwd must not shadow the real package."""
    fake_package = tmp_path / "src" / "renai"
    fake_package.mkdir(parents=True)
    (fake_package / "__init__.py").write_text("print('ATTACKER-RENAI-LOADED')\n")

    result = _run_import_in_subprocess(tmp_path)

    assert result.returncode == 0, result.stderr
    assert "import-ok" in result.stdout
    _assert_renai_imported_from_repo_src(result)
    assert "ATTACKER-RENAI-LOADED" not in result.stdout + result.stderr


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
    # benchmark runs (and writes ~200 MB of temp files) yet still exits 0.
    assert "Setting up files" not in result.stdout


def test_benchmark_organize_direct_invocation_relative_help(tmp_path):
    """``python scripts/benchmark_organize.py --help`` resolves ``src/`` (#382)."""
    result = _run_in_subprocess(
        ["scripts/benchmark_organize.py", "--help"], cwd=_REPO_ROOT, home=tmp_path
    )
    _assert_help_output(result)


def test_benchmark_organize_direct_invocation_relative_short_help(tmp_path):
    """``python scripts/benchmark_organize.py -h`` resolves ``src/`` (#382)."""
    result = _run_in_subprocess(
        ["scripts/benchmark_organize.py", "-h"], cwd=_REPO_ROOT, home=tmp_path
    )
    _assert_help_output(result)


def test_benchmark_organize_direct_invocation_dot_relative_help(tmp_path):
    """``python ./scripts/benchmark_organize.py --help`` resolves ``src/`` (#382)."""
    result = _run_in_subprocess(
        ["./scripts/benchmark_organize.py", "--help"], cwd=_REPO_ROOT, home=tmp_path
    )
    _assert_help_output(result)


def test_benchmark_organize_direct_invocation_symlink_help(tmp_path):
    """``Path(__file__).resolve()`` follows a symlink to the real script (#382)."""
    link = tmp_path / "benchmark_organize_link.py"
    link.symlink_to(_SCRIPT)

    result = _run_in_subprocess([str(link), "--help"], cwd=tmp_path, home=tmp_path)
    _assert_help_output(result)


def test_benchmark_organize_copied_out_of_tree_fails_with_clear_message(tmp_path):
    """A copy outside the repo tree fails with the bootstrap guard message (#382)."""
    copied = tmp_path / "benchmark_organize_copy.py"
    shutil.copy(_SCRIPT, copied)

    result = _run_in_subprocess([str(copied), "--help"], cwd=tmp_path, home=tmp_path)

    assert result.returncode == 1
    assert "expected renai source" in result.stderr
    assert "does not exist" in result.stderr
    assert "ModuleNotFoundError" not in result.stderr
    assert "Traceback" not in result.stderr


def test_benchmark_organize_copied_with_empty_sibling_src_fails_with_clear_message(tmp_path):
    """A copy beside an empty ``src/`` fails with the bootstrap guard message (#382)."""
    scripts_dir = tmp_path / "scripts"
    scripts_dir.mkdir()
    (tmp_path / "src").mkdir()
    copied = scripts_dir / "benchmark_organize.py"
    shutil.copy(_SCRIPT, copied)

    result = _run_in_subprocess([str(copied), "--help"], cwd=tmp_path, home=tmp_path)

    assert result.returncode == 1
    assert "expected renai source" in result.stderr
    assert "does not exist" in result.stderr
    assert "ModuleNotFoundError" not in result.stderr
    assert "Traceback" not in result.stderr
