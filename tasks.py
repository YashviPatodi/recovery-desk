#!/usr/bin/env python3
"""Cross-platform task runner.  `python tasks.py <target>`

The Makefile shells out to Unix tools (`rm`), which do not exist on Windows,
so `make clean` -- and therefore `make demo` -- fails there before anything
runs. This does the same jobs in pure Python and behaves identically on
Windows, macOS and Linux.

    python tasks.py demo        the whole pipeline, offline, fixed seed
    python tasks.py --list      every target
"""
from __future__ import annotations

import glob
import os
import subprocess
import sys
import time

PY = sys.executable          # the interpreter running this file, not "python"
CLI = [PY, "-m", "recovery_desk.cli"]

ARTEFACTS = [
    "data/recovery.db", "data/recovery.db-wal", "data/recovery.db-shm",
    "data/*.csv", "data/*.jsonl", "data/validation.json",
]


def sh(cmd: list[str]) -> None:
    print(f"\n$ {' '.join(cmd[1:] if cmd[0] == PY else cmd)}", flush=True)
    r = subprocess.run(cmd)
    if r.returncode != 0:
        sys.exit(r.returncode)


def clean() -> None:
    """Remove generated artefacts. Missing files are not an error."""
    removed = 0
    for pattern in ARTEFACTS:
        for f in glob.glob(pattern):
            try:
                os.remove(f)
                removed += 1
            except OSError as e:
                # A file held open by a running `serve` is a warning, not a
                # failure -- Windows locks open SQLite files.
                print(f"  could not remove {f}: {e}")
    print(f"cleaned {removed} file(s)")


def generate() -> None:
    sh(CLI + ["generate", "--seed", "7", "--history", "20000", "--batch", "2000"])


def run() -> None:
    sh(CLI + ["run", "--seed", "7", "--control-frac", "0.2"])


def report() -> None:
    sh(CLI + ["report", "--export"])


def validate() -> None:
    sh(CLI + ["validate", "--json"])


def baseline() -> None:
    """Razorpay's documented fixed T+3 cron, for the head-to-head."""
    sh(CLI + ["run", "--seed", "7", "--fixed-schedule"])
    sh(CLI + ["report"])


def learners() -> None:
    sh(CLI + ["learners"])


def schedules() -> None:
    sh(CLI + ["schedules"])


def demo() -> None:
    t0 = time.time()
    clean(); generate(); run(); report(); validate()
    print(f"\ndone in {time.time() - t0:.0f}s")


def preflight() -> None:
    """Everything the demo depends on, checked before it depends on it."""
    sh([PY, "preflight.py"])


def serve() -> None:
    sh([PY, "-m", "uvicorn", "recovery_desk.api:app", "--reload", "--port", "8000"])


def test() -> None:
    sh([PY, "-m", "pytest", "tests", "-q", "-m", "not slow"])


def test_all() -> None:
    sh([PY, "-m", "pytest", "tests", "-q"])


def validate_criteo() -> None:
    sh(CLI + ["validate", "--dataset", "criteo", "--json"])


TARGETS = {
    "demo": (demo, "clean -> generate -> run -> report -> validate. Start here."),
    "generate": (generate, "build the synthetic corpus"),
    "run": (run, "score, gate, execute, measure one batch"),
    "report": (report, "print the headline and export the ledger"),
    "validate": (validate, "uplift machinery vs known ground truth (offline)"),
    "validate-criteo": (validate_criteo, "same harness, real RCT data (needs network)"),
    "baseline": (baseline, "re-run with the fixed T+3 cron, for comparison"),
    "learners": (learners, "S vs T vs X estimators, and where each breaks"),
    "schedules": (schedules, "adaptive vs fixed timing, side by side"),
    "preflight": (preflight, "check keys, model, batch and the two live API calls"),
    "serve": (serve, "dashboard on http://localhost:8000"),
    "test": (test, "fast tests"),
    "test-all": (test_all, "every test, including slow end-to-end runs"),
    "clean": (clean, "remove generated artefacts"),
}


def main() -> None:
    args = sys.argv[1:]
    if not args or args[0] in ("--list", "-l", "help", "--help", "-h"):
        print(__doc__.split("\n\n")[0])
        print("\nTargets:\n")
        for name, (_fn, desc) in TARGETS.items():
            print(f"  {name:<17} {desc}")
        print()
        return
    for name in args:
        if name not in TARGETS:
            sys.exit(f"unknown target {name!r}. Try: python tasks.py --list")
    for name in args:
        TARGETS[name][0]()


if __name__ == "__main__":
    main()
