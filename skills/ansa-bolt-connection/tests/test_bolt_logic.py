"""Offline tests for the bolt connection logic - no ANSA, no licence.

The bolt skill used to ship only input-file tests (4). The geometry and export
logic is pinned here with a fake ANSA module:

  * ``_gap_deg`` / ``_frame``: angular ring coverage;
  * ``_grab``: axial window and radius selection of slave nodes;
  * ``_plan``: two-layer stack splits into two sides, ``single_side`` merges
    into one, holes off the axis are ignored;
  * ``build_connections``: centre GRIDs, 2 RBE2 + 1 CBAR, PBARL ROD, DIM1
    written back through the entity;
  * ``patch_pbarl_dims``: only PBARL cards missing DIM1 are patched, at cols 41-48.

    python skills/ansa-bolt-connection/tests/test_bolt_logic.py
"""
from __future__ import annotations

import math
import os
import sys
import tempfile
import types
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SCRIPTS = HERE.parent / "scripts"
SCRIPT = SCRIPTS / "bolt_connection.py"


class FakeGrid:
    def __init__(self, nid, pos):
        self._id = nid
        self.position = tuple(float(x) for x in pos)


class FakePid:
    def __init__(self, pid):
        self._id = pid
        self.dims = {}

    def set_entity_values(self, deck, vals):
        self.dims.update(vals)


class FakeHole:
    def __init__(self, pos, d):
        self.position = list(pos)
        self._d = d

    def get_entity_values(self, deck, keys):
        return {"D": self._d}


class FakeCbar:
    def __init__(self, eid, pid):
        self.eid = eid
        self.pid = pid
        self.pid_obj = FakePid(pid)

    def get_entity_values(self, deck, keys):
        return {"PID": self.pid_obj}

    def set_entity_values(self, deck, vals):
        self.pid_obj.dims.update(vals)


class FakeBase:
    def __init__(self):
        self.grids = {}
        self.holes = []
        self.inputs = []
        self.created = []
        self.cbars = []
        self.props = []
        self.deleted = 0

    def CollectEntities(self, deck, container, name):
        if name == "GRID":
            return [FakeGrid(nid, pos) for nid, pos in sorted(self.grids.items())]
        if name == "Bolt_Type":
            return [FakeHole(pos, d) for pos, d in self.holes]
        if name == "ANSAPART":
            return []
        if name == "CBAR":
            return list(self.cbars)
        if name == "__PROPERTIES__":
            return list(self.props)
        return []

    def DeleteEntity(self, ent):
        self.deleted += 1

    def InputNastran(self, path):
        text = Path(path).read_text(encoding="utf-8")
        self.inputs.append((Path(path).name, text))
        for line in text.splitlines():
            parts = line.split(",")
            if parts[0] == "GRID":
                self.grids[int(parts[1])] = (
                    float(parts[3] or 0.0), float(parts[4] or 0.0),
                    float(parts[5] or 0.0))
            elif parts[0] == "CBAR":
                self.cbars.append(FakeCbar(int(parts[1]), int(parts[2])))

    def CreateEntity(self, deck, kind, fields):
        self.created.append((kind, dict(fields)))
        return {"kind": kind, **fields}

    def AddToSet(self, s, nodes):
        return len(nodes)

    def RemoveFromSet(self, s, nodes):
        return 0

    def RedrawAll(self):
        pass


class Constants:
    NASTRAN = 705


class FakeConnections:
    @staticmethod
    def DefineConnectionHoles(*args, **kwargs):
        return None


def load():
    fake_ansa = types.ModuleType("ansa")
    fake_ansa.base = FakeBase()
    fake_ansa.constants = Constants
    fake_ansa.connections = FakeConnections
    sys.modules["ansa"] = fake_ansa
    ns = {"__name__": "bolt_connection", "__file__": str(SCRIPT),
          "_BOLT_AUTORUN": False, "PARAMS": {}}
    exec(compile(SCRIPT.read_text(encoding="utf-8"), str(SCRIPT), "exec"), ns)
    ns["base"] = fake_ansa.base
    return ns


def ring_nodes(z, radius=6.0, n=6, start_id=1, start_deg=0.0):
    out = {}
    for k in range(n):
        a = math.radians(start_deg + 360.0 * k / n)
        out[start_id + k] = (radius * math.cos(a), radius * math.sin(a), z)
    return out


GEO = [{"file": "BOLT_A.stp", "L": 40.0, "d": 8.0,
        "p0": [0.0, 0.0, 0.0], "p1": [0.0, 0.0, 40.0]}]


class TestGeometryHelpers(unittest.TestCase):
    def test_frame_is_orthonormal(self):
        ns = load()
        for v in ([0.0, 0.0, 1.0], [1.0, 0.0, 0.0]):
            e1, e2 = ns["_frame"](v)
            self.assertAlmostEqual(sum(x * x for x in e1), 1.0, places=9)
            self.assertAlmostEqual(sum(x * x for x in e2), 1.0, places=9)
            self.assertAlmostEqual(sum(a * b for a, b in zip(v, e1)), 0.0, places=9)
            self.assertAlmostEqual(sum(a * b for a, b in zip(v, e2)), 0.0, places=9)

    def test_gap_deg_complete_missing_and_degenerate(self):
        ns = load()
        pos = ring_nodes(5.0)
        ids = sorted(pos)
        self.assertAlmostEqual(ns["_gap_deg"]([0, 0, 5], [0, 0, 1], ids, pos), 60.0, places=6)
        self.assertAlmostEqual(ns["_gap_deg"]([0, 0, 5], [0, 0, 1], ids[:-1], pos), 120.0,
                               places=6)
        self.assertEqual(ns["_gap_deg"]([0, 0, 5], [0, 0, 1], ids[:1], pos), 360.0)

    def test_grab_applies_radius_and_axial_window(self):
        ns = load()
        pos = {
            1: (6.0, 0.0, 5.0),      # on ring, inside window
            2: (12.0, 0.0, 5.0),     # too far radially
            3: (0.0, 6.0, 20.0),     # outside axial window
            4: (0.0, 0.0, 5.0),      # centre node, radius 0
        }
        got = ns["_grab"]([0, 0, 5], 9.0, [0, 0, 1], [0, 0, 0], 2.5, 7.5, pos)
        self.assertEqual(sorted(got), [1, 4])


class TestPlan(unittest.TestCase):
    def test_coaxial_ring_reused_and_overlap_rejected(self):
        ns = load()
        def joint(name, ids):
            return {"file": name, "sides": [{"nodes": ids, "c": [0, 0, 0]}]}
        a = joint("nut.stp", [1, 2, 3, 4])
        b = joint("bolt.stp", [4, 3, 2, 1])
        c = joint("other.stp", [4, 5, 6, 7])
        d = joint("incomplete.stp", [8, 9])
        accepted, shared, rejected = ns["classify_plan"]([a,b,c,d])
        self.assertEqual([p["file"] for p in accepted], ["nut.stp"])
        self.assertEqual(shared, [{"file": "bolt.stp", "with": "nut.stp"}])
        self.assertEqual([p["file"] for p in rejected], ["other.stp", "incomplete.stp"])

    def test_explicit_single_side_does_not_fit_second_layer(self):
        ns = load()
        base = ns["base"]
        base.grids.update(ring_nodes(5.0, n=8))
        base.grids.update(ring_nodes(25.0, n=8, start_id=11))
        plan = ns["_plan"](GEO, [{"pos": [0.0, 0.0, 5.0], "D": 8.0}],
                           {"single_side": "BOLT_A", "grab_grow": 5.0})
        self.assertEqual(len(plan[0]["sides"]), 1)
        self.assertEqual(plan[0]["sides"][0]["nodes"], list(range(1, 9)))

    def test_existing_full_rigid_support_reused_without_new_spider(self):
        ns = load()
        p = {"file": "nut.stp", "sides": [{"nodes": [1, 2, 3, 4], "c": [0, 0, 0]}]}
        existing = [{"nodes": [1, 2, 3, 4, 5, 90], "slaves": [1, 2, 3, 4, 5],
                     "master": 90, "centre": [0, 0, 0], "label": "RBE2 10"}]
        accepted, shared, rejected = ns["classify_plan"]([p], existing)
        self.assertEqual(accepted, [])
        self.assertEqual(shared, [{"file": "nut.stp", "with": "RBE2 10", "grid": 90}])
        self.assertEqual(rejected, [])
        existing[0].pop("master")  # unknown CM / coupling cannot justify reuse
        accepted, shared, rejected = ns["classify_plan"]([p], existing)
        self.assertEqual(shared, [])
        self.assertEqual(len(rejected), 1)

    def _setup(self, ns):
        base = ns["base"]
        base.grids.update(ring_nodes(5.0))
        base.grids.update(ring_nodes(15.0, start_id=7))
        base.grids[99] = (50.0, 50.0, 50.0)
        holes = [{"pos": [0.0, 0.0, 5.0], "D": 8.0},
                 {"pos": [0.0, 0.0,15.0], "D": 8.0}]
        return holes

    def test_two_layers_split_into_two_sides(self):
        ns = load()
        holes = self._setup(ns)
        plan = ns["_plan"](GEO, holes, {"grab_grow": 5.0})
        self.assertEqual(len(plan), 1)
        p = plan[0]
        self.assertEqual(p["file"], "BOLT_A.stp")
        self.assertEqual(p["v"], [0.0, 0.0, 1.0])
        self.assertEqual(p["L"], 40.0)
        self.assertEqual(len(p["sides"]), 2)
        self.assertEqual([it["n"] for it in p["sides"]], [6, 6])
        self.assertEqual([it["holes"] for it in p["sides"]], [1, 1])
        self.assertAlmostEqual(p["sides"][0]["gap"], 60.0, places=3)
        self.assertEqual(p["sides"][0]["c"], [0.0, 0.0, 5.0])
        self.assertEqual(p["sides"][1]["c"], [0.0, 0.0, 15.0])
        self.assertFalse(any(it.get("fitted") for it in p["sides"]))

    def test_single_side_merges_layers_and_ignores_off_axis(self):
        ns = load()
        holes = self._setup(ns)
        holes.append({"pos": [12.0, 0.0, 5.0], "D": 8.0})   # 12 mm off axis
        plan = ns["_plan"](GEO, holes, {"grab_grow": 5.0, "single_side": ["BOLT"]})
        p = plan[0]
        self.assertEqual(len(p["sides"]), 1)
        self.assertEqual(p["sides"][0]["n"], 12)
        self.assertEqual(p["sides"][0]["holes"], 2)

    def test_first_element_layer_around_hole(self):
        """Boundary ring of the hole + one ring of neighbours through SHELLs."""
        ns = load()
        base = ns["base"]
        base.grids.clear()
        base.grids.update({1: (4.0, 0.0, 5.0), 2: (0.0, 4.0, 5.0),
                           3: (-4.0, 0.0, 5.0), 4: (0.0, -4.0, 5.0),
                           5: (9.0, 0.0, 5.0), 6: (0.0, 9.0, 5.0)})
        ns["_mesh_adjacency"] = lambda: {1: {5}, 2: {6}, 3: set(), 4: set(),
                                         5: {1}, 6: {2}}
        plan = ns["_plan"](GEO, [{"pos": [0.0, 0.0, 5.0], "D": 8.0}], {"grab_grow": 5.0})
        side = plan[0]["sides"][0]
        self.assertEqual(side["grab"], "ring")
        self.assertEqual(side["nodes"], [1, 2, 3, 4, 5, 6])

    def test_washer_nodes_override_radius_grab(self):
        ns = load()
        holes = self._setup(ns)
        holes[0]["washer_nodes"] = {7, 8, 9}
        plan = ns["_plan"](GEO, holes, {"grab_grow": 5.0})
        side0, side1 = plan[0]["sides"]
        self.assertEqual(side0["nodes"], [7, 8, 9])
        self.assertEqual(side0["grab"], "washer")
        self.assertEqual(side1["grab"], "radius")

    def test_single_hole_is_treated_as_single_plate(self):
        ns = load()
        base = ns["base"]
        base.grids.update(ring_nodes(5.0))
        plan = ns["_plan"](GEO, [{"pos": [0.0, 0.0, 5.0], "D": 8.0}], {"grab_grow": 5.0})
        self.assertEqual(len(plan[0]["sides"]), 1)


class TestBuildAndPatch(unittest.TestCase):
    def test_allocates_ids_above_existing_grids_bars_and_properties(self):
        ns = load()
        base = ns["base"]
        base.grids.update(ring_nodes(5.0))
        base.grids.update(ring_nodes(15.0, start_id=7))
        base.grids[900005] = (100, 100, 100)
        base.cbars.append(FakeCbar(15000, 22000))
        base.props.append(FakePid(22000))
        base.holes = [([0.,0.,5.],8.), ([0.,0.,15.],8.)]
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            import json
            (work / "bolt_geo.json").write_text(json.dumps(GEO), encoding="utf-8")
            result = ns["build_connections"]({"work_dir": td})
            self.assertEqual(result["cbar"], 1)
            plan = json.loads((work / "plan.json").read_text())
            self.assertEqual(plan[0]["gids"], [900006, 900007])
            self.assertEqual(plan[0]["bar_eid"], 15001)
            self.assertEqual(plan[0]["bar_pid"], 22001)
            self.assertEqual(base.cbars[1].pid_obj.dims, {"DIM1": 8.0})

    def test_build_creates_two_rbe2_one_cbar_and_writes_dim1(self):
        ns = load()
        base = ns["base"]
        base.grids.update(ring_nodes(5.0))
        base.grids.update(ring_nodes(15.0, start_id=7))
        base.holes = [([0.0, 0.0, 5.0], 8.0), ([0.0, 0.0, 15.0], 8.0)]
        with tempfile.TemporaryDirectory() as td:
            work = Path(td)
            (work / "bolt_geo.json").write_text(
                __import__("json").dumps(GEO), encoding="utf-8")
            result = ns["build_connections"]({"work_dir": td, "grab_grow": 5.0})
            self.assertEqual(result["bolts"], 1)
            self.assertEqual(result["rbe2"], 2)
            self.assertEqual(result["cbar"], 1)
            self.assertEqual(len(result["warnings"]), 2)
            self.assertTrue(all("angular gap" in w for w in result["warnings"]))
            self.assertEqual(len(result["sides"]), 2)
            self.assertEqual(base.deleted, 2)

            centers = (work / "bolt_centers.nas").read_text(encoding="utf-8")
            self.assertIn("GRID,900001,,0.0000,0.0000,5.0000", centers)
            self.assertIn("GRID,900002,,0.0000,0.0000,15.0000", centers)

            bars = (work / "bars.nas").read_text(encoding="utf-8")
            self.assertIn("PBARL,10001,1,,ROD,8.00", bars)
            self.assertIn("CBAR,10001,10001,900001,900002,", bars)
            self.assertEqual(len(base.cbars), 1)
            self.assertEqual(base.cbars[0].pid_obj.dims, {"DIM1": 8.0})

    def test_single_side_builds_no_cbar(self):
        ns = load()
        base = ns["base"]
        base.grids.update(ring_nodes(5.0))
        base.holes = [([0.0, 0.0, 5.0], 8.0)]
        with tempfile.TemporaryDirectory() as td:
            (Path(td) / "bolt_geo.json").write_text(
                __import__("json").dumps(GEO), encoding="utf-8")
            result = ns["build_connections"]({"work_dir": td, "grab_grow": 5.0})
            self.assertEqual(result["rbe2"], 1)
            self.assertEqual(result["cbar"], 0)
            bars = (Path(td) / "bars.nas").read_text(encoding="utf-8")
            self.assertNotIn("CBAR", bars)
            self.assertNotIn("PBARL", bars)
            self.assertEqual(base.cbars, [])

    def test_patch_pbarl_dims_only_missing_rows(self):
        ns = load()
        with tempfile.TemporaryDirectory() as td:
            p = Path(td) / "out.nas"
            l1 = "PBARL   " + "%8d" % 10001 + " " * 24
            l2 = "PBARL   " + "%8d" % 10002 + " " * 24
            l3 = "PBARL   " + "%8d" % 10003 + " " * 24 + "    6.00"
            p.write_text("BEGIN BULK\n%s\n%s\n%s\nENDDATA\n" % (l1, l2, l3),
                         encoding="utf-8")
            n = ns["patch_pbarl_dims"](str(p), {10001: 8.5, 10003: 9.0})
            self.assertEqual(n, 1)
            lines = p.read_text(encoding="utf-8").splitlines()
            self.assertEqual(lines[1], l1 + "%8.2f" % 8.5)
            self.assertEqual(len(lines[1]), 48)
            self.assertEqual(lines[1][40:48], "    8.50")
            self.assertEqual(lines[2], l2)
            self.assertEqual(lines[3], l3)


if __name__ == "__main__":
    unittest.main(verbosity=2)
