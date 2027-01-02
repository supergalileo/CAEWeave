"""Re-read the same low-score crops with two independent recognizers."""
from __future__ import annotations

import json
import math
from collections import Counter

from . import ocr
from .ocr_bench import comparable
from .ocr_export import LOW_CONFIDENCE

REVIEWERS = ("v4", "v5-mobile")


def vote(readings):
    """Display agreement, never promote a reading to a verified correction."""
    values = [comparable(r["text"]) for r in readings]
    counts = Counter(s for s in values if s)
    if not counts:
        return "unread", ""
    winner, count = counts.most_common(1)[0]
    if count < 2:
        return "split", ""
    if count == 3:
        return "same", readings[0]["text"]
    return ("support" if winner == values[0] else "different",
            next(r["text"] for r in readings if comparable(r["text"]) == winner))


def crop_line(pixels, box):
    import cv2
    import numpy as np

    pts = np.array(box, dtype=np.float32)
    w = max(2, round(max(np.linalg.norm(pts[a]-pts[b]) for a, b in ((0, 1), (2, 3)))))
    h = max(2, round(max(np.linalg.norm(pts[a]-pts[b]) for a, b in ((1, 2), (0, 3)))))
    dst = np.float32([[0, 0], [w-1, 0], [w-1, h-1], [0, h-1]])
    matrix = cv2.getPerspectiveTransform(pts, dst)
    result = cv2.warpPerspective(pixels, matrix, (w, h), flags=cv2.INTER_CUBIC,
                                 borderMode=cv2.BORDER_REPLICATE)
    if h > w * 1.5:
        result = np.rot90(result)
    return np.ascontiguousarray(result)


def cached(path, targets, weights):
    if not path.is_file() or path.is_symlink():
        return None
    try:
        saved = json.loads(path.read_text(encoding="utf8"))
        items = saved["items"]
        if saved["weights"] != weights or not isinstance(items, list) or len(items) != len(targets):
            return None
        for (p, i, line), item in zip(targets, items):
            reads = item["reads"]
            if ((item["page"], item["line"], item["box"]) != (p["number"], i, line["box"])
                    or [r["model"] for r in reads] != list(weights)
                    or not all(isinstance(r["text"], str) and 0 <= r["confidence"] <= 1 for r in reads)
                    or reads[0]["text"] != line["text"] or reads[0]["confidence"] != line["confidence"]
                    or (item["status"], item["majority"]) != vote(reads)):
                return None
        return items
    except (ValueError, TypeError, KeyError, IndexError):
        return None


def compare(lib, pdf, pages, folder, primary):
    """Use V0.5's fixed page raster, without changing its OCR or confidence."""
    import pypdfium2 as pdfium

    targets = [(p, i, r) for p in pages for i, r in enumerate(p["lines"], 1)
               if r["confidence"] < LOW_CONFIDENCE]
    if not targets:
        return []
    if primary != "v6-small":
        raise ValueError("交叉复核需要 V0.5 的 v6-small 识别版本")
    weights = {m: ocr.MODELS[m] for m in (primary, *REVIEWERS)}
    if not all(ocr.ready(lib, m) for m in weights):
        raise ValueError("请先检查 v4、v5-mobile、v6-small 模型指纹")
    cache = folder / "votes.json"
    prior = cached(cache, targets, weights)
    if prior is not None:
        return prior
    engines = [ocr.engine(lib, m).text_rec for m in REVIEWERS]
    items = []
    inputs = []
    with pdfium.PdfDocument(pdf) as doc:
        previous = None
        for p, i, r in targets:
            number = p["number"]
            if previous != number:
                page = doc[number-1]
                try:
                    pixels = ocr.raster(page)
                finally:
                    page.close()
                previous = number
                if list(pixels.shape[:2][::-1]) != p["raster_size"]:
                    raise ValueError(f"第 {number} 页尺寸变化，无法定位原行")
            inputs.append(crop_line(pixels, r["box"]))
            first = dict(model=primary, text=r["text"], confidence=r["confidence"])
            items.append(dict(page=number, line=i, box=r["box"], reads=[first]))
            if len(inputs) >= 64 or len(items) == len(targets):
                for name, rec in zip(REVIEWERS, engines):
                    results, _ = rec(inputs)
                    for item, (text, score) in zip(items[-len(inputs):], results, strict=True):
                        value = round(float(score), 5) if math.isfinite(score) else 0
                        item["reads"].append(dict(model=name, text=text, confidence=value))
                inputs.clear()
    for item in items:
        item["status"], item["majority"] = vote(item["reads"])
    ocr.save(cache, dict(weights=weights, items=items))
    return items
