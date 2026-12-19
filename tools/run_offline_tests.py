#!/usr/bin/env python
"""Run every offline test suite in the repository (no ANSA, no licence).

Discovery is filename based so a new test file is picked up without editing
this script:

    tests/test_*.py
    skills/*/tests/test_*.py

Excluded on purpose: the two suites that start ANSA and consume a licence
(tests/test_server.py, tests/test_gui_tools.py) and tests/manual/.

    python tools/run_offline_tests.py              # run everything
    python tools/run_offline_tests.py bushing bolt # only paths containing a word
    python tools/run_offline_tests.py --list       # print what would run

The same script is used by CI on Linux and Windows; exit code is 0 only when
every suite passed.
"""
from __future__ import annotations

import argparse
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

# These launch ANSA and need a licence; they are manual by design.
LICENCE_TESTS = {"tests/test_server.py", "tests/test_gui_tools.py"}


def discover(root: Path = ROOT) -> list[Path]:
    rels = []
    rels += sorted(p.relative_to(root).as_posix()
                   for p in (root / "tests").glob("test_*.py"))
    rels += sorted(p.relative_to(root).as_posix()
                   for p in (root / "skills").glob("*/tests/test_*.py"))
    return [root / r for r in rels if r not in LICENCE_TESTS]


def select(paths: list[Path], patterns: list[str], root: Path = ROOT) -> list[Path]:
    if not patterns:
        return paths
    words = [w.lower() for w in patterns]
    return [p for p in paths
            if any(w in p.relative_to(root).as_posix().lower() for w in words)]


def run_one(path: Path, timeout: int = 300) -> tuple[bool, str, float]:
    env = dict(os.environ)
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONUTF8"] = "1"
    t0 = time.time()
    try:
        proc = subprocess.run([sys.executable, str(path)], cwd=str(ROOT),
                              env=env, capture_output=True, timeout=timeout)
        out = ((proc.stdout or b"").decode("utf-8", "replace")
               + (proc.stderr or b"").decode("utf-8", "replace"))
        return proc.returncode == 0, out, time.time() - t0
    except subprocess.TimeoutExpired as exc:
        out = ((exc.stdout or b"").decode("utf-8", "replace") if isinstance(exc.stdout, bytes)
               else (exc.stdout or ""))
        return False, out + "\n[TIMEOUT after %ss]" % timeout, time.time() - t0


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("filters", nargs="*", help="only run paths containing a word")
    ap.add_argument("--list", action="store_true", help="list suites and exit")
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args(argv)

    paths = select(discover(), args.filters)
    if args.list:
        for p in paths:
            print(p.relative_to(ROOT).as_posix())
        return 0
    if not paths:
        print("no offline test matched", file=sys.stderr)
        return 2

    print("python: %s" % sys.version.split()[0])
    print("root:   %s" % ROOT)
    print("suites: %d\n" % len(paths))
    failed = []
    t0 = time.time()
    for p in paths:
        rel = p.relative_to(ROOT).as_posix()
        print("== %s ... " % rel, end="", flush=True)
        ok, out, secs = run_one(p, timeout=args.timeout)
        print(("ok" if ok else "FAILED") + " (%.2fs)" % secs)
        if not ok:
            failed.append(rel)
            tail = out.strip().splitlines()[-30:]
            for line in tail:
                print("   | " + line)
    total = time.time() - t0
    print("\n%d passed, %d failed, %.1fs total"
          % (len(paths) - len(failed), len(failed), total))
    if failed:
        for rel in failed:
            print("  FAILED: %s" % rel)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
