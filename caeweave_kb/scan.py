"""Page-local, resumable OCR. PDFium runs only on the producer thread."""
from __future__ import annotations

import json
import sys
import threading
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait

from . import index, ocr, ocr_bench
from .library import fingerprint


def source(lib, ident):
    result = index.get(lib, ident)
    card = result["card"]
    ref = card.get("source", {})
    if result["status"] != "ok" or not ref.get("sha256"):
        raise ValueError("原件状态异常或没有登记指纹")
    path = lib.resolve(ref)
    if path.suffix.lower() != ".pdf" or fingerprint(path) != ref["sha256"]:
        raise ValueError("仅支持已登记且指纹一致的 PDF")
    return card, path


def cache_folder(lib, digest, model):
    if model not in ocr.CANDIDATES:
        raise ValueError("请选择候选模型")
    return lib.local(f"indexes/ocr-v05/{digest}/{model}/{ocr_bench.PROTOCOL}")


def cached(path, digest, model, number):
    if not path.is_file() or path.is_symlink():
        return None
    try:
        data = json.loads(path.read_text(encoding="utf8"))
        size = data["size"]
        if (not isinstance(size, list) or len(size) != 2
                or not all(type(n) is int and 0 < n <= 2100 for n in size)):
            return None

        def valid(line):
            points = line["box"]
            return (isinstance(line["text"], str) and type(line["confidence"]) in (float, int)
                    and 0 <= line["confidence"] <= 1 and isinstance(points, list) and len(points) == 4
                    and all(isinstance(p, list) and len(p) == 2 and all(
                        type(v) is int and 0 <= v <= limit for v, limit in zip(p, size)) for p in points))

        if (data["digest"] == digest and data["page"] == number and data["model"] == model
                and data["weights"] == ocr.MODELS[model] and data["width"] == ocr.WIDTH
                and data["protocol"] == ocr_bench.PROTOCOL and isinstance(data["lines"], list)
                and all(valid(line) for line in data["lines"])):
            return data
    except (KeyError, ValueError, TypeError):
        pass
    return None


def scan_pages(lib, pdf, digest, model, numbers, jobs):
    if not 1 <= jobs <= 8:
        raise ValueError("jobs 应在 1 到 8 之间")
    ocr_bench.require_pass(lib, model)
    import pypdfium2 as pdfium

    if fingerprint(pdf) != digest:
        raise ValueError("原文件与登记指纹不符")
    folder = cache_folder(lib, digest, model)
    local = threading.local()

    def worker(number, pixels, dest):
        if not hasattr(local, "engine"):
            local.engine = ocr.engine(lib, model)
        lines = ocr.read_page(local.engine, pixels)
        ocr.save(dest, dict(page=number, model=model, weights=ocr.MODELS[model], width=ocr.WIDTH,
                            digest=digest, protocol=ocr_bench.PROTOCOL,
                            size=list(pixels.shape[:2][::-1]), lines=lines))

    todo = set()
    done = 0
    with pdfium.PdfDocument(pdf) as doc, ThreadPoolExecutor(max_workers=jobs) as pool:
        for n in numbers:
            if not 1 <= n <= len(doc):
                raise ValueError("超出 PDF 页数")
            dest = folder / f"{n:05}.json"
            if cached(dest, digest, model, n) is not None:
                continue
            if len(todo) >= jobs * 2:
                finished, todo = wait(todo, return_when=FIRST_COMPLETED)
                for future in finished:
                    future.result()
                    done += 1
                    if done % 25 == 0:
                        print(f"本次新增 OCR 缓存 {done} 页", file=sys.stderr, flush=True)
            page = doc[n-1]
            try:
                pixels = ocr.raster(page)
            finally:
                page.close()
            todo.add(pool.submit(worker, n, pixels, dest))
        for future in todo:
            future.result()
            done += 1
    if fingerprint(pdf) != digest:
        raise ValueError("识别过程中原件发生变化，不发布")
    return done
