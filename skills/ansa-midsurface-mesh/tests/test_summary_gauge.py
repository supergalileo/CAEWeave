"""The summary layer must apply the same 1.0-placeholder rule as nas_checks.

Before 2026-12-12 `make_summary` failed *every* property on T=1.0 while
`nas_checks` only wrote a note, so the two gates disagreed: a genuine 1 mm panel
died in the table and an unreplaced placeholder deck could pass the single-part
check. One rule now, in both places.

    python skills/ansa-midsurface-mesh/tests/test_summary_gauge.py
"""
from __future__ import annotations

import importlib.util
import os
import sys
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")
sys.path.insert(0, SCRIPTS)


def load_summary():
    path = os.path.join(SCRIPTS, "make_summary.py")
    spec = importlib.util.spec_from_file_location("ansa_make_summary", path)
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


SUMMARY = load_summary()


def rec(props, estimated=None):
    return {"part": "A001", "code": "A001", "status": "done", "props": props,
            "estimated_T": estimated, "n_SHELL": 1, "edge_p50": 5.0,
            "ansa": "", "nas": ""}


def placeholder_fails(result):
    return [f for f in result["fails"] if "占位 T=1.0" in f]


class TestGaugeRule(unittest.TestCase):
    def test_all_1mm_without_estimate_fails(self):
        result = SUMMARY.gates(rec([["P1", "1.0"]]), 5.0, 0.06, {})
        self.assertTrue(placeholder_fails(result), result["fails"])

    def test_all_1mm_with_agreeing_estimate_passes(self):
        result = SUMMARY.gates(rec([["P1", "1.0"]], 1.0), 5.0, 0.06, {})
        self.assertFalse(placeholder_fails(result), result["fails"])

    def test_all_1mm_with_disagreeing_estimate_fails(self):
        result = SUMMARY.gates(rec([["P1", "1.0"]], 2.2), 5.0, 0.06, {})
        self.assertTrue(placeholder_fails(result), result["fails"])

    def test_partial_1mm_is_a_note(self):
        result = SUMMARY.gates(rec([["P1", "1.0"], ["P2", "1.5"]], 1.5),
                               5.0, 0.06, {})
        self.assertFalse(placeholder_fails(result), result["fails"])
        self.assertTrue(any("T=1.0" in n for n in result["notes"]), result["notes"])

    def test_unreadable_gauge_still_fails(self):
        result = SUMMARY.gates(rec([["P1", "abc"]]), 5.0, 0.06, {})
        self.assertTrue(any("厚度不可读" in f for f in result["fails"]),
                        result["fails"])


class TestDeliveryList(unittest.TestCase):
    """A row its own gate rejected must not be counted as delivered.

    On 2026-12-13 a rescued deck with two 0.400 mm edges sat in 交付清单 and in
    校验不通过.csv at the same time.
    """

    def test_gate_failure_keeps_it_out(self):
        self.assertFalse(SUMMARY.is_delivered(
            {"状态": "rescued", "校验": "2 条边低于 0.50 mm（最短 0.400 mm）"}))

    def test_clean_rescued_is_delivered(self):
        self.assertTrue(SUMMARY.is_delivered({"状态": "rescued", "校验": ""}))
        self.assertTrue(SUMMARY.is_delivered({"状态": "rescued_var", "校验": ""}))

    def test_done_is_delivered(self):
        self.assertTrue(SUMMARY.is_delivered({"状态": "done", "校验": ""}))

    def test_non_delivered_statuses_are_not(self):
        for status in ("verify_failed", "skin_failed", "timeout", "casting_failed",
                       "not_sheet_metal"):
            self.assertFalse(SUMMARY.is_delivered({"状态": status, "校验": ""}), status)


if __name__ == "__main__":
    unittest.main(verbosity=2)
