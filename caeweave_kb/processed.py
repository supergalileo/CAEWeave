"""Import only complete, matching OCR editions. No model dependencies at query time."""
from __future__ import annotations

import json
import re

from .library import IDENTIFIER, fingerprint, read_json


def edition(lib, card):
    ident = card["id"]
    if not IDENTIFIER.fullmatch(ident) or type(card["revision"]) is not int:
        raise ValueError("无效的资料编号或版本")
    return lib.local(f"processed/{ident}/v{card['revision']}")


def published(lib, card, digest):
    root = edition(lib, card)
    current = root / "current.json"
    if not current.is_file():
        return
    ref = read_json(lib.local(str(current.relative_to(lib.root))))
    if ref.get("source") != digest:
        return
    folder = ref.get("folder", "")
    if not isinstance(folder, str) or not re.fullmatch(r"release-[a-f0-9]{32}", folder):
        raise ValueError("无法定位 OCR 导出版本")
    base = (root / folder).relative_to(lib.root)
    path = lib.local(str(base / "pages.jsonl"))
    if (ref.get("revision") != card["revision"]
            or ref.get("id") != card["id"] or ref.get("data_sha256") != fingerprint(path)):
        raise ValueError(f"{card['id']} 的导出结果不完整，请重新导出")
    return ref, path


def supplement(lib, card, digest, extraction):
    """Add text only for former image-only pages. Never ingest the exported Markdown."""
    record = published(lib, card, digest)
    if not record:
        return
    ref, path = record
    info = extraction.info
    if ref.get("pages") != info["pages"]:
        raise ValueError("导出结果与原件页数不一致")
    allowed = set(info["no_text_pages"]) & set(info["image_pages"])
    indexed, empty = [], []
    count = 0
    with path.open(encoding="utf8") as stream:
        for count, line in enumerate(stream, 1):
            page = json.loads(line)
            if not isinstance(page, dict) or page.get("number") != count:
                raise ValueError("导出结果页序不连续")
            if page.get("method") != "ocr":
                continue
            if count not in allowed or not isinstance(page.get("text"), str):
                raise ValueError("OCR 页与当前原件的图文分布不匹配")
            if page["text"].strip():
                extraction.add("pdf_ocr", count, count, page["heading"], page["text"])
                indexed.append(count)
            else:
                empty.append(count)
    if count != info["pages"] or set(indexed + empty) != allowed:
        raise ValueError("OCR 结果缺页，未替换索引")
    info.update(source_scan=info["state"] == "scan", native_text_pages=info["text_pages"],
                ocr_pages=indexed, ocr_empty_pages=empty, ocr_model=ref.get("model"),
                text_pages=info["text_pages"] + len(indexed))
    if indexed:
        info["state"] = "indexed"
        extraction.blocks.sort(key=lambda b: b[1])
