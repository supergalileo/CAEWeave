"""Synthetic material fixtures. No handbook, network, model or CAE application required."""
from __future__ import annotations

import hashlib
import json
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from caeweave_kb import catalog, handbook, index, materials, reviews
from caeweave_kb.calibration import curve_headers
from caeweave_kb.library import Library, initialize
from caeweave_kb.readings import label_match, numeric


class MaterialsTest(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "材料测试"
        initialize(root)
        self.lib = Library(root)
        index.rebuild(self.lib)
        source = {"root": "personal", "path": "01-Books/demo.pdf", "sha256": handbook.SOURCE_SHA256}
        self.card = dict(id="demo", revision=1, title="测试手册", kind="reference", scope="personal",
                         source=source, mcp_catalog=True, mcp_text="locations")
        with closing(sqlite3.connect(self.lib.database)) as local:
            row = index.insert_card(local, self.card, "", "ok", [])
            local.execute("INSERT INTO passages VALUES (?,?,?,?,?,?,?,?,?)",
                          ("sample", "", "", row, "private", source["sha256"], "pdf", 1, 1))
            local.commit()
        self.path = root / "materials/parameters.sqlite3"
        self.path.parent.mkdir()
        cells = [[["X/MPa", "symbol", .95], ["Y", "symbol", .9]],
                 [["-2.19E-7", "agree", .99], ["", "blank", None]]]
        manifest = dict(source=source["sha256"],
                        grades=[dict(name="ZZ12钢（Z8）", chapter="钢", page=12, end=14),
                                dict(name="ZZ12B钢", chapter="钢", page=15, end=15)],
                        tables=[dict(code="2-1", grade_page=12, caption_page=12,
                                     title="测试模型（单位制mm-ton-s）",
                                     parts=[dict(page=13, key="2-1_1", cells=cells, boxes=[], raw=[])]),
                                dict(code="2-2", grade_page=12, caption_page=14, title="另一模型",
                                     parts=[dict(page=14, key="2-2_1", cells=cells, boxes=[], raw=[])])])
        with closing(sqlite3.connect(self.path)) as db:
            self.stats = materials.populate(db, manifest, self.card)

    def test_grade_and_distinct_sources(self):
        self.assertEqual(self.stats["parameters"], 2)
        result = materials.query(self.lib, "zz-12")
        self.assertEqual(result["total"], 2)
        self.assertEqual(len(result["materials"]), 1)
        self.assertEqual(result["results"][0]["unit_system"], "mm-ton-s")
        self.assertEqual(result["results"][0]["pdf_pages"], [13])
        self.assertEqual(result["results"][0]["caption_page"], 12)
        self.assertEqual(result["results"][0]["parameters"][0]["value"], "-2.19E-7")
        self.assertEqual(result["results"][0]["parameters"][0]["unit"], "MPa")
        self.assertEqual(materials.query(self.lib, "Z8", model="测试")["total"], 1)
        self.assertEqual(materials.query(self.lib, "Z8", table="表2-1")["total"], 1)
        self.assertEqual(materials.query(self.lib, "Z8", offset=1)["results"][0]["table"], "2-2")
        self.assertEqual(materials.query(self.lib, "ZZ12B")["total"], 0)
        self.assertEqual(len(materials.query(self.lib, "ZZ12", prefix=True)["materials"]), 2)
        self.assertEqual(materials.query(self.lib, "nonexistent")["materials"], [])
        with self.assertRaises(ValueError):
            materials.query(self.lib, "", prefix=True)

    def test_mcp_authorization_and_revocation(self):
        for permission in ("locations", "off"):
            self.card["mcp_text"] = permission
            with closing(sqlite3.connect(self.lib.database)) as db:
                db.execute("UPDATE cards SET data=?", (json.dumps(self.card),))
                db.commit()
            cat = catalog.Catalog(self.lib)
            self.addCleanup(cat.close)
            with cat.read() as view:
                if permission == "off":
                    with self.assertRaises(ValueError):
                        materials.query(self.lib, "ZZ12", view=view)
                else:
                    rows = materials.query(self.lib, "ZZ12", view=view)
                    self.assertEqual(rows["total"], 2)
                    for secret in ("demo.pdf", "parameters", "image", "cells", "-2.19E-7"):
                        self.assertNotIn(secret, json.dumps(rows))

    def test_changed_card_or_wrong_book(self):
        with closing(sqlite3.connect(self.lib.database)) as db:
            db.execute("UPDATE cards SET status='changed'")
            db.commit()
        with self.assertRaises(ValueError):
            materials.query(self.lib, "Z8")
        other = self.lib.root / "01-Books/other.pdf"
        other.write_bytes(b"unrelated")
        with self.assertRaises(ValueError):
            handbook.prepare(other, self.lib.root / "cache")
        self.assertFalse((self.lib.root / "cache").exists())

    def test_label_integrity(self):
        self.assertEqual(curve_headers("3-105_1", 8, 8), ["O₁", "O₂", "O₃"])
        self.assertEqual(curve_headers("3-105_1", 9, 8), [])
        self.assertEqual(numeric("−2.2E−6"), "-2.2E-6")
        self.assertIsNone(numeric("1.2.3"))
        self.assertIsNone(numeric("—"))
        self.assertIsNone(numeric("0.2②"))
        self.assertIsNone(numeric("10²"))
        self.assertFalse(label_match("E/MPa", "B/MPa", .99, .95))
        self.assertFalse(label_match("K2/GPa", "K₃/GPa", .99, .95))
        self.assertIn("6061t6", materials.aliases("6061-T6铝合金"))
        self.assertNotIn("6061", materials.aliases("6061-T6铝合金"))
        self.assertIn("ti6al4v", materials.aliases("TC4(Ti6Al4V)"))
        self.assertEqual(list(materials.parameters([[["A", "ocr", 1]], [["1", "agree", 1]]])), [])
        rows = [[["(A/B)/K⁻¹", "reviewed", .6], ["B", "unresolved", .8], ["C", "ocr", 1]],
                [["1", "agree", 1], ["2", "agree", 1], ["3", "unresolved", .9]]]
        self.assertEqual(list(materials.parameters(rows)), [(2, 1, "(A/B)", "K⁻¹", "1", "agree", "reviewed")])

    @unittest.skipUnless(find_spec("PIL"), "optional materials dependencies")
    def test_image_bound_reviews(self):
        from PIL import Image

        folder = self.path.parent
        images = folder / "images"
        images.mkdir()
        pic = Image.new("L", (48, 16), 255)
        pic.save(images / "2-1_1.png")
        boxes = [[x, 0, x+16, 16] for x in (0, 16, 32)]
        cells = [["<X>", "uncertain", .77], ["B", "uncertain", .8], ["?", "uncertain", 0]]
        part = dict(key="2-1_1", page=13, cells=[cells], boxes=[boxes], raw=[])
        table = dict(code="2-1", title="例表", grade_page=0, caption_page=13, parts=[part])
        manifest = dict(source="abc", grades=[], tables=[table])
        items = [dict(id=i, key=part["key"], page=13, row=1, col=i, old=cell[0], box=box,
                      proof=hashlib.sha256(pic.crop(box).tobytes()).hexdigest(), value=value,
                      note="看不清" if value is None else "")
                 for i, (cell, box, value) in enumerate(zip(cells, boxes, ["X₁", "B", None]), 1)]
        path = folder / "cell_reviews.json"
        self.assertEqual(reviews.apply_reviews(path, manifest, images), [])
        data = dict(source="abc", count=3, items=items, version=1)
        for change in (dict(source="xyz"), dict(count=4), dict(items=[*items[:2], dict(items[1], id=3)]),
                       *(dict(items=[*items[:2], dict(items[2], **bad)]) for bad in
                         [dict(row=0), dict(col=9), dict(page=14), dict(box=boxes[0]), dict(proof="bad"),
                          dict(old="stale"), dict(note=""), dict(value="")])):
            path.write_text(json.dumps({**data, **change}), encoding="utf8")
            with self.assertRaises(ValueError):
                reviews.apply_reviews(path, manifest, images)
            self.assertEqual(cells[0], ["<X>", "uncertain", .77])
        path.write_text(json.dumps(data), encoding="utf8")
        records = reviews.apply_reviews(path, manifest, images)
        self.assertEqual(cells, [["X₁", "reviewed", .77], ["B", "reviewed", .8], ["待确认", "unresolved", 0]])
        with closing(sqlite3.connect(":memory:")) as db:
            stats = materials.populate(db, manifest, self.card, records)
            self.assertEqual(stats["reviews"], dict(corrected=1, confirmed=1, unresolved=1))
            self.assertEqual(db.execute("SELECT original FROM cell_reviews WHERE id=1").fetchone()[0], "<X>")
        compound = dict(records[0], inline=True, value="R₀=2×10⁻³ s⁻¹，K=0.0020")
        cells[0][0] = compound["value"]
        with closing(sqlite3.connect(":memory:")) as db:
            stats = materials.populate(db, manifest, self.card, [compound])
            self.assertEqual(stats["reviews"]["unresolved"], 0)
            self.assertEqual(list(db.execute("SELECT row_no,col_no,label,unit,value FROM parameters ORDER BY rowid")),
                             [(1, 1, "R₀", "s⁻¹", "2E-3"), (1, 1, "K", "", "0.0020")])
        self.assertEqual(list(materials.inline_parameters(dict(compound, inline=False))), [])
        self.assertEqual(list(materials.inline_parameters(dict(records[2], inline=True))), [])
        for bad in ("K=1，K=2", "K=2②", "R=3×10⁻", "K=3 C=1"):
            with self.assertRaises(ValueError):
                list(materials.inline_parameters(dict(compound, value=bad)))
        reviews.write_reports(folder, records, "../demo.pdf")
        full, pending = [(folder / name).read_text(encoding="utf8") for name in reviews.REPORTS]
        self.assertIn("&lt;X&gt;", full)
        self.assertNotIn("&lt;X&gt;", pending)
        self.assertIn("看不清", pending)
        self.assertIn("data:image/png;base64,", pending)
        self.assertIn("../demo.pdf#page=13", pending)

    @unittest.skipUnless(find_spec("cv2") and find_spec("numpy"), "optional materials dependencies")
    def test_partial_grid_and_empty_cell(self):
        import numpy as np

        from caeweave_kb.table_ocr import crop

        pixels = np.full((181, 360), 255, dtype=np.uint8)
        pixels[[3, 60, 177], :] = 0
        pixels[119, 120:] = 0
        pixels[:, [120, 240]] = 0
        boxes = handbook.grid(pixels)
        self.assertEqual(list(map(len, boxes)), [3, 3, 3])
        self.assertEqual(boxes[1][0][-1], 177)
        self.assertEqual(boxes[2][0][1], boxes[2][0][3])
        self.assertIsNone(crop(pixels, boxes[2][0]))
        self.assertEqual(handbook.grid(np.full_like(pixels, 255)), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
