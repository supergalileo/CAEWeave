"""Glue tests for process_part.py: sibling loading and staged saves, no ANSA.

`process_part.py` is normally exec'd inside ANSA, so this test exec's it the same
way with a fake `base` module and `ANSA_MIDSURF_IMPORT_ONLY` set. That exercises
the real `save_model()` path without launching anything.

    python skills/ansa-midsurface-mesh/tests/test_process_part_glue.py
"""
from __future__ import annotations

import os
import sys
import tempfile
import unittest

SCRIPTS = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "scripts")


class FakeBase:
    """Writes a non-empty file, like a save of a real model would."""

    def __init__(self):
        self.saved = []
        self.fail = False

    def SaveAs(self, path):
        if self.fail:
            raise RuntimeError("SaveAs failed")
        with open(path, "w", encoding="utf-8") as fh:
            fh.write("fake model")
        self.saved.append(path)


def load_module(base):
    namespace = {"base": base, "ANSA_MIDSURF_IMPORT_ONLY": True, "__name__": "process_part"}
    sys.path.insert(0, SCRIPTS)
    with open(os.path.join(SCRIPTS, "process_part.py"), encoding="utf-8") as fh:
        exec(compile(fh.read(), os.path.join(SCRIPTS, "process_part.py"), "exec"), namespace)
    return namespace


class TestGlue(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp()
        self.base = FakeBase()
        self.mod = load_module(self.base)

    def tearDown(self):
        for root, dirs, files in os.walk(self.dir, topdown=False):
            for name in files:
                os.remove(os.path.join(root, name))
            for name in dirs:
                os.rmdir(os.path.join(root, name))
        os.rmdir(self.dir)

    def test_siblings_load_by_path(self):
        for name in ("delivery_io", "nas_checks", "material_binding"):
            self.assertIsNotNone(
                self.mod["sibling"](name, {"scripts_dir": SCRIPTS}), name)

    def test_explicit_missing_preset_fails_before_opening_model(self):
        for key in ("mpar", "qual"):
            result = self.mod["run"]({key: os.path.join(self.dir, "missing")})
            self.assertEqual(result["status"], "error")
            self.assertIn(key, result["error"])

    def test_scripts_dir_honours_the_param(self):
        self.assertEqual(os.path.abspath(self.mod["scripts_dir"]({"scripts_dir": SCRIPTS})),
                         os.path.abspath(SCRIPTS))

    def test_scripts_dir_walks_up_from_the_working_directory(self):
        previous = os.getcwd()
        os.chdir(os.path.dirname(SCRIPTS))
        try:
            self.assertEqual(os.path.abspath(self.mod["scripts_dir"]({})),
                             os.path.abspath(SCRIPTS))
        finally:
            os.chdir(previous)

    def test_save_model_publishes_without_staging_leftovers(self):
        final = os.path.join(self.dir, "A001.ansa")
        log = {}
        self.mod["save_model"](final, log, {"scripts_dir": SCRIPTS})
        self.assertTrue(os.path.isfile(final))
        self.assertEqual(log["saved"], final)
        self.assertEqual([f for f in os.listdir(self.dir) if ".__stage_" in f], [])

    def test_save_model_creates_a_missing_folder(self):
        # SaveAs to a folder that does not exist is a silent no-op in ANSA, so
        # the old code failed later with "staging file missing".
        nested = os.path.join(self.dir, "not", "there", "yet", "A002.ansa")
        log = {}
        self.mod["save_model"](nested, log, {"scripts_dir": SCRIPTS})
        self.assertTrue(os.path.isfile(nested))
        self.assertEqual(log["saved"], nested)

    def test_failed_save_is_preserved_not_published(self):
        self.base.fail = True
        final = os.path.join(self.dir, "A001.ansa")
        with self.assertRaises(RuntimeError):
            self.mod["save_model"](final, {}, {"scripts_dir": SCRIPTS})
        self.assertFalse(os.path.exists(final))


class TestMaterialPlumbing(unittest.TestCase):
    def test_spec_is_required_when_map_has_no_entry(self):
        mod = load_module(FakeBase())
        mapping = {"A001": {"name": "X", "E": 1.0, "NU": 0.3, "RHO": 1.0}}
        binding = mod["sibling"]("material_binding", {"scripts_dir": SCRIPTS})
        self.assertIsNone(binding.spec_for(mapping, "A002"))


class _Named:
    """A stand-in for an ANSAPART: only the name is ever read."""

    def __init__(self, name):
        self._name = name


class TestNonmetalVeto(unittest.TestCase):
    """A name that says "not sheet metal" has to outrank a thin measurement.

    Eight NVH insulation strips were meshed and four delivered on 2026-12-13
    because `name_kind` returned "nonmetal" and nobody acted on it.
    """

    def setUp(self):
        self.mod = load_module(FakeBase())
        self.reason = self.mod["nonmetal_reason"]
        self.kind = self.mod["name_kind"]

    def test_insulation_strip_is_refused(self):
        kind = self.kind("右前轮罩NVH 绝缘贴条 3")
        self.assertEqual(kind, "nonmetal")
        self.assertEqual(self.reason(kind), "nonmetal")

    def test_foam_cover_is_refused(self):
        self.assertEqual(self.reason(self.kind("泡沫塑料盖")), "nonmetal")

    def test_glass_is_refused(self):
        self.assertEqual(self.reason(self.kind("前挡风玻璃")), "glass")

    def test_glass_pillar_still_sheet_metal(self):
        # 后三角窗玻璃立柱 is a real pillar; STRUCT_HINTS keeps it out of the veto.
        self.assertEqual(self.kind("后三角窗玻璃立柱"), "")
        self.assertEqual(self.reason(""), "")

    def test_plain_bracket_proceeds(self):
        self.assertEqual(self.reason(self.kind("托架")), "")

    def test_force_overrides(self):
        self.assertEqual(self.reason("nonmetal", {"force": True}), "")


class TestP0Gates(unittest.TestCase):
    """The three fail-open paths closed in 2026-12-12, tested without ANSA."""

    def setUp(self):
        self.mod = load_module(FakeBase())
        self.policy = self.mod["material_policy"]
        self.pick = self.mod["pick_solid_part"]

    # --- material: a .nas is solver input and must be proved ---------------
    def test_material_is_required_by_default(self):
        self.assertEqual(self.policy({}, True), (True, False))

    def test_geometry_only_run_may_finish_without_material(self):
        self.assertEqual(self.policy({}, False), (False, False))

    def test_explicit_opt_out_is_labelled_not_silent(self):
        self.assertEqual(self.policy({"require_materials": False}, True),
                         (False, True))
        self.assertEqual(self.policy({"require_materials": True}, True),
                         (True, False))

    # --- one file is one part ---------------------------------------------
    def test_single_part_passes_through(self):
        part = _Named("A")
        self.assertEqual(self.pick([part], {}), (part, None))

    def test_no_geometry_is_an_error(self):
        part, err = self.pick([], {})
        self.assertIsNone(part)
        self.assertIn("no geometry", err)

    def test_two_parts_refuse_by_default_and_name_them(self):
        part, err = self.pick([_Named("P_A"), _Named("P_B")], {})
        self.assertIsNone(part)
        self.assertIn("2 个几何 Part", err)
        self.assertIn("P_A", err)
        self.assertIn("split_step", err)

    def test_first_part_only_is_an_explicit_choice(self):
        first, second = _Named("P_A"), _Named("P_B")
        self.assertEqual(self.pick([first, second], {"first_part_only": True}),
                         (first, None))


if __name__ == "__main__":
    unittest.main(verbosity=2)

