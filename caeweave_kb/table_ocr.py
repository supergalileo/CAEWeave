"""Cell-level offline OCR. Keep the model observations independent of corrections."""
from __future__ import annotations

import json
import math
import os
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path


def crop(gray, box):
    import numpy as np

    x0, y0, x1, y1 = box
    if y1 <= y0:
        return None
    dy = min(7, max(3, (y1-y0)//10))
    dx = min(5, max(2, (x1-x0)//12))
    a = gray[y0+dy:y1-dy, x0+dx:x1-dx]
    y, x = np.where(a < 150)
    if len(x) < 10:
        return None
    return a[y.min():y.max()+1, x.min():x.max()+1]


def lines(a):
    """Separate multi-line labels without cutting off sub/superscripts."""
    import numpy as np

    occupied = np.flatnonzero((a < 150).any(axis=1))
    cuts = np.where(np.diff(occupied) >= 8)[0] + 1
    groups = np.split(occupied, cuts)
    if all(len(g) >= 13 for g in groups):
        return [a[g[0]:g[-1]+1] for g in groups]
    return [a]


def recognizer():
    from rapidocr_onnxruntime import RapidOCR

    engine = RapidOCR(intra_op_num_threads=1, inter_op_num_threads=1)
    rec = engine.text_rec
    # Compute the batch width from each set of small cells.
    rec.rec_image_shape = [3, 48, 96]
    rec.rec_batch_num = 12
    return rec


def recognize(parts, folder: Path, rec):
    import numpy as np
    from PIL import Image

    inputs, targets, results = [], [], []
    for part in parts:
        with Image.open(folder / (part["key"] + ".png")) as image:
            pixels = np.asarray(image.convert("L"))
        rows = []
        for boxes in part["boxes"]:
            row = []
            for box in boxes:
                cell = []
                row.append(cell)
                a = crop(pixels, box)
                if a is None:
                    continue
                for line in lines(a):
                    y = max(5, round(line.shape[0] * .22))
                    x = max(9, round(line.shape[0] * .30))
                    pad = np.pad(line, ((y, y), (x, x)), constant_values=255)
                    inputs.append(np.repeat(pad[:, :, None], 3, axis=2))
                    targets.append(cell)
            rows.append(row)
        results.append(rows)
    if inputs:
        predictions, _ = rec(inputs)
        if len(predictions) != len(inputs):
            raise ValueError("OCR 数量与输入不一致")
        for cell, prediction in zip(targets, predictions):
            value, score = prediction[:2]
            cell.append([value.strip(), round(float(score), 4) if math.isfinite(score) else 0])
    return results


def run_ocr(manifest, folder, jobs=4):
    """Resume interrupted builds at a table fragment boundary."""
    if not 1 <= jobs <= 8:
        raise ValueError("jobs 取值范围为 1 至 8")
    parts = [p for t in manifest["tables"] for p in t["parts"]]
    dest = folder / "ocr-v2"
    dest.mkdir(exist_ok=True)
    def target(part):
        refined = any(box[1] == box[3] for row in part["boxes"] for box in row)
        return dest / (part["key"] + ("-merged" if refined else "") + ".json")

    todo = [p for p in parts if not target(p).is_file() or
            list(map(len, json.loads(target(p).read_text(encoding="utf8")))) != list(map(len, p["boxes"]))]
    if todo:
        rec = recognizer()

        def worker(batch):
            observations = recognize(batch, folder, rec)
            for part, grid in zip(batch, observations):
                path = target(part)
                tmp = path.with_suffix(".tmp")
                tmp.write_text(json.dumps(grid, ensure_ascii=False), encoding="utf8")
                os.replace(tmp, path)

        with ThreadPoolExecutor(max_workers=jobs) as pool:
            batches = [todo[i:i+6] for i in range(0, len(todo), 6)]
            for i, _ in enumerate(pool.map(worker, batches), 1):
                if i % 10 == 0:
                    print(f"已识别 {min(len(todo),i*6)}/{len(todo)} 幅表格", file=sys.stderr, flush=True)
    for p in parts:
        raw = json.loads(target(p).read_text(encoding="utf8"))
        if list(map(len, raw)) != list(map(len, p["boxes"])):
            raise ValueError(f"单元格数量不一致 {p['key']}")
        p["raw"] = raw
