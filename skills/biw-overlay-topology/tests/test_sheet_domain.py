"""Offline tests for full-body sheet-metal layout screening."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
import build_overlay as overlay
import postprocess
from test_overlay import deck_lines, bulk_body, quad, f8


class SheetDomain(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        d = Path(temp.name)
        self.model = d / "body.fem"
        extra = [f8("PSHELL") + f8(30) + f8(5) + f8(1.2), quad(103, 30, [1, 2, 3, 4])]
        self.model.write_text("\n".join(deck_lines(bulk_body() + extra)))
        self.cfg = dict(model=str(self.model), out=str(d / "out.fem"), moment_Nm=2000,
                        selection="sheet_metal", sheet_inventory="parts.csv",
                        budget={"volume_fraction": 0.1})
        self.config = d / "case.json"
        self.write()
        self.parts = d / "parts.csv"
        overlay.main([str(self.config), "--sheet-inventory", str(self.parts)])
        with self.parts.open(encoding="utf-8-sig") as f:
            self.rows = list(csv.DictReader(f))
        for row in self.rows:
            row.update(classification="exclude" if row["pid"] == "30" else "sheet",
                       evidence="fixture BOM")

    def write(self):
        self.config.write_text(json.dumps(self.cfg))

    def save(self):
        with self.parts.open("w", newline="") as f:
            w = csv.DictWriter(f, fieldnames=self.rows[0].keys())
            w.writeheader()
            w.writerows(self.rows)

    def test_full_domain_excludes_non_sheet_even_with_same_material(self):
        self.save()
        self.assertEqual(overlay.main([str(self.config)]), 0)
        result = json.loads(self.config.with_name("out_summary.json").read_text(encoding="utf8"))
        self.assertEqual(result["selected"], 3)
        self.assertEqual(result["sheet_pids"], [10, 20])
        self.assertIsNone(result["mass_budget_kg"])
        self.assertEqual(result["purpose"], "layout_only")
        d = self.config.parent
        args = ["--deck", self.cfg["out"], "--summary", str(d / "out_summary.json"),
                "--dens", str(d / "test.dens"), "--csv", str(d / "locations.csv"),
                "--json", str(d / "post.json")]
        dens = d / "test.dens"
        dens.write_text("ITERATION 1\n500001 0.5\n")
        with self.assertRaises(SystemExit):
            postprocess.main(args)
        dens.write_text("ITERATION 1\n500001 0.5\n500002 0.5\n500003 0.5\n")
        postprocess.main(args)
        with (d / "locations.csv").open() as f:
            locations = list(csv.DictReader(f))
        self.assertEqual([row["source_pid"] for row in locations], ["10", "10", "20"])
        self.assertEqual(float(locations[0]["x_mm"]), 50)
        report = json.loads((d / "post.json").read_text(encoding="utf8"))
        self.assertGreater(report["virtual_mass_kg"], 0)

    def test_requires_complete_review(self):
        with self.assertRaises(SystemExit):
            overlay.main([str(self.config)])
        self.rows.pop()
        self.save()
        with self.assertRaises(SystemExit):
            overlay.main([str(self.config)])

    def test_rejects_pid_filter_and_stale_review(self):
        self.save()
        self.cfg["pids"] = [10]
        self.write()
        with self.assertRaises(SystemExit):
            overlay.main([str(self.config)])
        del self.cfg["pids"]
        self.write()
        self.model.write_text(self.model.read_text().replace("fixture", "revision"))
        with self.assertRaises(SystemExit):
            overlay.main([str(self.config)])


if __name__ == "__main__":
    unittest.main()
