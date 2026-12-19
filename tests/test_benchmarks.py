"""Offline smoke test for benchmarks/run_benchmarks.py.

Runs the benchmark on its synthetic mini BIW deck into a temp dir and checks
that both offline stages pass and leave their expected outputs.

    python tests/test_benchmarks.py
"""
from __future__ import annotations

import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "benchmarks" / "run_benchmarks.py"


class TestBenchmarks(unittest.TestCase):
    def test_benchmark_runs_and_writes_expected_decks(self):
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "bench_out"
            res = subprocess.run([sys.executable, str(RUNNER), "--out", str(out)],
                                 cwd=str(ROOT), capture_output=True, text=True)
            self.assertEqual(res.returncode, 0, res.stdout + res.stderr)
            self.assertIn("all checks passed (2 stages)", res.stdout)
            self.assertIn("stiffness-header", res.stdout)
            self.assertIn("dsa-deck", res.stdout)
            for rel in ("header/torsion.fem", "header/bending.fem",
                        "header/mode.fem", "header/cases_summary.json",
                        "dsa/st.fem"):
                self.assertTrue((out / rel).is_file(), rel)
            deck = (out / "dsa" / "st.fem").read_text(encoding="utf-8")
            self.assertIn("SOL 200", deck)
            self.assertIn("DEQATN", deck)

    def test_fixture_has_no_proprietary_geometry(self):
        text = (ROOT / "benchmarks" / "fixtures" / "mini_biw.nas").read_text(
            encoding="utf-8")
        self.assertIn("synthetic mini BIW fixture", text)
        self.assertIn("ENDDATA", text)
        self.assertLessEqual(max(len(l) for l in text.splitlines()), 72)


if __name__ == "__main__":
    unittest.main(verbosity=2)
