"""Runs every test file in a process of its own, some at the same time.

    uv run python tests/run.py                       all
    uv run python tests/run.py testreviews testduck  only these
    uv run python tests/run.py --at-once 2           less memory: 2 files at a time, not 4

The windows of the tests are real Qt windows that nobody sees. All files in one process make too many of them, and Qt ends it.
"""
from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

TESTS = Path(__file__).resolve().parent
MOST_SECONDS = 600


def run(name: str) -> tuple[str, int, int, str]:
    """The file, how many tests it ran, how it ended, and what it said."""
    where = {**os.environ, "PYTHONPATH": str(TESTS.parent), "PYTHONIOENCODING": "utf-8"}
    try:
        done = subprocess.run([sys.executable, "-X", "utf8", "-m", "unittest", name], cwd=TESTS, env=where, capture_output=True, timeout=MOST_SECONDS)
        said, code = (done.stdout + done.stderr).decode("utf-8", "replace"), done.returncode
    except subprocess.TimeoutExpired:
        said, code = f"It did not end in {MOST_SECONDS} seconds.", 1
    ran = re.search(r"^Ran (\d+) test", said, re.M)
    return name, int(ran[1]) if ran else 0, code, said


def main() -> None:
    wanted = argparse.ArgumentParser(description="Runs the tests.")
    wanted.add_argument("files", nargs="*", help="such as testreviews; without one: all")
    wanted.add_argument("--at-once", type=int, default=4)
    asked = wanted.parse_args()
    names = [Path(name).stem for name in asked.files] or sorted(file.stem for file in TESTS.glob("test*.py"))
    began = time.monotonic()
    with ThreadPoolExecutor(max(1, asked.at_once)) as pool:
        ended = []
        for name, count, code, said in pool.map(run, names):
            ended.append((name, count, code))
            print(f"{'ok    ' if code == 0 else 'FAILED'} {name}, {count} tests", flush=True)
            if code:
                print(said[-3000:], flush=True)
    failed = [name for name, _count, code in ended if code]
    print(f"{sum(count for _name, count, _code in ended)} tests in {len(ended)} files, {time.monotonic() - began:.0f} s. " + (f"Failed: {', '.join(failed)}" if failed else "All passed."))
    sys.exit(bool(failed))


if __name__ == "__main__":
    main()
