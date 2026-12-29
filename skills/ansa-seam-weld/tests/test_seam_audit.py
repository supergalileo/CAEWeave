"""A seam audit must index shell grids from both Nastran field formats."""
import importlib.util
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "scripts" / "seam_audit.py"
SPEC = importlib.util.spec_from_file_location("seam_audit", SCRIPT)
MOD = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MOD)


class TestSeamAudit(unittest.TestCase):
    def test_free_field_triangle_and_fixed_field_triangle(self):
        def fixed(*fields):
            return "".join(f"{str(field):<8}" for field in fields)

        with tempfile.TemporaryDirectory() as folder:
            root = Path(folder)
            (root / "a.nas").write_text(
                "GRID,1,,0.,0.,0.\nGRID,2,,1.,0.,0.\nGRID,3,,0.,1.,0.\n"
                "GRID,99,,9.,9.,9.\nCTRIA3,1,1,1,2,3\n", encoding="ascii")
            (root / "b.nas").write_text("\n".join([
                fixed("GRID", 1, "", 0., 0., 1.),
                fixed("GRID", 2, "", 1., 0., 1.),
                fixed("GRID", 3, "", 0., 1., 1.),
                fixed("CTRIA3", 1, 1, 1, 2, 3),
            ]), encoding="ascii")
            files, nodes, pids = MOD.load(folder)
            self.assertEqual(len(files), 2)
            self.assertEqual(len(nodes), 6)
            self.assertNotIn((0, 99), nodes)
            self.assertEqual(pids[(0, 3)], {(0, 1)})
            self.assertEqual(pids[(1, 3)], {(1, 1)})

    def test_empty_directory_fails(self):
        with tempfile.TemporaryDirectory() as folder:
            with self.assertRaises(ValueError):
                MOD.load(folder)


if __name__ == "__main__":
    unittest.main()
