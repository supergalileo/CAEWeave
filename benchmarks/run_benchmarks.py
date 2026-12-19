#!/usr/bin/env python
"""Reproducible, offline benchmark on a synthetic mini BIW deck.

Runs the two solver-side deck generators that need neither ANSA nor an
OptiStruct licence:

    1. biw-stiffness-header      -> torsion.fem / bending.fem / mode.fem
    2. biw-thickness-sensitivity -> SOL 200 DSA deck (st.fem)

Each stage is checked for the cards that make the deck usable; a failed
assertion makes the script exit non-zero. Timings are wall-clock on this
machine and are informational, not a performance claim.

    python benchmarks/run_benchmarks.py [--out <dir>]

The model is synthetic (benchmarks/fixtures/mini_biw.nas): it is NOT the
proprietary BIW data behind the README performance numbers. See
benchmarks/README.md for what can and cannot be reproduced here.
"""
from __future__ import annotations

import argparse
import json
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
BENCH = Path(__file__).resolve().parent
FIXTURE = BENCH / "fixtures" / "mini_biw.nas"
CONFIGS = BENCH / "configs"


def _render_config(name: str, out_dir: Path) -> Path:
    text = (CONFIGS / name).read_text(encoding="utf-8")
    text = text.replace("<model>", FIXTURE.as_posix())
    text = text.replace("<out>", out_dir.as_posix())
    target = out_dir / ("bench_" + name)
    target.write_text(text, encoding="utf-8")
    return target


def _run(cmd: list[str], timeout: int = 120) -> tuple[int, str, float]:
    t0 = time.perf_counter()
    proc = subprocess.run(cmd, cwd=str(ROOT), capture_output=True, text=True,
                          timeout=timeout)
    out = (proc.stdout or "") + (proc.stderr or "")
    return proc.returncode, out, (time.perf_counter() - t0) * 1000.0


def _fail(stage: str, msg: str) -> None:
    raise SystemExit("BENCHMARK FAILED [%s]: %s" % (stage, msg))


def run_header(out_dir: Path) -> dict:
    cfg = _render_config("header.json", out_dir)
    script = ROOT / "skills" / "biw-stiffness-header" / "scripts" / "build_cases.py"
    rc, out, ms = _run([sys.executable, str(script), str(cfg), "--emit", "deck"])
    if rc != 0:
        _fail("header", "exit %d\n%s" % (rc, out[-1500:]))
    hdir = out_dir / "header"
    summary = json.loads((hdir / "cases_summary.json").read_text(encoding="utf-8"))
    cases = summary.get("cases", {})
    if sorted(cases) != ["bending", "mode", "torsion"]:
        _fail("header", "unexpected cases %s" % sorted(cases))
    checks = 0
    for kind, sol, extra in (("torsion", "SOL 101", "FORCE"),
                             ("bending", "SOL 101", "FORCE"),
                             ("mode", "SOL 103", "EIGRL")):
        p = hdir / ("%s.fem" % kind)
        if not p.is_file():
            _fail("header", "missing %s" % p.name)
        text = p.read_text(encoding="utf-8")
        lines = text.splitlines()
        if sum(1 for l in lines if l.strip().startswith("BEGIN BULK")) != 1:
            _fail("header", "%s needs exactly one BEGIN BULK" % p.name)
        if sol not in lines or extra not in text:
            _fail("header", "%s missing %s / %s" % (p.name, sol, extra))
        if not lines or not lines[-1].strip().startswith("ENDDATA"):
            _fail("header", "%s does not end with ENDDATA" % p.name)
        checks += 4
    seats = summary.get("seats", {})
    if seats.get("F_L", {}).get("id") != 101 or seats.get("R_R", {}).get("id") != 104:
        _fail("header", "seat coordinates were not resolved: %r" % seats)
    return {"stage": "stiffness-header", "ms": ms, "files": len(cases), "checks": checks + 1}


def run_dsa(out_dir: Path) -> dict:
    cfg = _render_config("dsa.json", out_dir)
    deck = out_dir / "dsa" / "st.fem"
    script = ROOT / "skills" / "biw-thickness-sensitivity" / "scripts" / "build_dsa_deck.py"
    rc, out, ms = _run([sys.executable, str(script), str(cfg), "--out", str(deck),
                        "--force"])
    if rc != 0:
        _fail("dsa", "exit %d\n%s" % (rc, out[-1500:]))
    if not deck.is_file():
        _fail("dsa", "deck was not written")
    lines = deck.read_text(encoding="utf-8").splitlines()
    checks = 0
    if sum(1 for l in lines if l.startswith("BEGIN BULK")) != 1:
        _fail("dsa", "needs exactly one BEGIN BULK")
    checks += 1
    for needle, min_count in (("SOL 200", 1), ("SENSITIVITY = ALL", 1), ("DEQATN", 1),
                              ("DESVAR", 2), ("DVPREL1", 2), ("DRESP2", 1),
                              ("DESOBJ(MIN)", 1), ("SPC1", 1), ("FORCE", 1)):
        n = sum(1 for l in lines if needle in l)
        if n < min_count:
            _fail("dsa", "missing %r (found %d)" % (needle, n))
        checks += 1
    if any(len(l) > 72 and not l.startswith("$") for l in lines):
        _fail("dsa", "a card exceeds 72 columns")
    checks += 1
    if not lines or lines[-1].strip() != "ENDDATA":
        _fail("dsa", "deck does not end with ENDDATA")
    checks += 1
    return {"stage": "dsa-deck", "ms": ms, "files": 1, "checks": checks,
            "lines": len(lines)}


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    ap.add_argument("--out", default=str(BENCH / "out"),
                    help="output directory (default benchmarks/out, gitignored)")
    args = ap.parse_args(argv)
    out_dir = Path(args.out)
    if not out_dir.is_absolute():
        out_dir = ROOT / out_dir
    out_dir.mkdir(parents=True, exist_ok=True)

    print("CAEWeave offline benchmark")
    print("fixture: %s" % FIXTURE.relative_to(ROOT).as_posix())
    print("out:     %s\n" % out_dir)
    results = [run_header(out_dir), run_dsa(out_dir)]
    print("%-20s %10s %7s %8s" % ("stage", "ms", "files", "checks"))
    for r in results:
        print("%-20s %10.1f %7d %8d"
              % (r["stage"], r["ms"], r["files"], r["checks"]))
    print("\nall checks passed (%d stages)" % len(results))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
