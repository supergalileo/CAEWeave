"""Read the grid artwork and bookmarks of the 2020 handbook, without OCRing pages."""
from __future__ import annotations

import json
import re
from pathlib import Path

# The caption layout and level-2 material bookmarks are edition specific.
SOURCE_SHA256 = "63aafce095e210cccda9d50219a4f9d3deb3839545362d7222b75cfaf9853547"
CAPTION = re.compile(r"(?m)^[ \t]*表[ \t]*(\d+)[ \t]*[-—－][ \t]*(\d+)[ \t]*([^\r\n]*)")


def guides(values, gap):
    """Group adjacent dark pixels, including the double rules between pairs."""
    import numpy as np

    pos = np.flatnonzero(values)
    return [int(round(span.mean())) for span in np.split(pos, np.where(np.diff(pos) > gap)[0]+1)
            if span.size]


def grid(gray):
    """Find horizontal bands, then vertical rules independently in each band."""
    import cv2
    import numpy as np

    ink = gray < 160
    height, width = ink.shape
    lines = guides(ink.mean(axis=1) > 0.62, max(7, width / 180))
    if len(lines) < 2 or lines[0] > 22 or height-lines[-1] > 22:
        return []
    # A partial rule indicates a split next to a vertically merged cell.
    narrow = cv2.morphologyEx(ink.astype("uint8"), cv2.MORPH_OPEN,
                              np.ones((1, int(width*.22)), dtype="uint8"))
    extra = guides(narrow.mean(axis=1) > .22, max(7, width/180))
    lines = sorted(lines + [y for y in extra if min(abs(y-v) for v in lines) > 12])
    rows = []
    active = {}
    for top, bottom in zip(lines, lines[1:]):
        if bottom - top < 13:
            continue
        margin = max(3, round((bottom-top) * .12))
        cuts = guides(ink[top+margin:bottom-margin].mean(axis=0) > .78, 4)
        columns = [0, *(x for x in cuts if 18 < x < width-18), width]
        row = []
        next_active = {}
        for left, right in zip(columns, columns[1:]):
            box = [left, top, right, bottom]
            before = active.get((left, right))
            if before and ink[top-3:top+4, left+3:right-3].any(axis=0).mean() <= .5:
                before[3] = bottom
                next_active[left, right] = before
                box = [left, top, right, top]
            else:
                next_active[left, right] = box
            row.append(box)
        active = next_active
        rows.append(row)
    return rows


def sections(doc):
    names = []
    chapter = None
    for mark in doc.get_toc():
        dest = mark.get_dest()
        if dest is None:
            continue
        page = dest.get_index() + 1
        if not 62 <= page < len(doc):
            continue
        if names:
            names[-1]["end"] = max(names[-1]["page"], page - 1)
        if mark.level == 0:
            chapter = mark.get_title().strip()
        elif mark.level == 1:
            names.append(dict(name=mark.get_title().strip(), chapter=chapter, page=page, end=len(doc)-1))
    return names


def captions(layer, number):
    text = layer.get_text_range()
    for match in CAPTION.finditer(text):
        pos = match.start(1)
        # PDFium can insert generated layout characters. Use a search fallback
        # when the text array and the internal glyph array differ.
        if layer.get_text_range(pos, 1) != text[pos]:
            search = layer.search(match.group().strip().split()[0])
            try:
                hit = search.get_next()
                if not hit:
                    raise ValueError(f"无法核对第 {number} 页表题")
                pos = hit[0]
            finally:
                search.close()
        y = layer.get_charbox(pos)[1]
        title = match.group(3).strip()
        for line in text[match.end():].lstrip("\r\n").splitlines()[:2]:
            # Long captions wrap onto a second centered line before the image.
            if line and (title.count("（") + title.count("(") > title.count("）") + title.count(")")):
                if re.match(r"表\d+[-－]", line) or len(line) > 48:
                    break
                title += line.strip()
        yield y, dict(code=f"{match[1]}-{match[2]}", title=title, caption_page=number)


def prepare(source: Path, cache: Path):
    """Keep the source pixels for side-by-side review. Never re-render at lower DPI."""
    import numpy as np
    import pypdfium2 as pdfium
    from PIL import Image

    from .library import fingerprint

    if fingerprint(source) != SOURCE_SHA256:
        raise ValueError("仅支持已核对的 2020 年版材料手册，文件指纹不符")
    cache.mkdir(exist_ok=True, parents=True)
    manifest = cache / "tables.json"
    if manifest.is_file():
        old = json.loads(manifest.read_text(encoding="utf8"))
        if old.get("source") == SOURCE_SHA256 and old.get("format") == 3:
            return old
    tables = []
    current = None
    with pdfium.PdfDocument(source) as doc:
        grades = sections(doc)
        by_page = {n: g["page"] for g in grades for n in range(g["page"], g["end"]+1)}
        for number in range(29, len(doc)):
            page = doc[number-1]
            layer = page.get_textpage()
            try:
                events = [(y, "caption", cap) for y, cap in captions(layer, number)]
                for im in page.get_objects(filter=[3]):
                    x0, _, x1, y1 = im.get_bounds()
                    # All table fragments in this edition occupy the text width.
                    # Narrower illustrations include gridded plots and equations.
                    if x1 - x0 < 421:
                        continue
                    gray = np.asarray(im.get_bitmap().to_pil().convert("L"))
                    rows = grid(gray)
                    if rows:
                        events.append((y1, "table", (rows, gray)))
                for _, kind, item in sorted(events, key=lambda e: -e[0]):
                    if kind == "caption":
                        current = dict(**item, grade_page=by_page.get(number, 0), parts=[])
                        tables.append(current)
                        continue
                    if current is None:
                        raise ValueError(f"第 {number} 页出现未配对图片")
                    rows, gray = item
                    key = current["code"] + "_" + str(len(current["parts"]) + 1)
                    Image.fromarray(gray).save(cache / (key + ".png"), compress_level=2)
                    current["parts"].append(dict(key=key, page=number, boxes=rows))
            finally:
                layer.close()
                page.close()
    incomplete = [t["code"] for t in tables if not t["parts"]]
    if incomplete or len({t["code"] for t in tables}) != 1147 or len(tables) != 1147:
        raise ValueError(f"提取到 {len(tables)} 个表号，请检查表题与图片配对 {incomplete}")
    result = dict(format=3, source=SOURCE_SHA256, grades=grades, tables=tables)
    manifest.write_text(json.dumps(result, ensure_ascii=False), encoding="utf8")
    return result
