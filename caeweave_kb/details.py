"""Publish a separate local evidence view. No changes to searchable OCR or parameters."""
from __future__ import annotations

import json
import os
import re
import shutil
import tempfile
import uuid
from collections import Counter
from pathlib import Path

from . import crosscheck, detail_extract, formula, ocr, ocr_export, processed, scan
from .library import fingerprint, read_json


def material_grids(pages):
    for p in pages:
        for t in p["tables"]:
            if not re.fullmatch(r"\d+-\d+_\d+\.png", t["image"]):
                raise ValueError("材料图文件名无效")
            rows = [[dict(value=value, state=state, warn=state in ("uncertain", "conflict", "unresolved"))
                     for value, state, _ in row] for row in t["rows"]]
            yield dict(code=t["code"], page=p["number"], rows=rows, source="materials",
                       image="../../../../../materials/images/"+t["image"],
                       title=f'表 {t["code"]} {t["title"]}')


def apply_reviews(lib, meta, equations):
    # Edits are tied to the original PDF and the exact crop, never just a page number.
    path = lib.local("reviews/"+meta["source"]+"/equations.json")
    if not path.is_file():
        return
    edits = read_json(path)
    if edits.get("source") != meta["source"] or not isinstance(edits.get("items"), list):
        raise ValueError("公式对照记录与原件不符")
    by_key = {item["key"]: item for item in equations}
    seen = set()
    for edit in edits["items"]:
        key = edit["key"]
        item = by_key.get(key)
        if (not item or key in seen or edit.get("proof") != item["proof"]
                or not isinstance(edit.get("latex"), str) or not edit["latex"].strip()
                or edit.get("by") not in ("AI", "user")):
            raise ValueError("公式核对记录缺失、重复或与裁图不符，请检查 "+str(key))
        state = edit.get("state", "checked")
        if state not in {"checked", "source", "unresolved"} or not isinstance(edit.get("note", ""), str):
            raise ValueError("无效的公式核对状态")
        item["review"] = dict(latex=edit["latex"], by=edit["by"], state=state, note=edit.get("note", ""))
        seen.add(key)


def apply_cell_reviews(lib, meta, tables):
    """Apply checked readings to the same source, grid image, box and original text only."""
    path = lib.local("reviews/"+meta["source"]+"/cells.json")
    if not path.is_file():
        return
    review = read_json(path)
    by_key = {t["key"]: t for t in tables}
    if review.get("source") != meta["source"] or review.get("edition") != meta["data_sha256"]:
        raise ValueError("表格复核记录与阅读版本不符")
    seen = set()
    for group in review["tables"]:
        key = group["key"]
        t = by_key.get(key)
        if (not t or key in seen or group["proof"] != t["proof"] or group["code"] != t["code"]
                or group["page"] != t["page"] or not group["items"]):
            raise ValueError("无法匹配复核表格 "+key)
        seen.add(key)
        edits = {}
        for entry in group["items"]:
            i, j = entry["row"], entry["col"]
            if (type(i) is not int or type(j) is not int or not 1 <= i <= len(t["rows"])
                    or not 1 <= j <= len(t["rows"][i-1]) or (i, j) in edits):
                raise ValueError("无效或重复的单元格位置")
            c = t["rows"][i-1][j-1]
            if (entry["box"] != c["box"] or entry["original"] != c["value"]
                    or entry["by"] not in {"user", "AI"} or not isinstance(entry["value"], str)
                    or entry["state"] not in {"figure", "corrected", "confirmed", "blank", "source", "unresolved"}
                    or not isinstance(entry["note"], str)):
                raise ValueError(f"{key} 第 {i} 行第 {j} 列与复核记录不一致")
            edits[i, j] = entry
        t["reviews"] = list(edits.values())
        if "structure" in group:
            # A merged header can hide entire rows or columns. Keep the detected grid
            # separately and check the replacement partitions the whole original box.
            xs, ys, rows = (group["structure"][k] for k in ("xs", "ys", "rows"))
            if (xs != sorted(set(xs)) or ys != sorted(set(ys)) or len(ys) != len(rows)+1
                    or [xs[0], ys[0], xs[-1], ys[-1]] != t["box"]):
                raise ValueError("复核网格边界与原图不符")
            grid, covered = [], set()
            for i, values in enumerate(rows):
                row, j = [], 0
                for field in values:
                    while (i, j) in covered:
                        j += 1
                    rs, cs = field.get("rowspan", 1), field.get("colspan", 1)
                    if (not isinstance(field["value"], str) or not 1 <= rs <= len(rows)-i
                            or not 1 <= cs < len(xs)-j):
                        raise ValueError("复核网格跨度异常")
                    occupied = {(a, b) for a in range(i, i+rs) for b in range(j, j+cs)}
                    if occupied & covered:
                        raise ValueError("复核网格发生重叠")
                    covered.update(occupied)
                    row.append(dict(value=field["value"], box=[xs[j], ys[i], xs[j+cs], ys[i+rs]],
                                    state="reviewed", warn=False, rowspan=rs, colspan=cs))
                grid.append(row)
            if len(covered) != len(rows)*(len(xs)-1):
                raise ValueError("复核网格缺格")
            t["original_rows"], t["rows"] = t["rows"], grid
        else:
            for (i, j), entry in edits.items():
                cell = t["rows"][i-1][j-1]
                cell.update(original=entry["original"], value=entry["value"], state=entry["state"],
                            warn=entry["state"] in {"source", "unresolved"})


def summary(items, material_count, scanned, unmatched, votes):
    return dict(equations=len(items), numbered=sum(bool(q["label"]) for q in items),
                checked=sum("review" in q for q in items),
                formula_questions=sum(q.get("review", {}).get("state") in ("source", "unresolved")
                                      for q in items),
                reviewed_cells=sum(len(t.get("reviews", [])) for t in scanned),
                cell_questions=sum(c["warn"] for t in scanned for row in t["rows"] for c in row),
                syntax_flags=sum(bool(q["issues"]) for q in items),
                existing_grids=material_count, scanned_grids=len(scanned),
                tables=len({t["code"] for t in scanned}),
                continued=sum(t["continued"] for t in scanned),
                rows=sum(len(t["rows"]) for t in scanned),
                cells=sum(len(row) for t in scanned for row in t["rows"]),
                unmatched=len(unmatched), lines=len(votes),
                votes=dict(Counter(r["status"] for r in votes)))


def markdown(data):
    lines = ["# "+ocr_export.md(data["title"])+" · 公式摘录", "",
             "机器读数和 AI 对照结果都可能有误。工程使用前请逐式核对原件。", ""]
    for q in data["math"]:
        page = q["page"]
        label = q["label"] or "未编号"
        lines.extend([f"## PDF 第 {page} 页 · {label}", "",
                      f"[原页](../../index.html#{page}) · [原图]({q['key']}.png)", ""])
        if q.get("review"):
            review = q["review"]
            title = "AI 对照原图" if review["by"] == "AI" else "用户对照原图"
            if review.get("state") in ("source", "unresolved"):
                title += " · 原式有疑点，请勿直接用于计算"
            lines.extend([title, "", "    "+review["latex"].replace("\n", "\n    "), ""])
            if review.get("note"):
                lines.extend([ocr_export.md(review["note"]), ""])
        lines.extend(["模型原始读数" if q.get("review") else "模型读数 · 待核", "",
                      "    "+q["latex"].replace("\n", "\n    "), ""])
    return "\n".join(lines)


def write_evidence(lib, root, cache, data):
    """Stage immutable files first and publish the self-contained viewer last."""
    from PIL import Image

    name = "data-"+uuid.uuid4().hex
    view = lib.local(str((root / "review").relative_to(lib.root)))
    view.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(dir=view, prefix="stage-") as tmp:
        stage = Path(tmp) / "assets"
        stage.mkdir()
        for item in data["math"] + data["tables"]:
            if item.get("source") == "materials":
                continue
            image = item["key"] + ".png"
            item["image"] = name+"/"+image
            shutil.copyfile(cache/image, stage/image)
            with Image.open(stage/image) as im:
                import numpy as np

                if detail_extract.checksum(np.asarray(im)) != item["proof"]:
                    raise ValueError("裁图与证据指纹不符")
        data["assets"] = name
        text = json.dumps(data, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        (stage/"results.json").write_text(text, encoding="utf8")
        (stage/"equations.md").write_text(markdown(data), encoding="utf8")
        template = Path(__file__).with_name("detail_view.html").read_text(encoding="utf8")
        html = template.replace("/*DATA*/", text.replace("<", "\\u003c"))
        os.replace(stage, view / name)
    with ocr.atomic(view / "index.html") as tmp:
        tmp.write_text(html, encoding="utf8")
    return str(view/"index.html")


def run(lib, ident):
    card, pdf = scan.source(lib, ident)
    digest = card["source"]["sha256"]
    entry = processed.published(lib, card, digest)
    if not entry:
        raise ValueError("请先运行 ocr-export 导出本书的阅读副本")
    meta, path = entry
    pages = [json.loads(s) for s in path.read_text(encoding="utf8").splitlines()]
    if [p["number"] for p in pages] != list(range(1, meta["pages"]+1)):
        raise ValueError("阅读副本页序不连续")
    cache = lib.local("indexes/ocr-v06/"+meta["data_sha256"]+"/1")
    votes = crosscheck.compare(lib, pdf, pages, cache, meta["model"])
    for item in votes:
        page = pages[item["page"]-1]
        item["raster"] = page["raster_size"]
        item["image"] = f'../images/{item["page"]:05}.jpg'
    math = detail_extract.equations(lib, pdf, pages, digest, cache)
    apply_reviews(lib, meta, math)
    scanned, unmatched = detail_extract.grids(pdf, pages, cache)
    apply_cell_reviews(lib, meta, scanned)
    old = list(material_grids(pages))
    tables = sorted([*old, *scanned], key=lambda t: t["page"])
    for row in [*votes, *math, *tables]:
        row["heading"] = pages[row["page"]-1]["heading"]
    report = summary(math, len(old), scanned, unmatched, votes)
    data = dict(version="0.6", source=digest, edition=meta["data_sha256"], id=ident,
                title=card["title"], stats=report, tables=tables, math=math, votes=votes,
                unassigned=unmatched, formula_model=formula.FILES)
    if fingerprint(pdf) != digest or processed.published(lib, card, digest) != entry:
        raise ValueError("原件或阅读版本已变化，已取消发布")
    root = path.parent
    output = write_evidence(lib, root, cache, data)
    ocr_export.refresh_reader(root, pages, card, pdf)
    return dict(detail=output, stats=report, shelf=ocr_export.shelf(lib))
