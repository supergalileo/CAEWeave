"""Offline tests for the bushing logic - no ANSA, no licence.

The bushing skill had no offline suite at all. What is pinned here is the part
that silently produces a wrong model when it rots:

  * ``_stiffness``: K order is [axial, radial, radial, torsion, rocking,
    rocking]; K5/K6 are k_rad*L^2/12 and ``rigid_rocking`` is the only lock;
  * ``_group_axes``: coaxial rubber pieces merge (including reversed direction),
    parallel or skewed axes stay separate;
  * ring helpers: angular gap, ring selection, plate-peak detection;
  * ``build``: card layout (PBUSH/CBUSH/GRID), point vs spanning positions,
    two RBE2 sides, and the free-field PBUSH rewrite after export.

    python skills/ansa-bushing-connection/tests/test_bushing_logic.py
"""
from __future__ import annotations

import json
import math
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
SCRIPT = SCRIPTS / "bushing_connection.py"


class FakeGrid:
    def __init__(self, nid, pos):
        self._id = nid
        self.position = tuple(float(x) for x in pos)


class FakeSet:
    def __init__(self, name):
        self.name = name
        self.members = []


class FakeBase:
    def __init__(self):
        self.grids = {}
        self.inputs = []
        self.sets = []
        self.rbe2 = []
        self.deleted = 0

    def CollectEntities(self, deck, container, name):
        if name == "GRID":
            return [FakeGrid(nid, pos) for nid, pos in sorted(self.grids.items())]
        return []

    def InputNastran(self, path):
        text = Path(path).read_text(encoding="utf-8")
        self.inputs.append((Path(path).name, text))
        for line in text.splitlines():
            parts = line.strip().split(",")
            if parts and parts[0] == "GRID":
                self.grids[int(parts[1])] = (float(parts[3]), float(parts[4]), float(parts[5]))

    def CreateEntity(self, deck, kind, fields):
        if kind == "SET":
            s = FakeSet(fields.get("Name"))
            self.sets.append(s)
            return s
        if kind == "RBE2":
            self.rbe2.append(fields)
            return {"kind": "RBE2", **fields}
        return {"kind": kind, **fields}

    def AddToSet(self, s, items):
        s.members.extend(items)
        return len(s.members)

    def DeleteEntity(self, ent):
        self.deleted += 1

    def RedrawAll(self):
        pass


class FakeSession:
    def New(self, *_):
        pass


class Constants:
    NASTRAN = 705


def load():
    fake_ansa = types.ModuleType("ansa")
    fake_ansa.base = FakeBase()
    fake_ansa.constants = Constants
    fake_ansa.session = FakeSession()
    sys.modules["ansa"] = fake_ansa
    ns = {"__name__": "bushing_connection", "__file__": str(SCRIPT)}
    exec(compile(SCRIPT.read_text(encoding="utf-8"), str(SCRIPT), "exec"), ns)
    ns["base"] = fake_ansa.base
    return ns


def ring_ids(ns, radius, z, n=8, start=0.0):
    out = []
    for k in range(n):
        a = math.radians(start + 360.0 * k / n)
        out.append([radius * math.cos(a), radius * math.sin(a), z])
    return out


class TestStiffness(unittest.TestCase):
    def test_k_order_and_formula(self):
        ns = load()
        b = {"name": "B1", "r_in": 19.0, "r_out": 31.5, "E": 4.0, "G": 0.6,
             "k_rad": 1000.0}
        L = 40.0
        st = ns["_stiffness"](b, "point", 0.0, L)
        area = math.pi * (31.5 ** 2 - 19.0 ** 2)
        jpol = math.pi / 2.0 * (31.5 ** 4 - 19.0 ** 4)
        K = st["K"]
        self.assertAlmostEqual(K[0], 4.0 * area / L, places=9)
        self.assertEqual(K[1], 1000.0)
        self.assertEqual(K[2], 1000.0)
        self.assertAlmostEqual(K[3], 0.6 * jpol / L, places=9)
        self.assertAlmostEqual(K[4], 1000.0 * L ** 2 / 12.0, places=6)
        self.assertEqual(K[4], K[5])
        self.assertEqual(st["warnings"], [])

    def test_rigid_rocking_and_obsolete_scale_radial(self):
        ns = load()
        b = {"name": "B1", "r_in": 10.0, "r_out": 20.0, "L": 10.0,
             "spanning_fix": "rigid_rocking"}
        st = ns["_stiffness"](b, "spanning", 0.0, 10.0)
        self.assertEqual(st["K"][4], 1.0e5 * 1000.0)
        self.assertEqual(st["K"][5], 1.0e5 * 1000.0)
        self.assertTrue(any("rocking locked" in w for w in st["warnings"]))

        b2 = {"name": "B2", "r_in": 10.0, "r_out": 20.0,
              "spanning_fix": "scale_radial"}
        st2 = ns["_stiffness"](b2, "spanning", 0.0, 10.0)
        self.assertEqual(st2["K"][1], 1000.0)
        self.assertTrue(any("obsolete" in w for w in st2["warnings"]))

        with self.assertRaises(ValueError):
            ns["_stiffness"]({"name": "B3", "spanning_fix": "nope"}, "spanning", 0.0, 10.0)

    def test_missing_bore_warns_axial_zero(self):
        ns = load()
        st = ns["_stiffness"]({"name": "B1"}, "point", 0.0, 10.0)
        self.assertEqual(st["K"][0], 0.0)
        self.assertEqual(st["K"][3], 0.0)
        self.assertTrue(any("axial stiffness 0" in w for w in st["warnings"]))


class TestGroupAxes(unittest.TestCase):
    @staticmethod
    def part(name, p0, p1, d):
        return {"file": name, "L": 0.0, "d": d, "p0": list(p0), "p1": list(p1)}

    def test_coaxial_parts_merge_into_one_span(self):
        ns = load()
        parts = [self.part("a.stp", (0, 0, 0), (0, 0, 20), 20.0),
                 self.part("b.stp", (0, 0, 25), (0, 0, 45), 30.0)]
        got = ns["_group_axes"](parts, 5.0, 5.0)
        self.assertEqual(len(got), 1)
        g = got[0]
        self.assertEqual(g["name"], "BUSH_1")
        self.assertEqual(g["span"], [0.0, 45.0])
        self.assertEqual(g["L"], 45.0)
        self.assertEqual(g["r_in"], 10.0)
        self.assertEqual(g["r_out_est"], 15.0)
        self.assertEqual(g["parts"], ["a.stp", "b.stp"])
        self.assertEqual(g["diameters"], [20.0, 30.0])

    def test_reversed_piece_still_merges(self):
        ns = load()
        parts = [self.part("a.stp", (0, 0, 0), (0, 0, 20), 20.0),
                 self.part("b.stp", (0, 0, 50), (0, 0, 10), 20.0)]
        got = ns["_group_axes"](parts, 5.0, 5.0)
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0]["span"], [0.0, 50.0])
        self.assertGreater(got[0]["dir"][2], 0.0)

    def test_parallel_offset_axes_stay_separate_and_sorted(self):
        ns = load()
        parts = [self.part("b.stp", (30, 0, 0), (30, 0, 20), 12.0),
                 self.part("a.stp", (0, 0, 0), (0, 0, 20), 12.0)]
        got = ns["_group_axes"](parts, 5.0, 5.0)
        self.assertEqual(len(got), 2)
        self.assertLess(got[0]["origin"][0], got[1]["origin"][0])
        self.assertEqual([g["name"] for g in got], ["BUSH_1", "BUSH_2"])

    def test_skewed_axes_at_common_origin_stay_separate(self):
        ns = load()
        parts = [self.part("a.stp", (0, 0, 0), (0, 0, 10), 12.0),
                 self.part("b.stp", (0, 0, 0), (10, 0, 0), 12.0)]
        got = ns["_group_axes"](parts, 5.0, 5.0)
        self.assertEqual(len(got), 2)


class TestRingHelpers(unittest.TestCase):
    def test_gap_deg_complete_and_hole(self):
        ns = load()
        pts = ring_ids(ns, 20.0, 0.0, n=8)
        self.assertAlmostEqual(ns["_gap_deg"](pts, [0, 0, 0], [0, 0, 1]), 45.0, places=6)
        self.assertAlmostEqual(ns["_gap_deg"](pts[:-1], [0, 0, 0], [0, 0, 1]), 90.0, places=6)
        self.assertEqual(ns["_gap_deg"](pts[:1], [0, 0, 0], [0, 0, 1]), 360.0)

    def test_auto_band_and_ring_pick(self):
        ns = load()
        pos = {i + 1: tuple(p) for i, p in enumerate(ring_ids(ns, 20.0, 0.0, n=8))}
        band, n_edge = ns["_auto_band"](pos, [0, 0, 0], [0, 0, 1], 0.0, 8.0)
        self.assertEqual(n_edge, 8)
        self.assertLessEqual(band[0], 20.0)
        self.assertGreaterEqual(band[1], 20.0)
        got = ns["_ring"](pos, [0, 0, 0], [0, 0, 1], 0.0, band, 8.0)
        self.assertEqual(sorted(got), list(range(1, 9)))
        self.assertEqual(ns["_ring"](pos, [0, 0, 0], [0, 0, 1], 20.0, band, 8.0), [])

    def test_plates_finds_two_axial_peaks(self):
        ns = load()
        pos = {}
        nid = 0
        for z in (0.0, 10.0):
            for p in ring_ids(ns, 20.0, z, n=6):
                nid += 1
                pos[nid] = tuple(p)
        got = ns["_plates"](pos, [0, 0, 0], [0, 0, 1], 0.0, 10.0, 50.0)
        self.assertEqual(len(got), 2)
        self.assertAlmostEqual(got[0], 0.0, places=6)
        self.assertAlmostEqual(got[1], 10.0, places=6)
        self.assertEqual(ns["_plates"](pos, [0, 0, 0], [0, 0, 1], 0.0, 10.0, 1.0), [])


class TestBushingSpecs(unittest.TestCase):
    def test_geo_fallback_axis_convenience_and_error(self):
        ns = load()
        with tempfile.TemporaryDirectory() as td:
            with self.assertRaises(ValueError) as cm:
                ns["_bushing_specs"]({"work_dir": td})
            self.assertIn("MCP_PRECONDITION", str(cm.exception))

            geo = Path(td) / "bushing_geo.json"
            geo.write_text(json.dumps({"bushings": [
                {"name": "G1", "origin": [1, 2, 3], "dir": [0, 0, 2],
                 "span": [0, 10]}]}), encoding="utf-8")
            specs = ns["_bushing_specs"]({"work_dir": td})
            self.assertEqual(len(specs), 1)
            self.assertEqual(specs[0]["dir"], [0.0, 0.0, 1.0])
            self.assertEqual(specs[0]["origin"], [1.0, 2.0, 3.0])

            specs = ns["_bushing_specs"]({
                "work_dir": td, "bushings": [{"name": "H1", "axis": [4, 5],
                                              "span": [0, 10]}]})
            self.assertEqual(specs[1]["origin"], [4.0, 5.0, 0.0])
            self.assertEqual(specs[1]["dir"], [0.0, 0.0, 1.0])
            with self.assertRaises(ValueError):
                ns["_bushing_specs"]({"bushings": [{"name": "BAD", "span": [0, 1]}]})


class TestBuildCards(unittest.TestCase):
    def _model(self, ns):
        base = ns["base"]
        nid = 0
        for z in (0.0, 10.0):
            for r in (20.0, 30.0):
                for p in ring_ids(ns, r, z, n=8):
                    nid += 1
                    base.grids[nid] = tuple(p)

    def _params(self, td, mode="point", **extra):
        p = {"stage": "build", "work_dir": td, "mode": mode,
             "ring_band": [15.0, 35.0], "gid_base": 9500,
             "pid_base": 960001, "eid_base": 900001,
             "bushings": [{"name": "BUSH_1", "origin": [0, 0, 0],
                           "dir": [0, 0, 1], "span": [0, 10],
                           "r_in": 10.0, "r_out": 25.0,
                           "k_rad": 1000.0, "E": 4.0, "G": 0.6}]}
        p.update(extra)
        return p

    def test_point_mode_cards_and_rbe2(self):
        ns = load()
        self._model(ns)
        with tempfile.TemporaryDirectory() as td:
            out = ns["build"](self._params(td, "point"))
            self.assertEqual(out["bushings"], 1)
            self.assertEqual(out["cbush"], 1)
            self.assertEqual(out["rbe2"], 2)
            self.assertEqual(out["mode"], "point")
            sides = out["sides"][0]
            K = sides["stiffness"]["K"]
            self.assertEqual(len(K), 6)
            self.assertEqual(K[1:3], [1000.0, 1000.0])
            self.assertTrue((Path(td) / "bush_cards.nas").exists())
            cards = ns["base"].inputs[-1][1].splitlines()
            self.assertTrue(any(l.startswith("PBUSH,960001,K,") for l in cards))
            self.assertTrue(any(l.startswith("CBUSH,900001,960001,9500,9501,9502")
                                for l in cards))
            grids = {int(l.split(",")[1]): l.split(",")[3:] for l in cards
                     if l.startswith("GRID,")}
            self.assertEqual(sorted(grids), [9500, 9501, 9502])
            self.assertAlmostEqual(float(grids[9500][2]), 4.0)
            self.assertAlmostEqual(float(grids[9501][2]), 6.0)
            # g0 is offset from p_a (z=4) along _perp([0,0,1]) = +Y by 2 mm
            self.assertAlmostEqual(float(grids[9502][1]), 2.0)
            self.assertAlmostEqual(float(grids[9502][2]), 4.0)
            self.assertEqual(len(sides["sides"][0]["ids"]), 16)
            self.assertAlmostEqual(sides["sides"][0]["gap"], 45.0, places=3)

    def test_spanning_mode_puts_nodes_on_the_plates(self):
        ns = load()
        self._model(ns)
        with tempfile.TemporaryDirectory() as td:
            out = ns["build"](self._params(td, "spanning"))
            self.assertEqual(out["rbe2"], 2)
            cards = ns["base"].inputs[-1][1].splitlines()
            grids = {int(l.split(",")[1]): l.split(",")[3:] for l in cards
                     if l.startswith("GRID,")}
            self.assertAlmostEqual(float(grids[9500][2]), 0.0)
            self.assertAlmostEqual(float(grids[9501][2]), 10.0)

    def test_missing_ring_is_skipped_with_warning(self):
        ns = load()
        self._model(ns)
        with tempfile.TemporaryDirectory() as td:
            out = ns["build"](self._params(td, ring_band=[100.0, 110.0]))
            self.assertEqual(out["bushings"], 0)
            self.assertEqual(out["rbe2"], 0)
            self.assertTrue(any("ring too sparse" in w for w in out["warnings"]))
            self.assertTrue(any("nothing built" in w for w in out["warnings"]))


class TestRewritePbush(unittest.TestCase):
    def test_glued_pbush_is_rewritten_in_free_field(self):
        ns = load()
        K = [198.395, 1000.0, 1000.0, 20127.1, 133333.0, 133333.0]
        plan = [{"pid": 960001, "stiffness": {"K": K}}]
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "out.nas"
            p.write_text("\n".join([
                "BEGIN BULK",
                "PBUSH   960001K       27429.8161333.3",
                "PBUSH   960002K       1.02.03.04.05.06.0",
                "GRID,9500,,0.0,0.0,4.0",
                "ENDDATA",
            ]) + "\n", encoding="utf-8")
            done = ns["_rewrite_pbush"](str(p), plan)
            self.assertEqual(done, 1)
            lines = p.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[1], "PBUSH,960001,K,%s"
                             % ",".join("%.6g" % x for x in K))
            self.assertEqual(lines[2], "PBUSH   960002K       1.02.03.04.05.06.0")
            self.assertEqual(lines[3], "GRID,9500,,0.0,0.0,4.0")


if __name__ == "__main__":
    unittest.main(verbosity=2)
