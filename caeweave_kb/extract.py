"""Local text layers only. Never run Office, follow external links or OCR images."""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from xml.etree import ElementTree as ET
from zipfile import BadZipFile, ZipFile


@dataclass
class Extraction:
    info: dict
    # (unit, one-based start, end, heading, visible text)
    blocks: list[tuple[str, int, int, str, str]] = field(default_factory=list)
    outline: list[dict] = field(default_factory=list)

    def add(self, unit, start, end, heading, text):
        text = text.replace("\x00", "").replace("\r\n", "\n").replace("\r", "\n").strip()
        if text:
            self.blocks.append((unit, start, end, heading, text))
            self.info["characters"] += len(re.sub(r"\s", "", text))


def pdf_text(path: Path) -> Extraction:
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(path) as pdf:
        info = dict(format="pdf", pages=len(pdf), characters=0, no_text_pages=[],
                    image_pages=[], table_image_candidates=[])
        result = Extraction(info)
        headings = {}
        for mark in pdf.get_toc():
            dest = mark.get_dest()
            page = dest.get_index() if dest else None
            title = mark.get_title().strip()
            if title and page is not None and 0 <= page < len(pdf):
                result.outline.append({"level": mark.level + 1, "chapter": title,
                                       "pdf_pages_1_based": [page + 1]})
                headings.setdefault(page + 1, []).append(title)
        current = ""
        for number in range(1, len(pdf) + 1):
            page = pdf[number - 1]
            try:
                layer = page.get_textpage()
                try:
                    text = layer.get_text_bounded().replace("\x00", "").strip()
                finally:
                    layer.close()
                if any(page.get_objects(filter=[3])):
                    info["image_pages"].append(number)
                    if re.search(r"表\s*\d+\s*[-—－]", text):
                        info["table_image_candidates"].append(number)
            finally:
                page.close()
            if number in headings:
                current = headings[number][-1]
            if not text:
                info["no_text_pages"].append(number)
                continue
            result.add("pdf", number, number, " / ".join(headings.get(number, [current])), text)
        info["text_pages"] = len(result.blocks)
        info["bookmarks"] = len(result.outline)
        if not result.blocks:
            info["state"] = "scan" if info["image_pages"] else "no_text"
        else:
            info["state"] = "indexed"
        return result


W = "{http://schemas.openxmlformats.org/wordprocessingml/2006/main}"
M = "{http://schemas.openxmlformats.org/officeDocument/2006/math}"
MC = "{http://schemas.openxmlformats.org/markup-compatibility/2006}"


def visible(node):
    """Extract displayed runs and math in reading order, ignoring deleted text."""
    if node.tag in (W + "del", W + "moveFrom", W + "instrText", W + "delText"):
        return
    if node.tag == MC + "AlternateContent":
        if len(node):
            yield from visible(node[0])
        return
    if node.tag in (W + "t", M + "t"):
        yield node.text or ""
    elif node.tag in (W + "br", W + "cr", W + "tab"):
        yield " "
    else:
        for child in node:
            yield from visible(child)
        if node.tag == W + "p":
            yield " "


def blocks(node):
    for child in node:
        if child.tag in (W + "p", W + "tbl"):
            yield child
        elif child.tag in (W + "sdt", W + "sdtContent", W + "ins", W + "customXml", W + "moveTo"):
            yield from blocks(child)


def docx_text(path: Path) -> Extraction:
    with ZipFile(path) as doc:
        part = doc.getinfo("word/document.xml")
        if part.file_size > 64 * 1024 * 1024:
            raise ValueError("DOCX 正文 XML 超过 64 MiB")
        raw = doc.read(part)
        if b"<!DOCTYPE" in raw or b"<!ENTITY" in raw:
            raise ValueError("不支持带 DTD 或外部实体的 DOCX")
        body = ET.fromstring(raw).find(W + "body")
    if body is None:
        raise ValueError("找不到 DOCX 正文")
    info = dict(format="docx", characters=0, paragraphs=0, tables=0, rows=0)
    result = Extraction(info)
    heading = ""
    for item in blocks(body):
        if item.tag == W + "tbl":
            info["tables"] += 1
            for number, row in enumerate(item.findall(W + "tr"), 1):
                fields = ["".join(visible(cell)).strip() for cell in row.findall(W + "tc")]
                if any(fields):
                    result.add("table", info["tables"], number, heading, " | ".join(fields))
                    info["rows"] += 1
            continue
        info["paragraphs"] += 1
        text = "".join(visible(item)).strip()
        style = item.find(W + "pPr/" + W + "pStyle")
        style_id = style.get(W + "val", "") if style is not None else ""
        if text and len(text) <= 90 and (
                re.fullmatch(r"(?:heading|标题)[1-9]", style_id, re.I)
                or re.match(r"^(?:第.{1,8}[章节]|\d+(?:\.\d+){0,5}\s*[\u4e00-\u9fff])", text)):
            heading = text
        result.add("paragraph", info["paragraphs"], info["paragraphs"], heading, text)
    info["state"] = "indexed" if result.blocks else "no_text"
    return result


def extract(path: Path) -> Extraction:
    if path.suffix.lower() == ".docx":
        try:
            return docx_text(path)
        except (BadZipFile, KeyError, ET.ParseError, ValueError, RuntimeError) as exc:
            return Extraction({"format": "docx", "state": "error", "reason": str(exc)})
    try:
        import pypdfium2 as pdfium
    except ImportError:
        return Extraction({"format": "pdf", "state": "unavailable", "reason": "缺少 pypdfium2"})
    try:
        return pdf_text(path)
    except (pdfium.PdfiumError, ValueError, RuntimeError) as exc:
        return Extraction({"format": "pdf", "state": "error", "reason": str(exc)})
