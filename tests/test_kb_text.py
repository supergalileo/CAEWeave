"""Synthetic Word/PDF files. No external library or user documents needed."""
from __future__ import annotations

import json
import sys
import tempfile
import unittest
from contextlib import closing
from importlib.util import find_spec
from pathlib import Path
from unittest.mock import patch
from zipfile import ZipFile

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from caeweave_kb import catalog, index, passages
from caeweave_kb.extract import Extraction
from caeweave_kb.library import Library, initialize, read_json


def write_docx(path):
    with ZipFile(path, "w") as doc:
        doc.writestr("word/document.xml", """<w:document
            xmlns:w="http://schemas.openxmlformats.org/wordprocessingml/2006/main">
          <w:body>
           <w:p><w:r><w:t>2.1 测试</w:t></w:r></w:p>
           <w:p><w:r><w:t>白车身</w:t></w:r><w:r><w:t>扭转刚度</w:t></w:r>
              <w:del><w:r><w:t>删改信息</w:t></w:r></w:del></w:p>
           <w:tbl><w:tr><w:tc><w:p><w:r><w:t>壳厚</w:t></w:r></w:p></w:tc>
             <w:tc><w:p><w:r><w:t>123.45</w:t></w:r></w:p></w:tc></w:tr></w:tbl>
           <w:p><w:r><w:instrText>外部指令</w:instrText></w:r></w:p>
          </w:body></w:document>""")


def make_pdf(path, image=False):
    # A single page with either a text operator or a tiny raster XObject.
    commands = b"/Im Do" if image else b"BT /F 12 Tf 10 100 Td (PRESSURE TEST) Tj ET"
    objects = [
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R] /Count 1 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 300 200] /Contents 4 0 R "
        b"/Resources << /Font << /F 5 0 R >> /XObject << /Im 6 0 R >> >> >>",
        b"<< /Length %d >>\nstream\n%s\nendstream" % (len(commands), commands),
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
        b"<< /Subtype /Image /Type /XObject /Width 1 /Height 1 /ColorSpace /DeviceGray "
        b"/BitsPerComponent 8 /Length 1 >>\nstream\nX\nendstream",
    ]
    data = b"%PDF-1.4\n"
    offsets = []
    for number, item in enumerate(objects, 1):
        offsets.append(len(data))
        data += b"%d 0 obj\n%s\nendobj\n" % (number, item)
    xref = len(data)
    data += b"xref\n0 7\n0000000000 65535 f \n"
    for pos in offsets:
        data += b"%010d 00000 n \n" % pos
    path.write_bytes(data + b"trailer\n<< /Size 7 /Root 1 0 R >>\nstartxref\n%d\n%%%%EOF\n" % xref)


class PassageTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name) / "kb"
        initialize(self.root)
        self.lib = Library(self.root)
        self.path = self.root / "02-Standards" / "private-path.docx"
        write_docx(self.path)

    def test_paragraph_and_table(self):
        index.rebuild(self.lib)
        with closing(index.reader(self.lib)) as db:
            hit = passages.find(db, "白车身 扭转刚度")[0]
            self.assertEqual(hit["paragraph"], 2)
            self.assertIn("白车身扭转刚度", hit["snippet"])
            row = passages.find(db, "壳厚 123.45")[0]
            self.assertEqual((row["table"], row["row"]), (1, 1))
            for word in ["删改信息", "外部指令", "private-path", "不存在"]:
                self.assertEqual(passages.find(db, word), [])
            report = passages.reports(db)[0]
            self.assertEqual(report["state"], "indexed")
            self.assertEqual((report["paragraphs"], report["indexed_paragraphs"], report["rows"]), (3, 2, 1))
        self.assertEqual(index.search(self.lib, "壳厚")[0]["table"], 1)
        self.path.write_bytes(b"modified")
        index.rebuild(self.lib)
        self.assertEqual(index.search(self.lib, "壳厚"), [])

    @unittest.skipUnless(find_spec("pypdfium2"), "optional PDF dependency")
    def test_pdf_layer_and_image_only(self):
        make_pdf(self.root / "01-Books" / "normal.pdf")
        make_pdf(self.root / "01-Books" / "scan.pdf", image=True)
        index.rebuild(self.lib)
        with closing(index.reader(self.lib)) as db:
            result = passages.find(db, "pressure")
            self.assertEqual(len(result), 1)
            self.assertEqual(result[0]["pdf_page"], 1)
            items = {r["title"]: r for r in passages.reports(db)}
            self.assertEqual(items["scan"]["state"], "scan")
            self.assertEqual(items["scan"]["no_text_pages"], [1])
            self.assertEqual(items["normal"]["text_pages"], 1)

    def test_authorized_results_only(self):
        entry = self.lib.create("standard", self.path, title="规范", ident="spec")
        entry["mcp_catalog"] = True
        path = Path(index.add(self.lib, entry)["record"])
        view = catalog.Catalog(self.lib, ["personal"])
        self.addCleanup(view.close)
        for permission in ["off", "locations", "excerpts", "off"]:
            data = read_json(path)
            data["mcp_text"] = permission
            path.write_text(json.dumps(data), encoding="utf-8")
            index.rebuild(self.lib)
            with view.read() as db:
                for search in (catalog.search_text, catalog.search):
                    result = search(db, "白车身")
                    encoded = json.dumps(result, ensure_ascii=False)
                    self.assertNotIn("private-path", encoded)
                    self.assertEqual(result["returned"], int(permission != "off"))
                    if permission != "excerpts":
                        self.assertNotIn("扭转刚度", encoded)
                    else:
                        self.assertIn("扭转刚度", encoded)
                if permission == "locations" and find_spec("numpy"):
                    related = catalog.search_text(db, "BIW", semantic=True)
                    self.assertEqual(related["results"][0]["paragraph"], 2)
                    self.assertNotIn("snippet", related["results"][0])

    def test_bad_source_and_protected_rebuild(self):
        broken = self.root / "01-Books" / "broken.docx"
        broken.write_bytes(b"corrupt")
        report = index.rebuild(self.lib)
        self.assertEqual(len(report["warnings"]), 1)
        failure = Extraction({"state": "error", "reason": "temporary failure"})
        with patch.object(passages, "extract", return_value=failure):
            with self.assertRaisesRegex(ValueError, "已保留旧索引"):
                index.rebuild(self.lib)
        self.assertEqual(len(index.search(self.lib, "扭转刚度")), 1)

    def test_rebuild_from_cards_if_old_database_is_corrupt(self):
        index.rebuild(self.lib)
        self.lib.database.write_bytes(b"not a SQLite database")
        report = index.rebuild(self.lib)
        self.assertIn("原索引损坏", report["warnings"][0])
        self.assertEqual(index.search(self.lib, "扭转刚度")[0]["paragraph"], 2)

    def test_revision_filter_and_pagination(self):
        index.add(self.lib, self.lib.create("standard", self.path, ident="spec"))
        newer = self.path.with_name("revision2.docx")
        write_docx(newer)
        index.add(self.lib, self.lib.create("standard", newer, ident="spec", revision=2))
        with closing(index.reader(self.lib)) as db:
            self.assertEqual(passages.find(db, "扭转刚度", ident="spec")[0]["revision"], 2)
            self.assertEqual(passages.find(db, "扭转刚度", revision=1)[0]["revision"], 1)
            self.assertEqual(passages.find(db, "扭转刚度", offset=1), [])
            self.assertEqual(passages.find(db, "扭转刚度", kind="reference"), [])
            self.assertEqual(passages.find(db, "扭转刚度", ident="missing"), [])


if __name__ == "__main__":
    unittest.main(verbosity=2)
