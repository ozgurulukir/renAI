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
``__main__`` run): the benchmark itself writes large temp files and is
not exercised here.
"""

import os
import subprocess
import sys
import sysconfig
from pathlib import Path

_SCRIPT = Path(__file__).resolve().parent.parent / "scripts" / "benchmark_organize.py"


def _run_import_in_subprocess(cwd: Path) -> subprocess.CompletedProcess:
    env = {k: v for k, v in os.environ.items() if k not in {"PYTHONPATH", "PYTHONHOME"}}
    paths = sysconfig.get_paths()
    pythonpath: list[str] = []
    for key in ("purelib", "platlib"):
        value = paths.get(key)
        if value and value not in pythonpath:
            pythonpath.append(value)
    env["PYTHONPATH"] = os.pathsep.join(pythonpath)
    env["HOME"] = str(cwd)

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
    return subprocess.run(
        [sys.executable, "-S", "-c", code],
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
    repo_src = Path(__file__).resolve().parent.parent / "src"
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
