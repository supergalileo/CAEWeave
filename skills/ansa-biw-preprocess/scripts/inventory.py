"""Preflight a BIW CATIA delivery index without opening or changing CAD.

The output is a routing proposal. Geometry, position and connection coverage
must still be verified in ANSA before a part can be accepted.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
from collections import Counter
from pathlib import Path


def sha256(path):
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for block in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(block)
    return digest.hexdigest()


def suggest(instance, name, code):
    """Names suggest a work queue, never an engineering exclusion or mesh pass."""
    if instance.startswith("R"):
        return "connection_reference", "R reference library; inventory individual bodies"
    if instance.startswith("G"):
        return "glass_scope_review", "fixed glass; choose body-only or bonded-glass scope"
    if not name or "名称待核" in name:
        return "unknown_review", "missing leaf name; inspect geometry and interface"
    if any(w in name for w in ("螺栓", "螺柱", "螺钉")):
        return "bolt_candidate", "may be a through-bolt or a single-side welded stud"
    if any(w in name for w in ("导套", "衬套", "螺套")):
        return "sleeve_review", "confirm metal insert versus compliant rubber bushing"
    if any(w in name for w in ("螺母", "垫圈", "铆钉", "卡扣")):
        return "hardware_interface_review", "confirm joint/interface role and duplication"
    if any(w in name for w in ("堵塞", "堵盖", "泡沫", "塑料", "密封", "绝缘", "NVH")):
        return "nonstructural_review", "check structural or interface role before exclusion"
    if any(w in name for w in ("铸件", "铸造", "锻件", "铸铝", "铸铁", "厚壁")):
        return "solid_review", "verify wall distribution before selecting solid or shell"
    if re.search(r"S\d{6}$", code):
        return "hardware_interface_review", "standard code; confirm type and interface"
    return "structure_candidate", "inspect thickness, continuity and load path before meshing"


def build_inventory(source, index, qa_file, verify_sha=False):
    with index.open(encoding="utf-8-sig", newline="") as stream:
        records = list(csv.DictReader(stream))
    qa = json.loads(qa_file.read_text(encoding="utf-8-sig"))
    rows, errors = [], []
    ids, names = set(), set()
    for record in records:
        instance = record["原索引"].strip()
        name = record["中文名称"].strip()
        filename = record["文件名"].strip()
        code = record["叶级零件号或参考源标识"].strip()
        if not re.fullmatch(r"[BOGR]\d+", instance) or instance in ids:
            errors.append(f"invalid or duplicate instance: {instance}")
        if (Path(filename).name != filename or not filename.startswith(instance + "_")
                or not filename.lower().endswith(".catpart") or filename.casefold() in names):
            errors.append(f"invalid or duplicate CAD name: {filename}")
            continue
        ids.add(instance)
        names.add(filename.casefold())
        path = source / filename
        expected_sha = record["QA_新文件SHA256"].strip().lower()
        if not re.fullmatch(r"[a-f0-9]{64}", expected_sha):
            errors.append(f"invalid indexed SHA: {instance}")
        if not path.is_file():
            errors.append(f"missing CAD: {filename}")
        elif verify_sha and sha256(path) != expected_sha:
            errors.append(f"SHA mismatch: {filename}")
        reference_count = int(record["参考Body测量记录数"] or 0)
        pose = record["装配位置处理"]
        if "非恒等" in pose:
            pose_status = "requires_assembly_transform"
        elif "恒等" in pose:
            pose_status = "identity_to_verify"
        else:
            pose_status = "unknown_transform"
        queue, reason = suggest(instance, name, code)
        rows.append({"instance_id": instance, "filename": filename, "leaf_code": code,
                     "name": name, "source_category": record["类别"],
                     "indexed_sha256": expected_sha, "reference_body_records": reference_count,
                     "pose_status": pose_status, "queue": queue, "reason": reason,
                     "disposition": "pending_review"})

    actual = {p.name.casefold() for p in source.iterdir() if p.suffix.lower() == ".catpart"}
    errors.extend(f"unindexed CAD: {filename}" for filename in sorted(actual - names))
    refs = [row for row in rows if row["queue"] == "connection_reference"]
    targets = [row for row in rows if row["queue"] != "connection_reference"]
    counts = {
        "CATPart文件数": len(rows), "目标单件数": len(targets),
        "完整连接参考库数": len(refs),
        "参考Body测量记录数": sum(row["reference_body_records"] for row in refs),
        "非恒等实例数": sum(row["pose_status"] == "requires_assembly_transform" for row in rows),
    }
    for key, count in counts.items():
        if count != qa.get(key):
            errors.append(f"delivery QA count mismatch: {key}, indexed {count}, QA {qa.get(key)}")
    product = source / qa["总装文件名"]
    if not product.is_file():
        errors.append(f"missing CATProduct: {product.name}")
    elif verify_sha and sha256(product) != qa["总装SHA256"].lower():
        errors.append(f"SHA mismatch: {product.name}")
    duplicates = Counter(row["leaf_code"] for row in targets)
    repeated = {code: count for code, count in duplicates.items() if count > 1}
    summary = {"inventory_pass": not errors, "hashes_recomputed": verify_sha,
               "counts": counts, "queues": dict(sorted(Counter(row["queue"] for row in rows).items())),
               "pose_review_ids": [row["instance_id"] for row in rows if row["pose_status"] != "identity_to_verify"],
               "repeated_target_leaf_groups": len(repeated), "instances_in_repeated_groups": sum(repeated.values()),
               "physical_connection_count": None, "engineering_dispositions_verified": False,
               "errors": errors}
    return rows, summary


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", type=Path, required=True)
    parser.add_argument("--index", type=Path, required=True)
    parser.add_argument("--qa", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--verify-sha", action="store_true", help="read and hash every delivery CAD file")
    args = parser.parse_args()
    rows, summary = build_inventory(args.source, args.index, args.qa, args.verify_sha)
    args.out.mkdir(parents=True, exist_ok=True)
    with (args.out / "inventory.csv").open("w", encoding="utf-8-sig", newline="") as stream:
        fields = list(rows[0]) if rows else ["instance_id"]
        writer = csv.DictWriter(stream, fieldnames=fields)
        writer.writeheader()
        writer.writerows(rows)
    (args.out / "inventory_summary.json").write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    print(json.dumps(summary, ensure_ascii=False, indent=2))
    return 0 if summary["inventory_pass"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
