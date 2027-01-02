"""Local extraction of numbered equations, standalone formulae and ruled grids."""
from __future__ import annotations

import hashlib
import json
from collections import Counter

from . import formula, layout, ocr
from .handbook import SOURCE_SHA256

# Charts identified visually in this exact edition, including the axis plot on p.31.
ILLUSTRATIONS = {(31, 4), (53, 0), (55, 0)}


def checksum(gray):
    return hashlib.sha256(str(gray.shape).encode()+gray.tobytes()).hexdigest()


def save_image(folder, name, gray):
    from PIL import Image

    path = folder / name
    with ocr.atomic(path) as tmp:
        Image.fromarray(gray).save(tmp, format="PNG")


def candidates(pdf, pages, digest):
    import cv2
    import pypdfium2 as pdfium

    with pdfium.PdfDocument(pdf) as doc:
        for p in pages:
            n = p["number"]
            if p["method"] == "ocr":
                labels = list(layout.numbered(p["lines"], p["raster_size"]))
                if not labels:
                    labels = list(layout.standalone(p["lines"], p["raster_size"]))
                if not labels:
                    continue
                page = doc[n-1]
                try:
                    gray = cv2.cvtColor(ocr.raster(page), cv2.COLOR_RGB2GRAY)
                finally:
                    page.close()
                seen = set()
                for i, (label, raw) in enumerate(labels):
                    box = layout.refine(gray, raw)
                    if tuple(box) in seen:
                        continue
                    seen.add(tuple(box))
                    x, y, u, v = box
                    if not label and (abs(x+u-gray.shape[1]) > .13*gray.shape[1]
                                      or u-x > .5*gray.shape[1] or v-y > 155):
                        continue
                    yield n, i, label, box, "raster_px", gray[y:v, x:u]
            elif p["kind"] == "mixed":
                page = doc[n-1]
                try:
                    for i, box, image in layout.embedded(page):
                        if digest == SOURCE_SHA256 and (n, i) in ILLUSTRATIONS:
                            continue
                        yield n, i, "", box, "page_pt", image
                finally:
                    page.close()


def equations(lib, pdf, pages, digest, folder):
    if not formula.installed(lib):
        raise ValueError("请先运行 ocr-models --install latex")
    decoder = None
    items = []
    for n, ordinal, label, box, units, image in candidates(pdf, pages, digest):
        key = f"math-{n:05}-{ordinal:03}"
        proof = checksum(image)
        cache = folder / (key+".json")
        try:
            saved = json.loads(cache.read_text(encoding="utf8")) if cache.is_file() and not cache.is_symlink() else {}
        except ValueError:
            saved = {}
        if (not isinstance(saved, dict) or saved.get("proof") != proof or saved.get("model") != formula.FILES
                or not isinstance(saved.get("latex"), str) or not isinstance(saved.get("issues"), list)
                or not all(isinstance(issue, str) for issue in saved["issues"])):
            if decoder is None:
                decoder = formula.Decoder(lib)
            output = decoder(image)
            saved = dict(proof=proof, model=formula.FILES, **output)
            ocr.save(cache, saved)
        save_image(folder, key+".png", image)
        items.append(dict(key=key, page=n, label=label, box=box, units=units, proof=proof,
                          latex=saved["latex"], issues=saved["issues"]))
    return items


def grids(pdf, pages, folder):
    import cv2
    import pypdfium2 as pdfium

    cv2.setNumThreads(1)
    found, unmatched = [], []
    with pdfium.PdfDocument(pdf) as doc:
        for p in pages:
            n = p["number"]
            captions = [r["text"] for r in p["lines"] if layout.CAPTION.match(r["text"])]
            previous = found[-1] if found and found[-1]["page"] == n-1 else None
            if not captions and not (previous and any(layout.CONTINUED.fullmatch(r["text"])
                                                       for r in p["lines"])):
                continue
            page = doc[n-1]
            try:
                gray = cv2.cvtColor(ocr.raster(page), cv2.COLOR_RGB2GRAY)
            finally:
                page.close()
            image, tables = layout.tables(gray, p["lines"], previous)
            for i, t in enumerate(tables):
                key = f"grid-{n:05}-{i:03}"
                x, y, u, v = t["box"]
                crop = image[y:v+1, x:u+1]
                save_image(folder, key+".png", crop)
                found.append(dict(key=key, page=n, proof=checksum(crop), units="deskewed_px", **t))
            for caption in (Counter(captions)-Counter(t["title"] for t in tables)).elements():
                unmatched.append(dict(page=n, text=caption))
    return found, unmatched
