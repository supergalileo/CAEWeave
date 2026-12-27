"""Offline tests for the target-element-length plumbing. No ANSA, no licence.

`mesh.SetMeshParamTargetLength` takes an ANSA defaults *label*, not a number, so
the only way to set a size is to rewrite `target_element_length` in the mesh
params file. These tests pin that rewrite and the three hops that carry
`--target` down to `process_part.py`.

    python skills/ansa-midsurface-mesh/tests/test_target_length.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"


class FakeBase:
    """Only needed so process_part's module-level import guard is satisfied."""

    def CollectEntities(self, *a, **k):
        return []


def load(name, extra=None):
    path = SCRIPTS / (name + ".py")
    ns = {"__name__": name, "__file__": str(path), "base": FakeBase(),
          "ANSA_MIDSURF_IMPORT_ONLY": True,
          "_MODULE_CACHE": {}}
    ns.update(extra or {})
    sys.path.insert(0, str(SCRIPTS))
    exec(compile(path.read_text(encoding="utf-8"), str(path), "exec"), ns)
    return ns


class TestMparRewrite(unittest.TestCase):
    def setUp(self):
        self.ns = load("process_part")
        self.fn = self.ns["mpar_with_target"]

    def test_rewrites_target_line(self):
        with tempfile.TemporaryDirectory() as td:
            mpar = Path(td) / "5MM.ansa_mpar"
            mpar.write_text("header\n    target_element_length = average\n"
                            "    other = 1\n", encoding="utf-8")
            out = self.fn(str(mpar), 8)
            self.assertNotEqual(out, str(mpar))
            txt = Path(out).read_text(encoding="utf-8")
            self.assertIn("target_element_length = 8", txt)
            self.assertIn("other = 1", txt)

    def test_float_target_and_missing_line_are_safe(self):
        with tempfile.TemporaryDirectory() as td:
            mpar = Path(td) / "a.ansa_mpar"
            mpar.write_text("header\n    target_element_length = average\n", encoding="utf-8")
            out = self.fn(str(mpar), 2.5)
            self.assertIn("= 2.5", Path(out).read_text(encoding="utf-8"))
            mpar.write_text("header\n    no_such_key = 1\n", encoding="utf-8")
            self.assertEqual(self.fn(str(mpar), 2.5), str(mpar))
            self.assertEqual(self.fn(str(mpar), None), str(mpar))
            self.assertEqual(self.fn(str(Path(td) / "missing.ansa_mpar"), 2.5),
                             str(Path(td) / "missing.ansa_mpar"))

    def test_same_target_different_presets_never_share_an_output(self):
        with tempfile.TemporaryDirectory() as td:
            a, b = Path(td) / "a.ansa_mpar", Path(td) / "b.ansa_mpar"
            a.write_text("target_element_length = average\nsource = first\n")
            b.write_text("target_element_length = average\nsource = second\n")
            x, y = self.fn(str(a), 5, td), self.fn(str(b), 5, td)
            self.assertNotEqual(x, y)
            self.assertIn("source = first", Path(x).read_text())
            self.assertIn("source = second", Path(y).read_text())

    def test_run_isolates_both_presets_and_cleans_up(self):
        ns = self.ns
        seen = []
        with tempfile.TemporaryDirectory() as td:
            a, q = Path(td) / "input.ansa_mpar", Path(td) / "input.ansa_qual"
            a.write_text("target_element_length = average\n")
            q.write_text("criterion = original\n")
            def fake_run(params):
                mpar, qual = Path(params["mpar"]), Path(params["qual"])
                self.assertNotEqual(mpar, a)
                self.assertNotEqual(qual, q)
                self.assertIn("= 5", mpar.read_text())
                # Simulate the ANSA criteria writeback observed on class5.
                qual.write_text("criterion = rewritten\n")
                seen.extend([mpar, qual])
                return {"ok": True}
            ns["_run"] = fake_run
            original = {"mpar": str(a), "qual": str(q), "target_length": 5}
            self.assertTrue(ns["run"](original)["ok"])
            self.assertEqual(original["qual"], str(q))
            self.assertEqual(q.read_text(), "criterion = original\n")
            self.assertIn("average", a.read_text())
            self.assertTrue(all(not p.exists() for p in seen))


class TestPlumbing(unittest.TestCase):
    def test_process_part_applies_the_rewrite(self):
        ns = load("process_part")
        import inspect
        self.assertIn("mpar_with_target", inspect.getsource(ns["run"]))

    def test_process_folder_passes_target_length(self):
        src = (SCRIPTS / "process_folder.py").read_text(encoding="utf-8")
        self.assertIn('"target_length", "scripts_dir"', src)

    def test_parallel_batch_exposes_flag_and_refuses_missing_preset(self):
        src = (SCRIPTS / "parallel_batch.py").read_text(encoding="utf-8")
        self.assertIn('"--target"', src)
        self.assertIn('"target_length": target', src)
        ns = load("parallel_batch")
        with tempfile.TemporaryDirectory() as td:
            for flag in ("--mpar", "--qual"):
                argv = ["parallel_batch.py", "--src", td, "--out", td,
                        flag, str(Path(td) / "missing")]
                with patch.object(sys, "argv", argv):
                    self.assertEqual(ns["main"](), 2)

    def test_write_runner_injects_target_into_worker_params(self):
        ns = load("parallel_batch")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "w1.py"
            ns["write_runner"](str(out), {"progress": "p.jsonl"}, "m.mpar", "q.qual",
                               "mesh", True, str(SCRIPTS), 8.0)
            text = out.read_text(encoding="utf-8")
            self.assertIn("'target_length': 8.0", text)
            self.assertIn("'mpar': 'm.mpar'", text)

    def test_write_runner_defaults_target_to_none(self):
        ns = load("parallel_batch")
        with tempfile.TemporaryDirectory() as td:
            out = Path(td) / "w2.py"
            ns["write_runner"](str(out), {}, "", "", "mesh", False, str(SCRIPTS))
            self.assertIn("'target_length': None", out.read_text(encoding="utf-8"))


if __name__ == "__main__":
    unittest.main(verbosity=2)
