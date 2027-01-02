"""Publish page evidence, chapter Markdown and a searchable local reading copy."""
from __future__ import annotations

import html
import json
import os
import re
import sqlite3
import tempfile
import uuid
from collections import Counter, defaultdict
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from . import index, ocr, passages, scan
from .extract import pdf_text
from .handbook import SOURCE_SHA256
from .library import fingerprint
from .processed import edition, published

LOW_CONFIDENCE = .80


def page_kinds(info):
    empty, illustrated = set(info["no_text_pages"]), set(info["image_pages"])
    result = {}
    for n in range(1, info["pages"] + 1):
        if n in empty:
            result[n] = "image" if n in illustrated else "blank"
        else:
            result[n] = "mixed" if n in illustrated else "text"
    return result


def headings(outline, count):
    by_page = defaultdict(list)
    for section in outline:
        if not isinstance(section, dict) or not isinstance(section.get("chapter"), str):
            continue
        numbers = section.get("pdf_pages_1_based")
        for n in numbers[:1] if isinstance(numbers, list) else []:
            if type(n) is int and 1 <= n <= count:
                by_page[n].append((section.get("level", 1), section["chapter"]))
    chapter, heading, start = "卷首", "卷首", 1
    for n in range(1, count + 1):
        for level, title in by_page[n]:
            if level == 1:
                chapter, start = title, n
            heading = title
        yield n, start, chapter, heading


def material_tables(lib, digest):
    groups = defaultdict(list)
    if digest != SOURCE_SHA256:
        return groups
    path = lib.local("materials/parameters.sqlite3")
    if not path.is_file():
        return groups
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        if db.execute("SELECT digest FROM source").fetchone() != (digest,):
            raise ValueError("材料库与手册不匹配，未导出")
        for code, title, page, image, cells in db.execute(
                "SELECT f.code,t.title,f.page,f.image,f.cells FROM fragments f "
                "JOIN tables t ON t.code=f.code ORDER BY f.rowid"):
            if not re.fullmatch(r"\d+-\d+_\d+\.png", image):
                raise ValueError("材料库图片名不符合预期")
            groups[page].append(dict(code=code, title=title, image=image, rows=json.loads(cells)))
    return groups


def md(text):
    return re.sub(r"([\\`*_[\]<>|#])", r"\\\1", text.replace("\r", " ").replace("\n", " "))


def table_md(table):
    # Variable column counts and merged cells should not shift neighbouring values.
    lines = ["", f"#### 表 {table['code']} {md(table['title'])}", "",
             f"[核对表格原图](../../../../../materials/images/{table['image']})", "", "<table>"]
    for row in table["rows"]:
        fields = []
        for value, state, _ in row:
            value = "↖" if state == "merged" else html.escape(value)
            if state in ("uncertain", "conflict", "unresolved"):
                value += "（待核）"
            fields.append(f"<td>{value}</td>")
        lines.append("<tr>" + "".join(fields) + "</tr>")
    return "\n".join([*lines, "</table>", ""])


def chapter_md(pages, pdf):
    lines = [f"# {md(pages[0]['chapter'])}", "",
             "原书页序含封面。OCR 文字仅供检索，公式、图表及单位请核对原页。", ""]
    if any(p["tables"] for p in pages):
        lines.extend(["表格来自材料库。↖ 表示合并延续，空白和横线不代表零。", ""])
    for p in pages:
        n = p["number"]
        tag = "OCR 待核" if p["method"] == "ocr" else "原始文字层" if p["text"] else "无文字"
        href = pdf if pdf.startswith("file:") else "../" + pdf
        lines.extend([f"## {md(p['heading'])} · PDF 第 {n} 页", "",
                      f"[打开 PDF 原页]({href}#page={n}) · {tag}", ""])
        if p["text"]:
            lines.extend([md(line) + "  " for line in p["text"].splitlines()])
        else:
            lines.append("此页未提取到可检索文字，见原页。")
        if p["preview"]:
            lines.extend(["", f"[查看本页图像](../{p['preview']})"])
        lines.extend(table_md(t) for t in p["tables"])
        lines.append("")
    return "\n".join(lines)


def write_book(stage, pages, title, pdf):
    contents = [f"# {md(title)}", "", f"[打开原书]({pdf}) · [按页检索](index.html)", "",
                "保留原 PDF 页序。扫描文字和图表数据在使用前需对照原件。", ""]
    chapters = defaultdict(list)
    for p in pages:
        chapters[p["chapter_start"]].append(p)
    (stage / "chapters").mkdir()
    for start, group in chapters.items():
        filename = f"chapters/{start:05}.md"
        contents.append(f"- [{md(group[0]['chapter'])}]({filename}) · 第 {start}–{group[-1]['number']} 页")
        (stage / filename).write_text(chapter_md(group, pdf), encoding="utf8")
    (stage / "README.md").write_text("\n".join(contents) + "\n", encoding="utf8")
    with (stage / "pages.jsonl").open("w", encoding="utf8") as stream:
        for p in pages:
            stream.write(json.dumps(p, ensure_ascii=False, allow_nan=False) + "\n")
    write_reader(stage, pages, title, pdf)
    return len(chapters)


def write_reader(stage, pages, title, pdf):
    view = []
    for p in pages:
        item = {k: v for k, v in p.items() if k not in ("lines", "tables")}
        item["flagged"] = [i for i, line in enumerate(p["lines"]) if line["confidence"] < LOW_CONFIDENCE]
        item["tables"] = [dict(code=t["code"], title=t["title"], image=t["image"]) for t in p["tables"]]
        view.append(item)
    template = Path(__file__).with_name("ocr_view.html").read_text(encoding="utf8")
    payload = json.dumps(dict(title=title, pdf=pdf, pages=view,
                              review=(stage/"review/index.html").is_file()), ensure_ascii=False)
    with ocr.atomic(stage / "index.html") as tmp:
        tmp.write_text(template.replace("/*DATA*/", payload.replace("<", "\\u003c")), encoding="utf8")


def pdf_link(ref, pdf):
    return ("../../../../" + quote(ref["path"].replace("\\", "/"), safe="/")
            if ref["root"] == "personal" else pdf.as_uri())


def refresh_reader(root, pages, card, pdf):
    write_reader(root, pages, card["title"], pdf_link(card["source"], pdf))


def assemble(lib, card, pdf, native, kinds, model, stage):
    import pypdfium2 as pdfium

    digest = card["source"]["sha256"]
    texts = {r[1]: r[4] for r in native.blocks}
    outline = card.get("passages") or native.outline
    tables = material_tables(lib, digest)
    (stage / "images").mkdir()
    pages = []
    with pdfium.PdfDocument(pdf) as doc:
        for n, start, chapter, heading in headings(outline, len(doc)):
            text = texts.get(n, "")
            method = "native" if text else "none"
            lines, preview, size = [], "", None
            if kinds[n] == "image":
                path = scan.cache_folder(lib, digest, model) / f"{n:05}.json"
                record = scan.cached(path, digest, model, n)
                if record is None:
                    raise ValueError(f"第 {n} 页缓存无效，未发布")
                method, lines, size = "ocr", record["lines"], record["size"]
                text = "\n".join(line["text"] for line in lines)
            if kinds[n] in ("mixed", "image"):
                preview = f"images/{n:05}.jpg"
                page = doc[n-1]
                try:
                    bmp = page.render(scale=min(1200/page.get_width(), 1700/page.get_height()))
                    try:
                        bmp.to_pil().convert("RGB").save(stage / preview, quality=84)
                    finally:
                        bmp.close()
                finally:
                    page.close()
            low = sum(r["confidence"] < LOW_CONFIDENCE for r in lines)
            pages.append(dict(number=n, kind=kinds[n], method=method, text=text, heading=heading,
                              chapter=chapter, chapter_start=start, preview=preview, low=low,
                              review=bool(low or (not text and kinds[n] == "image")),
                              lines=lines, raster_size=size, tables=tables[n]))
    return pages


def export(lib, ident, model="v6-small", jobs=4):
    card, pdf = scan.source(lib, ident)
    ref = card["source"]
    digest = ref["sha256"]
    native = pdf_text(pdf)
    kinds = page_kinds(native.info)
    numbers = [n for n, kind in kinds.items() if kind == "image"]
    if not kinds:
        raise ValueError("PDF 为空")
    added = scan.scan_pages(lib, pdf, digest, model, numbers, jobs) if numbers else 0
    root = edition(lib, card)
    root.mkdir(exist_ok=True, parents=True)
    folder = "release-" + uuid.uuid4().hex
    href = pdf_link(ref, pdf)
    with tempfile.TemporaryDirectory(dir=root, prefix="stage-") as tmp:
        stage = Path(tmp) / "data"
        stage.mkdir()
        pages = assemble(lib, card, pdf, native, kinds, model, stage)
        chapters = write_book(stage, pages, card["title"], href)
        summary = dict(id=ident, revision=card["revision"], source=digest, folder=folder,
                       pages=len(pages), chapters=chapters, kinds=dict(Counter(kinds.values())),
                       model=model if numbers else None, ocr_pages=numbers,
                       review_pages=[p["number"] for p in pages if p["review"]],
                       no_text=[p["number"] for p in pages if not p["text"]],
                       data_sha256=fingerprint(stage / "pages.jsonl"))
        if len(pages) != len(kinds) or fingerprint(pdf) != digest:
            raise ValueError("原书或页数已变化，取消发布")
        ocr.save(stage / "manifest.json", summary)
        os.replace(stage, root / folder)
    ocr.save(root / "current.json", summary)
    return dict(id=ident, pages=len(pages), chapters=chapters, ocr=len(numbers), new=added,
                review=len(summary["review_pages"]), no_text=summary["no_text"],
                path=str(root / folder / "index.html"), markdown=str(root / folder / "README.md"))


def shelf(lib):
    """Make a stable, entirely offline entry point for current book releases."""
    root = lib.local("processed")
    links, books = [], []
    for name, label in (("materials/index.html", "按牌号查材料"),
                        ("reports/ocr-v06/逐项核对报告.html", "逐项核对报告"),
                        ("reports/ocr-v06/原图疑点.html", "原图疑点"),
                        ("reports/ocr-v05/对比报告.md", "OCR 对比报告")):
        if lib.local(name).is_file():
            links.append(f'<a href="../{quote(name)}">{label} ↗</a>')
    for _, card in lib.cards():
        ref = card.get("source", {})
        if not ref.get("sha256") or not ref["path"].lower().endswith(".pdf"):
            continue
        release = published(lib, card, ref["sha256"])
        if not release:
            continue
        meta, path = release
        base = quote(path.parent.relative_to(root).as_posix())
        first = next((n for n in range(1, meta["pages"] + 1)
                      if (path.parent / f"images/{n:05}.jpg").is_file()), None)
        cover = f'<img src="{base}/images/{first:05}.jpg" alt="">' if first else ""
        pages = meta["pages"]
        details = (f'<a class="detail" href="{base}/review/index.html">公式与表格复核</a>'
                   if (path.parent/"review/index.html").is_file() else "")
        tag = "扫描版" if len(meta["ocr_pages"]) == pages else "含文字层"
        books.append(
            f'<article><div class="cover">{cover}</div><div class="info"><small>{tag} · '
            f'{pages} 页 · {meta["chapters"]} 个章节</small><h2>{html.escape(card["title"])}</h2>'
            f'<p>可检索 {pages-len(meta["no_text"])} 页　OCR {len(meta["ocr_pages"])} 页　'
            f'优先复核 {len(meta["review_pages"])} 页</p>'
            f'<nav><a class="read" href="{base}/index.html">打开阅读页 →</a>'
            f'{details}<a href="{base}/README.md">分章 Markdown</a></nav></div></article>')
    if not books:
        return None
    template = Path(__file__).with_name("ocr_shelf.html").read_text(encoding="utf8")
    output = root / "index.html"
    with ocr.atomic(output) as tmp:
        tmp.write_text(template.replace("<!--links-->", "".join(links))
                       .replace("<!--books-->", "".join(books)), encoding="utf8")
    return str(output)


def run(lib, ident, model, jobs):
    if ident:
        targets = [ident]
    else:
        with closing(index.reader(lib)) as db:
            files = passages.reports(db)
        newest = {}
        for item in files:
            if item["kind"] == "reference":
                newest[item["id"]] = item
        targets = [k for k, v in newest.items() if v["state"] == "scan" and not v.get("ocr_model")]
    books = [export(lib, target, model, jobs) for target in targets]
    result = index.rebuild(lib, discover=False) if books else {}
    return dict(books=books, warnings=result.get("warnings", []), shelf=shelf(lib))
