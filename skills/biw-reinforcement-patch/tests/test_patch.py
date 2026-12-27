"""Offline regression for G3 input mapping, physical patch and point connections."""
from pathlib import Path
import csv
import json
import math
import sys
import tempfile
import unittest

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from build_patch import run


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

    def test_uncalibrated_joint_rejected(self):
        self.cfg["joint_model"].update(type="calibrated_cbush",stiffness=[1000,2000,2000,0,0,0])
        with self.assertRaisesRegex(ValueError,"stiffness source"):
            run(self.cfg,self.root/"bad","build")


if __name__ == "__main__":
    unittest.main(verbosity=2)
