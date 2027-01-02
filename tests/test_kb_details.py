"""V0.6 offline tests with synthetic equations and tables. Uses no model downloads."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_kb_text import make_pdf

from caeweave_kb import crosscheck, details, formula, index, layout, ocr, ocr_export
from caeweave_kb.library import Library, fingerprint, initialize

HAS_IMAGE = all(find_spec(s) for s in ("PIL", "cv2", "numpy", "pypdfium2"))


def line(text, x, y, u, v):
    return dict(text=text, box=[[x, y], [u, y], [u, v], [x, v]], confidence=.9)


class DetailTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "library"
        initialize(self.root)
        self.lib = Library(self.root)

    def test_vote_preserves_sensitive_differences(self):
        for values, status in [(("−2", "- 2", "-2"), "same"), (("2.0", "2", "2.0"), "support"),
                               (("R", "r", "r"), "different"), (("1", "1.0", "1.00"), "split"),
                               (("", "", "8"), "split"), (("", "", ""), "unread")]:
            reads = [dict(text=v) for v in values]
            self.assertEqual(crosscheck.vote(reads)[0], status)
            self.assertEqual(reads[0]["text"], values[0])

    def test_formula_gate_and_warnings(self):
        with self.assertRaisesRegex(ValueError, "latex"):
            from caeweave_kb import detail_extract
            detail_extract.equations(self.lib, None, [], "", None)
        self.assertTrue(formula.warnings("x_{2", True))
        self.assertTrue(formula.warnings("x=1", False))
        self.assertFalse(formula.warnings(r"x=\frac{1}{2}", True))
        self.assertFalse(formula.warnings(r"\begin{cases}\{a\}\\{}[b]\end{cases}", True))
        self.assertTrue(formula.warnings(r"x\\{y", True))
        self.assertTrue(formula.warnings("a+b"*10, True))

    def test_formula_weights_are_pinned(self):
        path = self.root / "encoder.onnx"
        path.write_bytes(b"good")
        with patch.dict(formula.FILES, {path.name: fingerprint(path)}, clear=True), \
                patch("urllib.request.urlopen") as net:
            path.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "校验"):
                formula.install(self.lib, self.root)
            self.assertFalse(formula.installed(self.lib))
            path.write_bytes(b"good")
            formula.install(self.lib, self.root)
            self.assertTrue(formula.installed(self.lib))
            net.assert_not_called()

    def test_review_bound_to_exact_crop_and_source(self):
        meta = {"source": "a"*64}
        record = dict(key="m1", proof="pixel", latex="x=1", by="AI")
        path = self.lib.local("reviews/"+meta["source"]+"/equations.json")
        ocr.save(path, dict(source=meta["source"], items=[record]))
        item = dict(key="m1", proof="other", latex="x=l")
        with self.assertRaisesRegex(ValueError, "裁图"):
            details.apply_reviews(self.lib, meta, [item])
        item["proof"] = "pixel"
        details.apply_reviews(self.lib, meta, [item])
        self.assertEqual(item["latex"], "x=l")
        self.assertEqual(item["review"]["latex"], "x=1")
        self.assertEqual(item["review"]["state"], "checked")
        record.update(state="unresolved", note="分隔符待核")
        ocr.save(path, dict(source=meta["source"], items=[record]))
        details.apply_reviews(self.lib, meta, [item])
        self.assertEqual(item["review"]["note"], "分隔符待核")
        self.assertEqual(item["review"]["state"], "unresolved")
        record["state"] = "invalid"
        ocr.save(path, dict(source=meta["source"], items=[record]))
        with self.assertRaisesRegex(ValueError, "状态"):
            details.apply_reviews(self.lib, meta, [item])

    def trial_grid(self):
        meta = dict(source="b"*64, data_sha256="edition")
        path = self.lib.local("reviews/"+meta["source"]+"/cells.json")
        box = [2, 4, 40, 42]
        cell = dict(box=box, value="lo", warn=True)
        table = dict(key="g", page=1, code="1-1", proof="img", box=box, rows=[[cell]])
        edit = dict(row=1, col=1, box=box, original="lo", by="AI", note="case", state="corrected", value="LO")
        group = dict(key="g", page=1, code="1-1", proof="img", items=[edit])
        record = dict(source=meta["source"], edition="edition", tables=[group])
        return meta, path, table, record

    def test_checked_cell_preserves_raw_reading_and_rejects_drift(self):
        meta, path, table, record = self.trial_grid()
        ocr.save(path, record)
        with self.assertRaisesRegex(ValueError, "阅读版本"):
            details.apply_cell_reviews(self.lib, dict(meta, data_sha256="new"), [table])
        details.apply_cell_reviews(self.lib, meta, [table])
        cell = table["rows"][0][0]
        self.assertEqual((cell["value"], cell["original"], cell["warn"]), ("LO", "lo", False))
        with self.assertRaisesRegex(ValueError, "不一致"):
            details.apply_cell_reviews(self.lib, meta, [table])
        record["tables"][0]["items"][0].update(original="LO", state="source")
        ocr.save(path, record)
        details.apply_cell_reviews(self.lib, meta, [table])
        self.assertTrue(cell["warn"])

    def test_checked_grid_can_restore_merged_headers_but_not_leave_holes(self):
        meta, path, table, record = self.trial_grid()
        rows = [[dict(value="LO", rowspan=2), dict(value="A", colspan=2)], [dict(value="1")]]
        group = record["tables"][0]
        group["structure"] = dict(xs=[2, 13, 24, 40], ys=[4, 22, 42], rows=rows)
        ocr.save(path, record)
        with self.assertRaisesRegex(ValueError, "缺格"):
            details.apply_cell_reviews(self.lib, meta, [table])
        rows[1].append(dict(value="2"))
        ocr.save(path, record)
        details.apply_cell_reviews(self.lib, meta, [table])
        self.assertEqual(table["original_rows"][0][0]["value"], "lo")
        self.assertEqual(table["rows"][0][0]["box"], [2, 4, 13, 42])
        self.assertEqual(table["rows"][0][1]["box"], [13, 4, 40, 22])
        self.assertEqual(table["rows"][1][0]["box"], [13, 22, 24, 42])

    def test_numbered_formula_not_caption_or_decimal(self):
        rows = [line("(7-10a)", 1200, 450, 1300, 480), line("(6.0)", 1200, 500, 1300, 530),
                line("(1-3)", 300, 200, 400, 240)]
        self.assertEqual([label for label, _ in layout.numbered(rows, [1400, 1900])], ["7-10a"])

    @unittest.skipUnless(HAS_IMAGE, "optional image dependencies")
    def test_grid_with_continuation_and_missing_values(self):
        import cv2
        import numpy as np

        page = np.full((480, 700), 255, np.uint8)
        for y in [110, 165, 225, 290]:
            cv2.line(page, (60, y), (640, y), 0, 2)
        for x in (200, 440):
            cv2.line(page, (x, 110), (x, 290), 0, 2)
        text = [line("表 2-18 卡片", 285, 72, 415, 99), line("A", 85, 121, 105, 143),
                line("PSOLID", 285, 176, 385, 214)]
        _, tables = layout.tables(page, text)
        self.assertEqual(len(tables), 1)
        t = tables[0]
        self.assertEqual([len(row) for row in t["rows"]], [3, 3, 3])
        self.assertEqual(t["rows"][1][1]["value"], "PSOLID")
        self.assertEqual(t["rows"][2][1]["value"], "")
        _, continued = layout.tables(page, [line("(续)", 575, 71, 610, 99)], t)
        self.assertEqual(continued[0]["code"], "2-18")
        self.assertTrue(continued[0]["continued"])
        page.fill(255)
        self.assertEqual(layout.tables(page, text)[1], [])

    @unittest.skipUnless(HAS_IMAGE, "optional image dependencies")
    def test_nearby_prose_excluded_and_tensor_bounded(self):
        import numpy as np

        img = np.full((180, 540), 255, np.uint8)
        img[20:36, 60:300] = 10
        img[79:114, 170:400] = 10
        img[139:159, 60:310] = 10
        x, y, u, v = layout.refine(img, [30, 58, 490, 127])
        self.assertGreater(y, 36)
        self.assertLess(v, 139)
        t = formula.tensor(img[y:v, x:u], 10)
        self.assertEqual(t.shape[-1] % 32, 0)
        self.assertLessEqual(t.shape[-1], 672)
        self.assertLessEqual(t.shape[-2], 192)

    @unittest.skipUnless(HAS_IMAGE, "optional image dependencies")
    def test_export_is_private_and_preserves_original_index(self):
        path = self.root / "01-Books/example.pdf"
        make_pdf(path)
        card = self.lib.create("reference", path, ident="demo", title="</script><b>demo</b>")
        index.add(self.lib, card)
        with self.assertRaisesRegex(ValueError, "ocr-export"):
            details.run(self.lib, "demo")
        first = ocr_export.run(self.lib, "demo", "v6-small", 1)
        original = Path(first["books"][0]["path"])
        data = original.parent / "pages.jsonl"
        before = [fingerprint(p) for p in (self.lib.database, path, data)]
        with patch.object(formula, "installed", return_value=True):
            result = details.run(self.lib, "demo")
        view = Path(result["detail"])
        self.assertNotIn("</script><b>demo", view.read_text(encoding="utf8"))
        self.assertIn("review/index.html", Path(result["shelf"]).read_text(encoding="utf8"))
        saved = json.loads(next(view.parent.glob("data-*/results.json")).read_text(encoding="utf8"))
        self.assertEqual(saved["source"], fingerprint(path))
        self.assertEqual(saved["stats"]["lines"], 0)
        self.assertEqual(before, [fingerprint(p) for p in (self.lib.database, path, data)])


if __name__ == "__main__":
    unittest.main(verbosity=2)
