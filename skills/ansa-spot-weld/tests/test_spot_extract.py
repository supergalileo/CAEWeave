"""Verify that filtered and no-face groups survive the extraction ledger."""
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace


class FakeBase:
    def Open(self, path):
        return 0

    def CurrentDeck(self):
        return "Nastran"

    def CollectEntities(self, deck, owner, kind):
        if kind == "PSHELL":
            return [SimpleNamespace(_id=i, _name=f"ref_{i}") for i in (1, 2, 3, 4)]
        return [] if owner._id == 4 else [owner._id]

    def BoundBox(self, faces):
        if faces == [3]:
            raise RuntimeError("cannot measure")
        return [0, 0, 0, 6, 6, 6]

    def GetFaceArea(self, face):
        return 100 if face == 1 else 1

    def New(self):
        pass


class ExtractionTest(unittest.TestCase):
    def test_group_counts_and_diagnostics(self):
        script = Path(__file__).resolve().parents[1] / "scripts" / "spot_extract.py"
        namespace = {"base": FakeBase(), "PARAMS": {"min_face_area": 2},
                     "_SPOT_AUTORUN": False}
        exec(compile(script.read_text(encoding="utf-8"), str(script), "exec"), namespace)
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp)
            (folder / "R002_A_WELD.CATPart").touch()
            out = folder / "extraction.json"
            namespace["extract"]({"folder": str(folder), "out_json": str(out)})
            payload = json.loads(out.read_text(encoding="utf-8"))
            record = payload["files"][0]
            self.assertEqual(record["pshell_groups"], 4)
            self.assertEqual(len(record["bodies"]), 2)
            self.assertEqual(record["filtered_groups"][0]["pid"], 2)
            self.assertEqual(record["no_face_groups"][0]["pid"], 4)
            self.assertEqual(payload["summary"]["unmeasured"], 1)
            self.assertEqual(payload["summary"]["filtered_groups"], 1)
            self.assertEqual(payload["summary"]["no_face_groups"], 1)


if __name__ == "__main__":
    unittest.main()
