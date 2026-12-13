"""`organize_output.py` must route every status a run can produce.

The whole-vehicle run of 2026-12-13 surfaced the gap: four `verify_failed` parts
(the read-back gate rejected their deck) matched no key in `CLASS`, printed as
"未知状态" and stayed in the output root - so the one class that must be
isolated was the only one not isolated.

    python skills/ansa-midsurface-mesh/tests/test_organize_output.py
"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)

SPEC = importlib.util.spec_from_file_location(
    "ansa_organize_output", os.path.join(SCRIPTS, "organize_output.py"))
ORGANIZE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(ORGANIZE)

# Every status `process_part.py` / `rescue_midsurf.py` / `casting_midsurf.py`
# can write into 汇总.csv.
STATUSES = ("done", "hardware", "not_sheet_metal", "skin_failed", "verify_failed",
            "rescued", "rescued_var", "casting_partial", "casting_failed",
            "timeout")


def row(status, conn="1", check=""):
    return {"状态": status, "连通块": conn, "校验": check}


class TestDestinations(unittest.TestCase):
    def test_every_status_has_a_destination(self):
        for status in STATUSES:
            self.assertIsNotNone(ORGANIZE.dest(row(status)), status)

    def test_verify_failed_is_isolated_not_left_in_the_root(self):
        self.assertEqual(ORGANIZE.dest(row("verify_failed")),
                         "07_有疑问_需复核")
        self.assertEqual(ORGANIZE.DEST["verify_failed"], "07_有疑问_需复核")

    def test_rejected_deck_is_not_a_skin_failure(self):
        # Something was meshed and exported; calling it a Skin failure sends
        # people looking at the wrong stage.
        self.assertNotIn("verify_failed", ORGANIZE.SKIN_FAILED)

    def test_not_sheet_metal_lands_in_the_nonmetal_folder(self):
        self.assertEqual(ORGANIZE.dest(row("not_sheet_metal")), "06_非钣金_未纳入")

    def test_done_with_two_blocks_goes_to_review(self):
        self.assertEqual(ORGANIZE.dest(row("done", conn="2")), "07_有疑问_需复核")

    def test_clean_done_goes_to_skin_success(self):
        self.assertEqual(ORGANIZE.dest(row("done", conn="1", check="")),
                         "02_Skin成功")

    def test_every_destination_is_a_directory_it_creates(self):
        for status, folder in ORGANIZE.CLASS.items():
            self.assertIn(folder, ORGANIZE.DIRS, status)


if __name__ == "__main__":
    unittest.main(verbosity=2)
