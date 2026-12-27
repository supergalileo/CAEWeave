"""Read-only delivery-index regression tests, with no proprietary CAD."""
import csv
import json
import sys
import tempfile
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "scripts"))
from inventory import build_inventory, sha256, suggest


class InventoryTest(unittest.TestCase):
    def test_routing_is_conservative(self):
        cases = [
            ("R012", "WELD", "A", "connection_reference"),
            ("G017", "角玻璃", "A", "glass_scope_review"),
            ("O001", "六角法兰焊接螺母", "A", "hardware_interface_review"),
            ("O002", "焊接螺柱", "A", "bolt_candidate"),
            ("O003", "后三角窗玻璃立柱", "A", "structure_candidate"),
            ("O004", "螺纹衬套", "A", "sleeve_review"),
            ("B0041", "名称待核_A007S010438", "A007S010438", "unknown_review"),
        ]
        for instance, name, code, expected in cases:
            self.assertEqual(suggest(instance, name, code)[0], expected)

    def test_delivery_reconciliation_and_hashes(self):
        with tempfile.TemporaryDirectory() as temp:
            root = Path(temp)
            rows = []
            for instance, name, pose, count in [
                ("O001", "板", "恒等实例位置", 0),
                ("O002", "板", "非恒等装配矩阵", 0),
                ("R001", "连接参考", "恒等实例位置", 3),
            ]:
                path = root / (instance + "_A.CATPart")
                path.write_text(instance, encoding="utf-8")
                rows.append({"原索引": instance, "中文名称": name, "文件名": path.name,
                             "叶级零件号或参考源标识": "A", "类别": "参考" if count else "目标",
                             "QA_新文件SHA256": sha256(path), "装配位置处理": pose,
                             "参考Body测量记录数": count})
            index = root / "index.csv"
            with index.open("w", encoding="utf-8", newline="") as stream:
                writer = csv.DictWriter(stream, fieldnames=list(rows[0]))
                writer.writeheader()
                writer.writerows(rows)
            product = root / "body.CATProduct"
            product.write_text("assembly", encoding="utf-8")
            qa_file = root / "qa.json"
            qa_file.write_text(json.dumps({
                "CATPart文件数": 3, "目标单件数": 2, "完整连接参考库数": 1,
                "参考Body测量记录数": 3, "非恒等实例数": 1,
                "总装文件名": product.name, "总装SHA256": sha256(product),
            }), encoding="utf-8")
            ledger, result = build_inventory(root, index, qa_file, True)
            self.assertTrue(result["inventory_pass"])
            self.assertEqual(result["pose_review_ids"], ["O002"])
            self.assertEqual(result["instances_in_repeated_groups"], 2)
            self.assertIsNone(result["physical_connection_count"])
            self.assertTrue(all(row["disposition"] == "pending_review" for row in ledger))
            (root / "O002_A.CATPart").write_text("modified", encoding="utf-8")
            (root / "unexpected.CATPart").write_text("unknown", encoding="utf-8")
            _, result = build_inventory(root, index, qa_file, True)
            self.assertFalse(result["inventory_pass"])
            self.assertIn("SHA mismatch: O002_A.CATPart", result["errors"])
            self.assertIn("unindexed CAD: unexpected.catpart", result["errors"])


if __name__ == "__main__":
    unittest.main()
