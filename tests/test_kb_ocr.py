"""Offline OCR safeguards. Synthetic PDFs and fake weights only."""
from __future__ import annotations

import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
sys.path.insert(0, str(Path(__file__).resolve().parent))

from test_kb_text import make_pdf

from caeweave_kb import catalog, index, ocr, ocr_bench, ocr_export, passages, scan
from caeweave_kb.library import Library, fingerprint, initialize

MODEL = "v6-small"
HAS_PDF = all(find_spec(x) for x in ("pypdfium2", "PIL", "numpy"))


class OCRTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "kb"
        initialize(self.root)
        self.lib = Library(self.root)

    def test_model_install_offline_and_invalid_download(self):
        asset = self.root / "mock.onnx"
        asset.write_bytes(b"valid")
        fake = {MODEL: {asset.name: fingerprint(asset)}}
        with patch.dict(ocr.MODELS, fake, clear=True), patch("urllib.request.urlopen") as network:
            self.assertFalse(ocr.models(self.lib)["models"][MODEL])
            self.assertTrue(ocr.models(self.lib, [MODEL], self.root)["models"][MODEL])
            installed = ocr.paths(self.lib, MODEL)[0]
            installed.write_bytes(b"previous")
            asset.write_bytes(b"wrong")
            with self.assertRaisesRegex(ValueError, "指纹"):
                ocr.models(self.lib, [MODEL], self.root)
            self.assertEqual(installed.read_bytes(), b"previous")
            network.assert_not_called()

    def test_gate_checks_every_dimension_and_sample_identity(self):
        def result(hard, numbers, text=95):
            pages = [dict(page=n, hits=text, total=100) for n in ocr_bench.PAGES]
            return dict(pages=pages, text=ocr_bench.ratio(pages),
                        hard=dict(hits=hard, total=1539), numbers=dict(hits=numbers, total=400))

        baseline = result(225, 400)
        self.assertTrue(ocr_bench.qualifies(baseline, result(302, 392)))
        for row in (result(301, 400), result(302, 391), result(302, 400, 94)):
            self.assertFalse(ocr_bench.qualifies(baseline, row))
        row = result(397, 400)
        row["pages"][0]["total"] += 1
        self.assertFalse(ocr_bench.qualifies(baseline, row))
        row["pages"].pop()
        self.assertFalse(ocr_bench.qualifies(baseline, row))
        self.assertNotEqual(ocr_bench.comparable("1.20"), ocr_bench.comparable("1.2"))
        self.assertEqual(ocr_bench.comparable("− 2.31"), "-2.31")

    def test_scores_recomputed_from_predictions(self):
        entries = [dict(key="test", row=i, col=1, expected="7", v4=dict(value="7", match=True))
                   for i in range(ocr_bench.SAMPLE + ocr_bench.REVIEWED)]
        for i in range(ocr_bench.REVIEWED):
            entries[i]["id"] = i + 1
        dest = self.root / "cells.json"
        ocr.save(dest, entries)
        row = dict(model="v4", hard=dict(total=1539, hits=1539, rate=1),
                   numbers=dict(total=400, hits=400, rate=1))
        self.assertTrue(ocr_bench.verify_cells(dest, [row]))
        entries[-1]["v4"]["value"] = "8"
        ocr.save(dest, entries)
        self.assertFalse(ocr_bench.verify_cells(dest, [row]))
        entries[-1]["v4"]["match"] = False
        ocr.save(dest, entries)
        self.assertFalse(ocr_bench.verify_cells(dest, [row]))

    def test_page_kinds_and_bookmarks(self):
        kinds = ocr_export.page_kinds(dict(pages=4, no_text_pages=[1, 4], image_pages=[1, 3]))
        self.assertEqual(list(kinds.values()), ["image", "text", "mixed", "blank"])
        outline = [dict(level=1, chapter="优化", pdf_pages_1_based=[2]),
                   dict(level=2, chapter="示例", pdf_pages_1_based=[3])]
        headings = list(ocr_export.headings(outline, 4))
        self.assertEqual(headings[-1], (4, 2, "优化", "示例"))
        self.assertEqual(headings[0][1], 1)

    def test_windows_reader_does_not_block_publication(self):
        dest = self.root / "db"
        src = self.root / "new"
        with closing(sqlite3.connect(dest)) as reader:
            reader.execute("CREATE TABLE previous(a)")
            with closing(sqlite3.connect(src)) as writer:
                writer.execute("CREATE TABLE fresh(b)")
            error = PermissionError()
            error.winerror = 5
            with patch("os.replace", side_effect=error):
                index.publish(src, dest)
            self.assertEqual(reader.execute("SELECT count(*) FROM fresh").fetchone()[0], 0)
            self.assertEqual(reader.execute("PRAGMA quick_check").fetchone()[0], "ok")

    @unittest.skipUnless(HAS_PDF, "optional image dependencies")
    def test_scan_gate_resume_publication_and_revocation(self):
        pdf = self.root / "01-Books" / "demo #1.pdf"
        make_pdf(pdf, image=True)
        card = self.lib.create("reference", pdf, ident="scan", title="test <demo>")
        card["mcp_catalog"] = True
        index.add(self.lib, card)
        digest = fingerprint(pdf)
        with self.assertRaisesRegex(ValueError, "尚未通过"):
            ocr_export.run(self.lib, None, MODEL, 1)
        self.assertFalse((self.root / "processed").exists())
        line = dict(text="优化案例</script>", confidence=.79, box=[[0, 0], [1, 0], [1, 1], [0, 1]])
        with patch.object(ocr_bench, "require_pass"), patch.object(ocr, "engine"), \
                patch.object(ocr, "read_page", return_value=[line]) as infer:
            self.assertEqual(scan.scan_pages(self.lib, pdf, digest, MODEL, [1], 1), 1)
            cache = scan.cache_folder(self.lib, digest, MODEL) / "00001.json"
            data = scan.cached(cache, digest, MODEL, 1)
            self.assertIsNone(scan.cached(cache, "wrong", MODEL, 1))
            self.assertIsNone(scan.cached(cache, digest, MODEL, 2))
            ocr.save(cache, dict(data, size=[]))
            self.assertIsNone(scan.cached(cache, digest, MODEL, 1))
            ocr.save(cache, dict(data, lines=[dict(line, box=["bad"] * 4)]))
            self.assertIsNone(scan.cached(cache, digest, MODEL, 1))
            ocr.save(cache, data)
            result = ocr_export.run(self.lib, None, MODEL, 1)
            self.assertEqual(infer.call_count, 1)
        book = result["books"][0]
        self.assertEqual((book["new"], book["review"], book["pages"]), (0, 1, 1))
        folder = Path(book["path"]).parent
        self.assertIn("test &lt;demo&gt;", Path(result["shelf"]).read_text(encoding="utf8"))
        self.assertNotIn("优化案例</script>", (folder / "index.html").read_text(encoding="utf8"))
        md = (folder / "chapters/00001.md").read_text(encoding="utf8")
        self.assertIn("demo%20%231.pdf#page=1", md)
        self.assertIn("OCR 待核", md)
        self.assertTrue((folder / "images/00001.jpg").is_file())
        self.assertFalse(ocr_export.run(self.lib, None, MODEL, 1)["books"])
        index.rebuild(self.lib)
        with closing(index.reader(self.lib)) as db:
            hits = passages.find(db, "优化案例")
            self.assertEqual(len(hits), 1)
            self.assertTrue(hits[0]["ocr"])
            self.assertEqual(hits[0]["pdf_page"], 1)
            self.assertTrue(passages.reports(db)[0]["source_scan"])
        view = catalog.Catalog(self.lib, ["personal"])
        try:
            with view.read() as db:
                self.assertEqual(catalog.search_text(db, "优化案例")["returned"], 0)
        finally:
            view.close()
        (folder / "pages.jsonl").write_text("bad", encoding="utf8")
        with self.assertRaisesRegex(ValueError, "不完整"):
            index.rebuild(self.lib)
        self.assertTrue(index.search(self.lib, "优化案例"))
        make_pdf(pdf, image=False)
        index.rebuild(self.lib)
        self.assertFalse(index.search(self.lib, "优化案例"))

    @unittest.skipUnless(HAS_PDF, "optional image dependencies")
    def test_native_export_never_calls_model(self):
        pdf = self.root / "01-Books" / "native.pdf"
        make_pdf(pdf)
        index.add(self.lib, self.lib.create("reference", pdf, ident="native"))
        with patch.object(scan, "scan_pages") as infer:
            book = ocr_export.run(self.lib, "native", MODEL, 1)["books"][0]
            infer.assert_not_called()
        self.assertEqual(book["ocr"], 0)
        with closing(index.reader(self.lib)) as db:
            hits = passages.find(db, "PRESSURE")
            self.assertEqual(len(hits), 1)
            self.assertNotIn("ocr", hits[0])


if __name__ == "__main__":
    unittest.main(verbosity=2)
