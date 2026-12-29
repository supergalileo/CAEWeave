"""Offline regression for G3 input mapping, physical patch and point connections."""
from pathlib import Path
import csv
import json
import math
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_patch import run, main as build_main


class PatchTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.root = Path(self.tmp.name)
        grids = [f"GRID,{y*3+x+1},0,{10*x}.0,{10*y}.0,0.0" for y in range(3) for x in range(3)]
        shells = ["CQUAD4,101,10,1,2,5,4", "CQUAD4,102,10,2,3,6,5",
                  "CQUAD4,103,10,4,5,8,7", "CQUAD4,104,10,5,6,9,8"]
        header = ["CEND", "SUBCASE 1", "SPC=1", "LOAD=2", "BEGIN BULK"]
        body = ["MAT1,20,70000.0,,0.3,2.7E-9", "PSHELL,10,20,2.0,20,,20", *grids, *shells,
                "SPC1,1,123456,1", "FORCE,2,9,0,100.0,0.0,0.0,1.0"]
        overlay = ["PSHELL,90,20,0.8"] + [s.replace(f",{101+i},10,",f",{105+i},90,") for i,s in enumerate(shells)]
        self.base = self.write("base.fem", "\n".join(["SOL 101", *header, *body, "ENDDATA"]))
        self.topo = self.write("overlay.fem", "\n".join(["SOL 200", *header, *body, *overlay, "DTPL,1,PSHELL,90", "ENDDATA"]))
        summary = self.write("summary.json", json.dumps({"max_eid_old":104,"max_eid_new":108,"selected":4,
            "overlay_pids":{"20":90},"target_subcase":1,"units":"mm-tonne"}))
        self.density = self.write("design.dens", "iter 0 4\n105 0.5\n106 0.5\n107 0.5\n108 0.5\niter 1 4\n105 0.9\n106 0.8\n107 0.7\n108 1.0\n")
        self.cfg = {"units":"mm-tonne","base_deck":str(self.base),"overlay_deck":str(self.topo),
                    "overlay_summary":str(summary),"density_file":str(self.density),"iteration":1,
                    "threshold":0.7,"budget_kg":1.0,"parents":{"10":{"side":-1,"thickness_mm":0.8,
                        "gap_mm":0.1,"material_mid":20}},"joint_model":{"type":"rigid_points",
                        "assumption":"rigid research only","min_spacing_mm":5,"edge_clearance_mm":0,
                        "sites_by_component":{"10:101":[3,7,9]}}}

    def tearDown(self):
        self.tmp.cleanup()

    def write(self, name, content):
        p = self.root / name
        p.write_text(content+"\n", encoding="ascii")
        return p

    def test_preview(self):
        source = self.base.read_bytes()
        output = self.root / "preview"
        result = run(self.cfg, output, "preview")
        self.assertEqual(result["status"], "GEOMETRY_PREVIEW")
        self.assertEqual(result["elements_retained"], 4)
        self.assertAlmostEqual(result["plate_mass_kg"], 400*0.8*2.7e-9*1000)
        component = result["components"][0]
        self.assertAlmostEqual(component["signed_offset_mm"], -1.5)
        self.assertAlmostEqual(component["area_patch_mm2"], 400)
        with (output/"joint_sites.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual(len(rows), 9)
        self.assertTrue(all(abs(float(r["patch_z"])+1.5) < 1e-9 for r in rows))
        self.assertTrue(all(int(r["patch_grid"]) > 108 for r in rows))
        self.assertEqual(self.base.read_bytes(), source)
        self.assertFalse((output/"torsion_R1_rigid.fem").exists())

    def test_research_build_preserves_g0(self):
        output = self.root / "build"
        result = run(self.cfg, output, "build")
        self.assertEqual(result["status"], "RIGID_RESEARCH_DECK_UNSOLVED")
        text = (output/"torsion_R1_rigid.fem").read_text()
        start = self.base.read_text().split("ENDDATA")[0]
        self.assertTrue(text.startswith(start))
        self.assertEqual(text.count("ENDDATA"), 1)
        self.assertEqual(text.count("RBE2,"), 3)
        self.assertIn("SOL 101", text)
        self.assertNotIn("DTPL", text)
        self.assertEqual(result["components"][0]["joint_count"], 3)

    def test_wrong_density_domain_rejected(self):
        self.density.write_text("iter 1 4\n105 0.7\n106 0.9\n107 0.8\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "incomplete"):
            run(self.cfg, self.root/"bad", "preview")

    def test_duplicate_density_rejected(self):
        self.density.write_text("iter 1 4\n105 0.7\n105 0.8\n107 0.9\n108 1.0\n", encoding="ascii")
        with self.assertRaisesRegex(ValueError, "Duplicate"):
            run(self.cfg, self.root/"bad", "preview")

    def test_changed_base_rejected(self):
        self.topo.write_text(self.topo.read_text().replace("GRID,2,0,10.0", "GRID,2,0,11.0"))
        with self.assertRaisesRegex(ValueError, "G0 and G2"):
            run(self.cfg, self.root/"bad", "preview")

    def test_blocked_nodes_rejected(self):
        self.cfg["joint_model"]["sites_by_component"]["10:101"] = [1,7,9]
        with self.assertRaisesRegex(ValueError, "rigid/SPC/MPC"):
            run(self.cfg, self.root/"bad", "build")

    def test_collinear_joint_rejected(self):
        self.cfg["joint_model"]["sites_by_component"]["10:101"] = [7,8,9]
        with self.assertRaisesRegex(ValueError, "collinear"):
            run(self.cfg, self.root/"bad", "build")

    def test_budget_rejected(self):
        self.cfg["budget_kg"] = 0.0001
        with self.assertRaisesRegex(ValueError, "exceeds budget"):
            run(self.cfg, self.root/"bad", "build")

    def test_reversed_winding_rejected(self):
        self.base.write_text(self.base.read_text().replace("102,10,2,3,6,5", "102,10,2,5,6,3"))
        self.topo.write_text(self.topo.read_text().replace("102,10,2,3,6,5", "102,10,2,5,6,3")
                             .replace("106,90,2,3,6,5", "106,90,2,5,6,3"))
        with self.assertRaisesRegex(ValueError, "winding"):
            run(self.cfg, self.root/"bad", "preview")

    def test_calibrated_joint_cards(self):
        joint = self.cfg["joint_model"]
        joint.update(type="calibrated_cbush", stiffness=[1000,2000,2000,0,10,10],
                     calibration_source="synthetic card-layout test")
        out = self.root/"bush"
        result = run(self.cfg,out,"build")
        self.assertEqual(result["status"],"CALIBRATED_JOINT_DECK_UNSOLVED")
        cards = (out/"patch_cards.inc").read_text().splitlines()
        self.assertEqual(sum(s.startswith("CBUSH,") for s in cards),3)
        pbush = next(s for s in cards if s.startswith("PBUSH,"))
        self.assertEqual(list(map(float,pbush.split(",")[3:])),joint["stiffness"])
        grids = {int(s.split(",")[1]) for s in cards if s.startswith("GRID,")}
        self.assertTrue(all(int(s.split(",")[5]) in grids for s in cards if s.startswith("CBUSH,")))
        self.assertTrue((out/"torsion_R1_cbush.fem").exists())

    def make_two_component_case(self):
        """Two disjoint 2-shell strips under one parent PID: keys 10:101 and 10:103."""
        sub = self.root / "two"
        sub.mkdir()
        grids = []
        for y in range(3):
            for x in range(3):
                grids.append(f"GRID,{y*3+x+1},0,{10*x}.0,{10*y}.0,0.0")
                grids.append(f"GRID,{11+y*3+x},0,{100+10*x}.0,{10*y}.0,0.0")
        shells = ["CQUAD4,101,10,1,2,5,4", "CQUAD4,102,10,2,3,6,5",
                  "CQUAD4,103,10,11,12,15,14", "CQUAD4,104,10,12,13,16,15"]
        header = ["CEND", "SUBCASE 1", "SPC=1", "LOAD=2", "BEGIN BULK"]
        body = ["MAT1,20,70000.0,,0.3,2.7E-9", "PSHELL,10,20,2.0,20,,20", *grids, *shells,
                "SPC1,1,123456,1", "FORCE,2,9,0,100.0,0.0,0.0,1.0"]
        overlay = ["PSHELL,90,20,0.8"] + [s.replace(f",{101+i},10,", f",{105+i},90,")
                                          for i, s in enumerate(shells)]
        (sub / "base.fem").write_text("\n".join(["SOL 101", *header, *body, "ENDDATA"]) + "\n", encoding="ascii")
        (sub / "overlay.fem").write_text("\n".join(["SOL 200", *header, *body, *overlay,
                                                    "DTPL,1,PSHELL,90", "ENDDATA"]) + "\n", encoding="ascii")
        summary = sub / "summary.json"
        summary.write_text(json.dumps({"max_eid_old":104,"max_eid_new":108,"selected":4,
            "overlay_pids":{"20":90},"target_subcase":1,"units":"mm-tonne"}), encoding="ascii")
        density = sub / "design.dens"
        density.write_text("iter 1 4\n105 0.9\n106 0.8\n107 0.7\n108 1.0\n", encoding="ascii")
        cfg = {"units":"mm-tonne","base_deck":str(sub/"base.fem"),"overlay_deck":str(sub/"overlay.fem"),
               "overlay_summary":str(summary),"density_file":str(density),"iteration":1,
               "threshold":0.7,"budget_kg":1.0,"parents":{"10":{"side":1,"thickness_mm":0.8,
                    "gap_mm":0.0,"material_mid":20}},"joint_model":{"type":"rigid_points",
                    "assumption":"rigid research only","min_spacing_mm":5,"edge_clearance_mm":0,
                    "sites_by_component":{"10:103":[11,15,16]}}}
        return cfg, sub

    def test_single_component_selection_by_config(self):
        cfg, sub = self.make_two_component_case()
        cfg["components"] = ["10:103"]
        out = self.root / "one_cfg"
        res = run(cfg, out, "preview")
        self.assertEqual(res["elements_retained"], 2)
        self.assertEqual([c["key"] for c in res["components"]], ["10:103"])
        self.assertEqual(res["component_selection"]["available"], ["10:101", "10:103"])
        self.assertEqual(res["component_selection"]["selected"], ["10:103"])
        with (out/"joint_sites.csv").open() as f:
            rows = list(csv.DictReader(f))
        self.assertEqual({r["component"] for r in rows}, {"10:103"})
        self.assertEqual(len(rows), 6)
        # CLI --component overrides the config list
        out2 = self.root / "one_cli"
        res2 = run(cfg, out2, "preview", components=["10:101"])
        self.assertEqual([c["key"] for c in res2["components"]], ["10:101"])
        self.assertEqual(res2["elements_retained"], 2)
        # main() argument path
        out3 = self.root / "one_main"
        cfg["components"] = []
        cfgp = self.root / "two_cfg.json"
        cfgp.write_text(json.dumps(cfg), encoding="utf-8")
        self.assertEqual(build_main([str(cfgp), "--out", str(out3), "--mode", "preview",
                                     "--component", "10:103"]), 0)
        rep3 = json.loads((out3/"report.json").read_text(encoding="utf-8"))
        self.assertEqual(rep3["component_selection"]["selected"], ["10:103"])

    def test_unknown_or_small_component_rejected(self):
        cfg, sub = self.make_two_component_case()
        cfg["components"] = ["10:999"]
        with self.assertRaisesRegex(ValueError, "Unknown component"):
            run(cfg, self.root/"bad_unknown", "preview")
        cfg["components"] = ["10:103"]
        cfg["min_component_elements"] = 3   # each strip is only 2 shells
        with self.assertRaisesRegex(ValueError, "smaller than min_component_elements"):
            run(cfg, self.root/"bad_small", "preview")

    def test_build_only_selected_component(self):
        cfg, sub = self.make_two_component_case()
        cfg["components"] = ["10:103"]
        cfg["budget_kg"] = 0.02
        out = self.root / "one_build"
        res = run(cfg, out, "build")
        self.assertEqual(res["status"], "RIGID_RESEARCH_DECK_UNSOLVED")
        self.assertEqual(res["elements_retained"], 2)
        self.assertEqual(res["components"][0]["joint_count"], 3)
        text = (out/"torsion_R1_rigid.fem").read_text()
        self.assertEqual(text.count("RBE2,"), 3)
        masters = {int(ln.split(",")[2]) for ln in text.splitlines() if ln.startswith("RBE2,")}
        self.assertEqual(masters, {11, 15, 16})   # no joint from the unselected strip 10:101

    def test_uncalibrated_joint_rejected(self):
        self.cfg["joint_model"].update(type="calibrated_cbush",stiffness=[1000,2000,2000,0,0,0])
        with self.assertRaisesRegex(ValueError,"stiffness source"):
            run(self.cfg,self.root/"bad","build")


if __name__ == "__main__":
    unittest.main(verbosity=2)
