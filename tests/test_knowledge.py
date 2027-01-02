"""Offline CAE knowledge library tests. Only read public fixtures and temp files."""
from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from caeweave_kb import index
from caeweave_kb.library import FOLDERS, Library, initialize, read_json, write_new


class KnowledgeTests(unittest.TestCase):
    def setUp(self):
        work = tempfile.TemporaryDirectory()
        self.addCleanup(work.cleanup)
        self.root = Path(work.name) / "有限元 资料"
        initialize(self.root, ROOT)
        self.lib = Library(self.root)

    def file(self, name, data):
        path = self.root / name
        path.parent.mkdir(exist_ok=True, parents=True)
        path.write_bytes(data if isinstance(data, bytes) else data.encode())
        return path

    def cli(self, *args, exit_code=0):
        env = dict(os.environ, CAEWEAVE_KB_ROOT=str(self.root))
        result = subprocess.run([sys.executable, "-m", "caeweave_kb", "--json", *args],
                                capture_output=True, cwd=ROOT, env=env, encoding="utf-8", timeout=30)
        self.assertEqual(result.returncode, exit_code, result.stderr)
        return json.loads(result.stderr if exit_code else result.stdout)

    def test_init_repeat_and_explicit_roots(self):
        card = self.lib.create("experience", None, title="记录")
        index.add(self.lib, card)
        self.cli("init")
        self.assertTrue(all((self.root / d).is_dir() for d in FOLDERS))
        self.assertEqual(self.cli("list")[0]["id"], card["id"])
        second = self.root.parent / "另一个项目"
        self.cli("init", "--root", str(second))
        self.assertEqual(index.search(Library(second), "记录"), [])
        with self.assertRaises(ValueError):
            initialize(self.root.parent)
        with self.assertRaises(ValueError):
            initialize(self.root, second)

    def test_import_examples_and_find_evidence(self):
        for path in sorted((ROOT / "examples/knowledge").glob("*.json")):
            self.assertEqual(self.cli("import-card", str(path))["warnings"], [])
        self.assertEqual(self.cli("index"), {"created": 0, "indexed": 3, "warnings": []})
        case = self.cli("search", "副车架 扭转刚度", "--kind", "case")[0]
        data = self.cli("get", case["id"])["card"]
        summary = read_json(ROOT / data["sources"]["summary"]["path"])
        self.assertEqual(data["runs"][0]["result"]["value"], summary["result"]["K_Nm_per_deg"])
        self.assertEqual(data["runs"][0]["verification"]["quality_warnings"],
                         summary["validation"]["recommended_range_warnings"])
        self.assertEqual(len(index.search(self.lib, "RBE2", kind="case")), 1)
        self.assertEqual(index.search(self.lib, "CQUAD4", kind="model")[0]["id"], "model-mini-biw")
        hit = self.cli("search", "ERROR #2452")[0]
        self.assertIn("BEGIN BULK", hit["snippet"])
        self.assertIn("#2452", hit["snippet"])
        path = ROOT / hit["origin"].removeprefix("repo:")
        self.assertIn("#2452", path.read_text(encoding="utf-8").splitlines()[hit["line"] - 1])
        self.assertIsNone(index.search(self.lib, "不可接受的单元质量错误")[0]["origin"])

    def test_discover_and_rebuild(self):
        path = self.file("07-Experience/子目录/衬套.md", "# 标题\n左右摆臂扭转刚度 RBE2\n")
        self.file("01-Books/壳单元.pdf", b"DO_NOT_INDEX")
        self.file("06-Models/支架.nas", "GRID 00001234")
        self.file("01-Books/.hidden/secret.md", "private")
        self.file("not-scanned.txt", "private")
        self.file("05-Cases/run.py", "raise Exception()")
        self.assertEqual(index.rebuild(self.lib, False)["indexed"], 0)
        result = index.rebuild(self.lib)
        self.assertEqual((result["indexed"], result["created"]), (3, 3))
        self.assertEqual(index.rebuild(self.lib)["created"], 0)
        tags = index.search(self.lib, "壳单元")
        self.assertEqual(tags[0]["kind"], "reference")
        for term in ["GRID", "DO_NOT_INDEX", "private", "raise", "RBE", "扭刚"]:
            self.assertEqual(index.search(self.lib, term), [])
        hit = index.search(self.lib, "扭转刚度 rbe2")[0]
        self.assertEqual(hit["line"], 2)
        self.assertEqual(hit["snippet"], "左右摆臂扭转刚度 RBE2")
        ref = index.get(self.lib, hit["id"])["card"]["source"]
        self.assertEqual(ref["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.lib.database.unlink()
        self.assertEqual(index.rebuild(self.lib, False)["indexed"], 3)
        self.assertEqual(index.search(self.lib, "衬套")[0]["id"], hit["id"])

    def test_move_external_root_and_keep_cards_portable(self):
        archive = self.root.parent / "archive"
        archive.mkdir()
        ref = archive / "样本.txt"
        ref.write_text("板厚灵敏度", encoding="utf-8")
        config = self.root / "library.json"
        config.write_text('{"format":1,"roots":{"docs":"../archive"}}', encoding="utf-8")
        lib = Library(self.root)
        self.assertEqual(index.rebuild(lib)["created"], 0)
        index.add(lib, lib.create("manual", ref, ident="portable"))
        self.assertEqual(index.get(lib, "portable")["card"]["source"]["path"], "样本.txt")
        backup = self.root.parent / "backup"
        backup.mkdir()
        (backup / ref.name).write_bytes(ref.read_bytes())
        config.write_text('{"format":1,"roots":{"docs":"../backup"}}', encoding="utf-8")
        ref.unlink()
        lib = Library(self.root)
        self.assertEqual(index.rebuild(lib)["warnings"], [])
        self.assertEqual(index.search(lib, "灵敏度")[0]["origin"], "docs:样本.txt")

    def test_unpinned_text_and_invalid_encoding(self):
        doc = self.file("04-Papers/论文.txt", "质量矩阵")
        self.file("07-Experience/旧笔记.txt", b"\xff\xfe")
        write_new(self.lib.records / "paper.json", self.lib.create("paper", doc))
        result = index.rebuild(self.lib)
        self.assertEqual(result["created"], 1)
        self.assertEqual(len(result["warnings"]), 2)
        self.assertEqual(index.search(self.lib, "质量矩阵")[0]["status"], "unverified")
        self.assertIn("UTF-8", index.search(self.lib, "旧笔记")[0]["issues"][0])

    def test_model_version_and_missing_dependency(self):
        path = self.file("06-Models/main.fem", "FAKE_DATA")
        dep = self.file("06-Models/body.nas", "GRID")
        self.cli("add", "model", str(path), "--id", "M1", "--include", str(dep),
                 "--solver", "OptiStruct", "--tag", "白车身", "--units", "mm-N-s")
        self.assertEqual(index.rebuild(self.lib)["indexed"], 1)
        self.assertEqual(index.search(self.lib, "白车身 OptiStruct")[0]["status"], "ok")
        dep.unlink()
        index.rebuild(self.lib)
        self.assertEqual(index.get(self.lib, "M1")["status"], "missing")
        self.cli("add", "model", str(path), "--id", "M1", exit_code=2)
        self.cli("add", "model", str(path), "--id", "M1", "--revision", "2", "--tag", "BIW")
        self.assertEqual(index.get(self.lib, "M1")["card"]["revision"], 2)
        self.assertEqual(index.get(self.lib, "M1", 1)["card"]["units_confirmed"], "mm-N-s")
        self.assertEqual(index.search(self.lib, "白车身"), [])
        self.assertEqual(len(index.search(self.lib, all_revisions=True)), 2)
        self.assertEqual(index.search(self.lib, "白车身", all_revisions=True)[0]["revision"], 1)
        self.assertEqual(index.search(self.lib, "FAKE_DATA"), [])

    def test_edit_delete_and_duplicate_card_atomicity(self):
        doc = self.file("02-Standards/条款.txt", "旧内容")
        index.rebuild(self.lib)
        hit = index.search(self.lib, "旧内容")[0]
        path = self.root / hit["record"]
        card = read_json(path)
        doc.write_text("新内容", encoding="utf-8")
        index.rebuild(self.lib)
        self.assertEqual(index.search(self.lib, "旧内容"), [])
        self.assertEqual(index.search(self.lib, "新内容"), [])
        self.assertEqual(index.get(self.lib, card["id"])["status"], "changed")
        self.assertEqual(read_json(path), card)
        card["title"] = "更新条款"
        path.write_text(json.dumps(card), encoding="utf-8")
        index.rebuild(self.lib)
        self.assertEqual(len(index.search(self.lib, "更新条款")), 1)
        bad = self.lib.records / "conflict.json"
        write_new(bad, card)
        with self.assertRaisesRegex(ValueError, "重复"):
            index.rebuild(self.lib)
        bad.write_text("{", encoding="utf-8")
        with self.assertRaises(ValueError):
            index.rebuild(self.lib)
        self.assertEqual(len(index.search(self.lib, "更新条款")), 1)
        bad.unlink()
        path.unlink()
        self.assertEqual(index.rebuild(self.lib, False)["indexed"], 0)
        self.assertEqual(index.search(self.lib), [])

    def test_import_cannot_overwrite_existing_hash_or_read_outside_roots(self):
        doc = self.file("01-Books/a.md", "新内容")
        card = self.lib.create("reference", doc)
        card["source"]["sha256"] = "0" * 64
        index.add(self.lib, card)
        self.assertEqual(index.get(self.lib, card["id"])["status"], "changed")
        self.assertEqual(index.search(self.lib, "新内容"), [])
        for rel in ["../outside", "/absolute", "..\\outside", str(doc)]:
            with self.assertRaises(ValueError):
                self.lib.resolve({"root": "personal", "path": rel})
        with self.assertRaises(ValueError):
            self.lib.resolve({"root": "unknown", "path": "x"})
        with self.assertRaises(ValueError):
            self.lib.locate(self.root.parent / "outside")
        with self.assertRaises(ValueError):
            self.lib.create("reference", doc, ident="../overwritten")

    def test_forbidden_link_outside_library(self):
        other = self.root.parent / "private"
        other.mkdir()
        (other / "private.txt").write_text("private", encoding="utf-8")
        link = self.root / "01-Books" / "link"
        if os.name == "nt":
            # Junctions exercise Windows reparse points without developer mode.
            import _winapi
            _winapi.CreateJunction(str(other), str(link))
        else:
            link.symlink_to(other, target_is_directory=True)
        self.assertEqual(index.rebuild(self.lib)["created"], 0)
        with self.assertRaises(ValueError):
            self.lib.resolve({"root": "personal", "path": "01-Books/link/private.txt"})

    def test_filters_and_literal_query(self):
        for scope in ("public", "local"):
            index.add(self.lib, self.lib.create("case", None, title="算例 " + scope, scope=scope,
                                               summary="PSHELL 线性分析", keywords=["刚度"]))
        self.assertEqual(len(index.search(self.lib, "PSHELL", limit=1)), 1)
        self.assertEqual(len(index.search(self.lib, "刚度", scope="local")), 1)
        self.assertEqual(index.search(self.lib, "刚度", kind="model"), [])
        self.assertEqual(index.search(self.lib, 'PSHELL" OR "secret'), [])
        self.assertEqual(index.search(self.lib, "刚度", scope="' OR 1=1 --"), [])
        for query in ("", "***", "字" * 513):
            with self.assertRaises(ValueError):
                index.search(self.lib, query)
        self.assertIn("error", self.cli("search", "*", exit_code=2))
        self.assertIn("error", self.cli("get", "none", exit_code=2))


if __name__ == "__main__":
    unittest.main(verbosity=2)
