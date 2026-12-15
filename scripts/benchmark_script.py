# ruff: noqa: E402 -- renai imports intentionally follow the sys.path bootstrap below.
import sys
import tempfile
import time
from pathlib import Path

# Add src to path, resolved from this file so the script runs standalone
# from any cwd (pinned by tests/test_benchmark_script_smoke.py, #374).
# A copy moved outside the repo tree fails here with a clear message
# instead of a bare ModuleNotFoundError (#382).
_SRC_DIR = Path(__file__).resolve().parent.parent / "src"
if not (_SRC_DIR / "renai").is_dir():
    sys.exit(
        f"Cannot run {Path(__file__).name}: expected renai source at {_SRC_DIR / 'renai'}, "
        "but it does not exist. Run this script from inside the renAI repo tree."
    )
sys.path.insert(0, str(_SRC_DIR))

from renai.processors.orchestrator import collect_files
from renai.processors.text_extractor import SUPPORTED_EXTENSIONS


class MockProcessor:
    @property
    def supported_extensions(self):
        # The production extension set, not a hand-copied subset: the
        # benchmark must track SUPPORTED_EXTENSIONS drift automatically
        # (pinned by tests/test_benchmark_script_smoke.py).
        return SUPPORTED_EXTENSIONS

    def quarantine_contains(self, _path: Path) -> bool:
        # collect_files queries the quarantine index on every supported file;
        # the benchmark tree has no quarantine folders (see
        # orchestrator.collect_files for the interface contract).
        return False


def setup_dummy_files(root_dir: Path, num_dirs: int, num_files_per_dir: int, num_root_files: int):
    # Files in root
    for j in range(num_root_files):
        (root_dir / f"root_file_{j}.txt").touch()

    # Files in subdirs
    for i in range(num_dirs):
        sub_dir = root_dir / f"sub_{i}"
        sub_dir.mkdir()
        for j in range(num_files_per_dir):
            (sub_dir / f"file_{j}.pdf").touch()


def run_benchmark():
    with tempfile.TemporaryDirectory(prefix="renai_bench_") as tmp_dir:
        root_dir = Path(tmp_dir)
        setup_dummy_files(root_dir, 50, 1000, 5000)  # 55000 total files

        processor = MockProcessor()

        # Warmup
        collect_files(root_dir, processor, recursive=True)

        iterations = 5
        total_time = 0.0
        files = []
        for _ in range(iterations):
            start_time = time.time()
            files = collect_files(root_dir, processor, recursive=True)
            end_time = time.time()
            total_time += end_time - start_time

        avg_time = total_time / iterations
        print(f"Collected {len(files)} files. Average time: {avg_time:.4f} seconds.")


if __name__ == "__main__":
    # Early exit so direct invocation (relative/./symlink paths) can be
    # smoke-tested without building the 55k-file benchmark tree (#382).
    # Checked after the imports above: --help still exercises the bootstrap.
    if "--help" in sys.argv[1:] or "-h" in sys.argv[1:]:
        print(
            "Usage: python scripts/benchmark_script.py\n"
            "Runs the collect_files benchmark over a synthetic 55k-file tree; "
            "takes no arguments."
        )
        raise SystemExit(0)
    run_benchmark()
