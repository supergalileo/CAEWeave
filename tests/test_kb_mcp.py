"""Read-only MCP tests against temporary local and public fixtures."""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from importlib.util import find_spec
from pathlib import Path

from mcp import ClientSession, StdioServerParameters
from mcp.client.stdio import stdio_client

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from caeweave_kb import catalog, index
from caeweave_kb.library import Library, fingerprint, initialize, read_json


class TestCatalog(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        root = Path(tmp.name) / "测试 资料"
        initialize(root, ROOT)
        self.lib = Library(root)
        self.view = catalog.Catalog(self.lib)
        self.addCleanup(self.view.close)
        private = self.lib.create("experience", None, ident="secret", title="隐藏标题")
        index.add(self.lib, private)
        doc = root / "01-Books" / "private-path.txt"
        doc.write_text("正文不能外发", encoding="utf-8")
        book = self.lib.create("reference", doc, ident="book", title="测试图书",
                               summary="内部摘要", keywords=["TESTBOOK"])
        book.update(mcp_catalog=True, page_count=100, passages=[
            {"chapter": "1.1 扭转刚度", "level": 2, "pdf_pages_1_based": [11],
             "personal_summary": "未授权笔记"},
            {"chapter": "1.2 优化", "level": 2, "pdf_pages_1_based": [18]},
        ])
        self.book = index.add(self.lib, book)

    def add_public(self):
        for path in sorted((ROOT / "examples/knowledge").glob("*.json")):
            index.add(self.lib, read_json(path))

    def test_private_data_not_searchable(self):
        self.add_public()
        with self.view.read() as db:
            self.assertEqual(db.execute("PRAGMA query_only").fetchone()[0], 1)
            with self.assertRaises(sqlite3.OperationalError):
                db.execute("DELETE FROM cards")
            self.assertEqual(catalog.search(db)["returned"], 4)
            for query in ("隐藏标题", "正文不能外发", "未授权笔记", "private-path", "内部摘要"):
                self.assertEqual(catalog.search(db, query)["returned"], 0)
            with self.assertRaises(ValueError):
                catalog.details(db, "secret")
            card = catalog.details(db, "book")["card"]
            for key in ("source", "summary", "passages", "external_sharing"):
                self.assertNotIn(key, card)
            self.assertEqual(card["section_count"], 2)
            results = catalog.sections(db, "book", limit=1)
            self.assertEqual(results["total"], 2)
            self.assertNotIn("personal_summary", results["sections"][0])
            self.assertEqual(catalog.sections(db, "book", offset=1)["sections"][0]["pdf_pages_1_based"], [18])
            self.assertEqual(catalog.sections(db, "book", query="1.1")["total"], 1)
            self.assertEqual(catalog.search(db, "扭转刚度", "reference")["results"][0]["id"], "book")
            with self.assertRaises(ValueError):
                catalog.sections(db, "book", limit=100000)

    def test_scope_filter_and_refresh(self):
        self.add_public()
        limited = catalog.Catalog(self.lib, ["personal"])
        self.addCleanup(limited.close)
        with limited.read() as db:
            self.assertEqual(catalog.search(db, scope="public")["returned"], 0)
            with self.assertRaises(ValueError):
                catalog.lookup(db, "model-mini-biw")
            self.assertEqual(catalog.search(db)["returned"], 1)
        path = Path(self.book["record"])
        data = read_json(path)
        data["mcp_catalog"] = False
        path.write_text(json.dumps(data), encoding="utf-8")
        index.rebuild(self.lib)
        with limited.read() as db:
            self.assertEqual(catalog.search(db)["returned"], 0)
        added = self.lib.create("case", None, title="简洁案例")
        added["mcp_catalog"] = True
        index.add(self.lib, added)
        with limited.read() as db:
            self.assertEqual(catalog.search(db, "简洁案例")["returned"], 1)
        self.lib.database.unlink()
        with self.assertRaises(FileNotFoundError), limited.read():
            self.fail("served a stale snapshot")

    def test_compare_without_guessing(self):
        self.add_public()
        with self.view.read() as db:
            ident = "case-subframe-torsion-showcase"
            result = catalog.compare(db, ident, {"torque_Nm": 760, "supports": "柔性衬套"})
            self.assertEqual(result["equal"], ["torque_Nm"])
            self.assertEqual(result["different"]["supports"]["current"], "柔性衬套")
            self.assertIn("units", result["missing"])
            self.assertIn("measurement", result["missing"])
            with self.assertRaises(ValueError):
                catalog.compare(db, ident, {"unknown": 123})
            with self.assertRaises(ValueError):
                catalog.compare(db, ident, {"torque_Nm": 760}, run_id="not-found")
            with self.assertRaises(ValueError):
                catalog.details(db, ident, kind="model")

    def test_stdio(self):
        self.add_public()

        def snapshot():
            return {p.name: fingerprint(p) for p in self.lib.root.rglob("*") if p.is_file()}

        before = snapshot()
        asyncio.run(self.exercise_stdio())
        self.assertEqual(before, snapshot())

    async def exercise_stdio(self):
        params = StdioServerParameters(command=sys.executable, args=[
            str(ROOT / "kb_mcp_server.py"), "--root", str(self.lib.root)
        ], env={**os.environ, "PYTHONUTF8": "1"})
        async with stdio_client(params) as (read, write):
            async with ClientSession(read, write) as client:
                await client.initialize()
                tools = (await client.list_tools()).tools
                self.assertEqual({t.name for t in tools}, {
                    "kb_status", "kb_search", "kb_get", "kb_sections", "kb_find_cases", "kb_search_text",
                    "kb_find_models", "kb_model_info", "kb_compare", "kb_material",
                })
                for tool in tools:
                    annotations = getattr(tool, "annotations", None)
                    if annotations is not None:
                        self.assertTrue(getattr(annotations, "readOnlyHint",
                                                getattr(annotations, "read_only_hint", False)))

                async def call(name, **args):
                    raw = await client.call_tool(name, args)
                    result = json.loads(raw.content[0].text)
                    self.assertTrue(result["ok"], result)
                    return result["data"]

                self.assertTrue((await call("kb_status"))["read_only"])
                self.assertEqual((await call("kb_search_text", query="正文不能外发"))["returned"], 0)
                if find_spec("numpy"):
                    related = await asyncio.wait_for(call("kb_search_text", query="BIW", semantic=True), 15)
                    self.assertEqual(related["returned"], 0)
                hit = (await call("kb_search", query="ERROR #2452"))["results"][0]
                self.assertIn("BEGIN BULK", hit["snippet"])
                self.assertGreater(hit["line"], 0)
                self.assertEqual((await call("kb_search", query="未授权笔记"))["returned"], 0)
                self.assertEqual((await call("kb_get", id="book"))["access"], "catalog")
                rows = await call("kb_sections", id="book", query="扭转")
                self.assertEqual(rows["sections"][0]["pdf_pages_1_based"], [11])
                model = (await call("kb_find_models", query="白车身"))["results"][0]
                info = await call("kb_model_info", id=model["id"])
                self.assertEqual(info["card"]["card_counts"]["CQUAD4"], 2)
                case = (await call("kb_find_cases", query="副车架"))["results"][0]
                check = await call("kb_compare", case_id=case["id"], current_context={"torque_Nm": 760})
                self.assertEqual(check["equal"], ["torque_Nm"])
                for name, args in [("kb_get", {"id": "secret"}), ("kb_search", {"limit": 1000})]:
                    raw = await client.call_tool(name, args)
                    self.assertFalse(json.loads(raw.content[0].text)["ok"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
