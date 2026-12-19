"""Offline tests for tools/run_offline_tests.py - the CI/local runner.

What is pinned: discovery finds every offline suite (including the ones that
used to be missing from CI), excludes the licence-consuming ANSA sessions and
tests/manual, honours word filters, and never silently succeeds on an empty
selection.

    python tests/test_run_offline_tests.py
"""
from __future__ import annotations

import importlib.util
import subprocess
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
RUNNER = ROOT / "tools" / "run_offline_tests.py"


def load():
    spec = importlib.util.spec_from_file_location("run_offline_tests", RUNNER)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


class TestDiscovery(unittest.TestCase):
    def test_discovers_offline_and_excludes_licence(self):
        mod = load()
        paths = [p.relative_to(ROOT).as_posix() for p in mod.discover()]
        for need in (
            "tests/test_fmt.py",
            "tests/test_launch_home.py",
            "tests/test_no_abs_paths.py",
            "tests/test_sync_skills.py",
            "tests/test_mcp.py",
            "skills/biw-stiffness-report/tests/test_report.py",
            "skills/biw-overlay-topology/tests/test_overlay.py",
            "skills/biw-optimization-workflow/tests/test_workflow.py",
            "skills/ansa-midsurface-mesh/tests/test_volume_check.py",
            "skills/ansa-midsurface-mesh/tests/test_split_instances.py",
            "skills/ansa-seam-weld/tests/test_connection_fixes.py",
            "skills/ansa-bolt-connection/tests/test_bolt_files.py",
            "skills/ansa-bolt-connection/tests/test_bolt_logic.py",
            "skills/ansa-bushing-connection/tests/test_bushing_logic.py",
        ):
            self.assertIn(need, paths)
        self.assertNotIn("tests/test_server.py", paths)
        self.assertNotIn("tests/test_gui_tools.py", paths)
        self.assertFalse(any(p.startswith("tests/manual/") for p in paths))
        for rel in paths:
            self.assertTrue((ROOT / rel).is_file(), rel)

    def test_word_filter_narrows_the_set(self):
        mod = load()
        all_paths = mod.discover()
        bushing = [p.relative_to(ROOT).as_posix()
                   for p in mod.select(all_paths, ["bushing"])]
        self.assertEqual(len(bushing), 1)
        self.assertTrue(bushing[0].endswith("test_bushing_logic.py"))
        bolt = [p.name for p in mod.select(all_paths, ["bolt"])]
        self.assertEqual(sorted(bolt), ["test_bolt_files.py", "test_bolt_logic.py"])
        self.assertEqual(mod.select(all_paths, []), all_paths)

    def test_cli_list_and_empty_selection(self):
        res = subprocess.run([sys.executable, str(RUNNER), "--list"],
                             cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(res.returncode, 0, res.stderr)
        self.assertIn("skills/biw-stiffness-report/tests/test_report.py", res.stdout)
        self.assertNotIn("tests/test_server.py", res.stdout)

        res = subprocess.run([sys.executable, str(RUNNER), "no_such_suite_zzz"],
                             cwd=str(ROOT), capture_output=True, text=True)
        self.assertEqual(res.returncode, 2)


if __name__ == "__main__":
    unittest.main(verbosity=2)
