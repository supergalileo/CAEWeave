"""Blind pixel recognition with separate references from the registered handbook."""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
import time
from collections import Counter
from contextlib import closing

from . import index, ocr, table_ocr
from .handbook import SOURCE_SHA256
from .library import fingerprint

PAGES = (31, 32, 33, 38, 91, 119, 164, 200, 241, 317, 395, 560)
PROTOCOL = "0.5.1"
SAMPLE = 400
REVIEWED = 1539


def trigrams(text):
    return Counter(word[i:i+3] for word in re.findall(r"[一-鿿]{3,}", text)
                   for i in range(len(word)-2))


def page_test(pdf, engine):
    import pypdfium2 as pdfium

    results = []
    with pdfium.PdfDocument(pdf) as doc:
        for n in PAGES:
            page = doc[n-1]
            try:
                pixels = ocr.raster(page)
                start = time.monotonic()
                lines = ocr.read_page(engine, pixels)
                elapsed = time.monotonic() - start
                layer = page.get_textpage()
                try:
                    reference = trigrams(layer.get_text_bounded())
                finally:
                    layer.close()
            finally:
                page.close()
            found = trigrams("".join(r["text"] for r in lines))
            results.append(dict(page=n, hits=sum((found & reference).values()),
                                total=sum(reference.values()), seconds=round(elapsed, 2)))
    return results


def ratio(records):
    hits = sum(r["hits"] for r in records)
    total = sum(r["total"] for r in records)
    return dict(hits=hits, total=total, rate=hits / total if total else 0)


def test_pages(lib, pdf, name):
    if fingerprint(pdf) != SOURCE_SHA256:
        raise ValueError("对比测试仅使用已核对的原版手册")
    pages = page_test(pdf, ocr.engine(lib, name))
    return dict(model=name, protocol=PROTOCOL, source=SOURCE_SHA256, weights=ocr.MODELS[name],
                width=ocr.WIDTH, pages=pages, text=ratio(pages))


def samples(lib):
    """The previous review is an evaluation reference, never an inference input."""
    from PIL import Image

    dbpath = lib.local("materials/parameters.sqlite3")
    with closing(sqlite3.connect(dbpath.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        source = db.execute("SELECT digest FROM source").fetchone()
        if not source or source[0] != SOURCE_SHA256:
            raise ValueError("请先生成本版材料库")
        reviewed = {(r["image"], r["row_no"], r["col_no"]): r for r in
                    db.execute("SELECT * FROM cell_reviews WHERE state IN ('confirmed','corrected')")}
        hard, ordinary = [], []
        for part in db.execute("SELECT image,boxes,cells FROM fragments ORDER BY image"):
            filename = part["image"]
            grid = json.loads(part["boxes"])
            for i, row in enumerate(json.loads(part["cells"]), 1):
                for j, (text, state, _) in enumerate(row, 1):
                    ref = reviewed.get((filename, i, j))
                    if not ref and state != "agree":
                        continue
                    entry = dict(key=filename[:-4], row=i, col=j, box=grid[i-1][j-1], expected=text)
                    if ref:
                        if ref["replacement"] != text or state != "reviewed":
                            raise ValueError("复核记录与材料库不一致")
                        entry.update(id=ref["id"], old=ref["original"], proof=ref["proof"])
                        hard.append(entry)
                    else:
                        ordinary.append(entry)
    def order(e):
        return hashlib.sha256(f"{e['key']}:{e['row']}:{e['col']}".encode()).digest()
    if len(hard) != REVIEWED or len(ordinary) < SAMPLE:
        raise ValueError("需要完整的 1539 格复核记录及普通数字样本")
    selected = hard + sorted(ordinary, key=order)[:SAMPLE]
    groups = {}
    for entry in selected:
        groups.setdefault(entry["key"], []).append(entry)
    for key, entries in groups.items():
        with Image.open(lib.local(f"materials/images/{key}.png")) as image:
            for e in entries:
                digest = hashlib.sha256(image.crop(e["box"]).tobytes()).hexdigest()
                if e.get("proof", digest) != digest:
                    raise ValueError("样本图像与复核记录不一致")
                e["proof"] = digest
    return groups


def comparable(text):
    # Keep letter case, decimal places, subscript and exponent distinctions.
    return re.sub(r"\s+", "", text).replace("−", "-").replace("－", "-")


def cell_test(lib, groups, name):
    model = ocr.engine(lib, name)
    parts = [dict(key=key, boxes=[[e["box"] for e in entries]]) for key, entries in groups.items()]
    out = []
    for k in range(0, len(parts), 24):
        batch = parts[k:k+24]
        grids = table_ocr.recognize(batch, lib.local("materials/images"), model.text_rec)
        for part, grid in zip(batch, grids, strict=True):
            for e, observations in zip(groups[part["key"]], grid[0], strict=True):
                value = " ".join(r[0] for r in observations)
                out.append(dict(value=value, match=comparable(value) == comparable(e["expected"])))
    return out


def score(samples, results, hard):
    matches = [r["match"] for e, r in zip(samples, results, strict=True) if ("id" in e) == hard]
    return ratio([dict(hits=sum(matches), total=len(matches))])


def qualifies(old, new):
    for row in (old, new):
        if (row["hard"]["total"] != REVIEWED or row["numbers"]["total"] != SAMPLE
                or [p["page"] for p in row["pages"]] != list(PAGES)
                or not all(0 < p["total"] and 0 <= p["hits"] <= p["total"] for p in row["pages"])):
            return False
    return ([p["total"] for p in old["pages"]] == [p["total"] for p in new["pages"]]
            and new["text"]["rate"] >= max(.90, old["text"]["rate"])
            and new["hard"]["hits"] - old["hard"]["hits"] >= .05 * REVIEWED
            and new["numbers"]["hits"] >= .98 * SAMPLE)


def handbook(lib, ident):
    found = index.get(lib, ident)
    ref = found["card"].get("source", {})
    if found["status"] != "ok" or ref.get("sha256") != SOURCE_SHA256:
        raise ValueError("请使用登记的材料手册编号")
    path = lib.resolve(ref)
    if fingerprint(path) != SOURCE_SHA256:
        raise ValueError("材料手册已变化，请核对原件")
    return path


def report_text(report):
    lines = ["# CAEWeave V0.5 本地 OCR 对比", "",
             "《有限元分析常用材料参数手册》 · CPU · " + report["created"], "",
             "本轮通过型号为 " + ("、".join(report["approved"]) or "无，扫描书批处理保持暂停"), "",
             "| 模型 | 正文三字片段找回率 | 难格整格一致 | 普通数字一致 | 12 页识别用时 |",
             "|---|---:|---:|---:|---:|"]
    for row in report["results"]:
        fields = [f"{m['hits']}/{m['total']} ({m['rate']:.2%})"
                  for m in (row["text"], row["hard"], row["numbers"])]
        seconds = sum(p["seconds"] for p in row["pages"])
        lines.append(f"| {row['model']} | " + " | ".join(fields) + f" | {seconds:.1f} 秒 |")
    lines += ["", "## 取样和判定", "",
              "- 正文按 PDF 页序抽取 " + "、".join(map(str, PAGES)) + " 页，转成图片后识别。"
              "对原生文字层连续汉字的三字片段逐页计数，同一片段重复出现按两边较少次数计算。"
              "该指标不评价多余文本、英文、公式或版面顺序。",
              "- 难格使用已逐格复核的参考读数。用相同坐标裁图，识别时不传入参考答案。"
              "忽略间距和常见负号差异，区分上下标、大小写和小数位。原先的 AI 复核记录仍可能有误。",
              "- 数字从旧版两种读数一致的单元格中按位置哈希固定抽取，属于回归检查，可能偏向旧版。",
              "- 通过需同时满足正文找回率至少 90% 且不低于 v4，难格提高至少 5 个百分点，"
              "普通数字至少 98%。只允许通过的同版本模型做扫描书 OCR。",
              "- 计时仅含逐页识别，受本机负载影响。未改写已复核单元格。", "",
              "## 正文逐页对比", "", "| PDF 页序 | " + " | ".join(r["model"] for r in report["results"]) + " |",
              "|---|" + "---:|" * len(report["results"])]
    for i, n in enumerate(PAGES):
        cells = [r["pages"][i] for r in report["results"]]
        lines.append(f"| {n} | " + " | ".join(f"{p['hits']}/{p['total']}" for p in cells) + " |")
    return "\n".join(lines) + "\n"


def evaluate(lib, ident, candidates):
    from datetime import datetime

    pdf = handbook(lib, ident)
    groups = samples(lib)
    entries = [e for group in groups.values() for e in group]
    results = []
    for name in dict.fromkeys(["v4", *candidates]):
        row = test_pages(lib, pdf, name)
        reads = cell_test(lib, groups, name)
        row["hard"] = score(entries, reads, True)
        row["numbers"] = score(entries, reads, False)
        for e, result in zip(entries, reads, strict=True):
            e[name] = result
        results.append(row)
    return publish(lib, ident, entries, results, datetime.now().astimezone().isoformat(timespec="seconds"))


def publish(lib, ident, entries, results, created):
    handbook(lib, ident)
    approved = [r["model"] for r in results[1:] if qualifies(results[0], r)]
    directory = lib.local("reports/ocr-v05")
    ocr.save(directory / "cells.json", entries)
    report = dict(created=created, handbook=ident, protocol=PROTOCOL, results=results, approved=approved,
                  materials=fingerprint(lib.local("materials/parameters.sqlite3")),
                  cells=fingerprint(directory / "cells.json"))
    with ocr.atomic(directory / "对比报告.md") as tmp:
        tmp.write_text(report_text(report), encoding="utf8")
    ocr.save(directory / "benchmark.json", report)
    return dict(approved=approved, path=str(directory / "对比报告.md"), results=results)


def verify_cells(path, rows):
    """Recompute both scores from the individual predictions, including failures."""
    entries = json.loads(path.read_text(encoding="utf8"))
    if (len(entries) != SAMPLE + REVIEWED
            or len({(e["key"], e["row"], e["col"]) for e in entries}) != len(entries)):
        return False
    for row in rows:
        predictions = []
        for e in entries:
            read = e[row["model"]]
            if read["match"] is not (comparable(read["value"]) == comparable(e["expected"])):
                return False
            predictions.append(read)
        if row["hard"] != score(entries, predictions, True) or row["numbers"] != score(entries, predictions, False):
            return False
    return True


def require_pass(lib, name):
    path = lib.local("reports/ocr-v05/benchmark.json")
    if path.is_file():
        try:
            report = json.loads(path.read_text(encoding="utf8"))
            cells = lib.local("reports/ocr-v05/cells.json")
            old = report["results"][0]
            new = next(r for r in report["results"] if r["model"] == name)
            if (name in ocr.CANDIDATES and old["model"] == "v4" and name in report["approved"]
                    and report["protocol"] == PROTOCOL and qualifies(old, new)
                    and all(r["source"] == SOURCE_SHA256 and r["protocol"] == PROTOCOL
                            and r["weights"] == ocr.MODELS[r["model"]] and r["width"] == ocr.WIDTH
                            and r["text"] == ratio(r["pages"]) for r in [old, new])
                    and report["cells"] == fingerprint(cells) and verify_cells(cells, (old, new))
                    and report["materials"] == fingerprint(lib.local("materials/parameters.sqlite3"))
                    and ocr.ready(lib, name)):
                handbook(lib, report["handbook"])
                return
        except (StopIteration, IndexError, AttributeError, KeyError, TypeError, ValueError, FileNotFoundError):
            pass
    raise ValueError(f"{name} 尚未通过有效的材料手册测试，未处理扫描页。请查看 ocr-test 的对比报告")
