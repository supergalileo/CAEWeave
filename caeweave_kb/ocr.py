"""CPU-only OCR. Only an explicit model installation may access the network."""
from __future__ import annotations

import json
import os
import shutil
import tempfile
from contextlib import contextmanager
from pathlib import Path

from .library import fingerprint

# RapidAI/RapidOCR default_models.yaml, ONNX weights, release v3.10.0.
BASE = "https://www.modelscope.cn/models/RapidAI/RapidOCR/resolve/v3.10.0/onnx/"
MODELS = {
    "v4": {
        "ch_PP-OCRv4_det_infer.onnx": "d2a7720d45a54257208b1e13e36a8479894cb74155a5efe29462512d42f49da9",
        "ch_PP-OCRv4_rec_infer.onnx": "48fc40f24f6d2a207a2b1091d3437eb3cc3eb6b676dc3ef9c37384005483683b",
    },
    "v5-mobile": {
        "ch_PP-OCRv5_det_mobile.onnx": "4d97c44a20d30a81aad087d6a396b08f786c4635742afc391f6621f5c6ae78ae",
        "ch_PP-OCRv5_rec_mobile.onnx": "5825fc7ebf84ae7a412be049820b4d86d77620f204a041697b0494669b1742c5",
    },
    "v6-small": {
        "PP-OCRv6_det_small.onnx": "090f04abcd9d9a7498bc4ebf677e4cb9bdce1fe4197ddb7e529f1ef44e1ff94f",
        "PP-OCRv6_rec_small.onnx": "6f327246b50388f3c176ae304bd95767ea6dc0c9ae92153ef8cbe210b3c14884",
    },
}
CANDIDATES = ("v5-mobile", "v6-small")
WIDTH = 1400


@contextmanager
def atomic(path):
    path.parent.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
    try:
        yield tmp
        os.replace(tmp, path)
    finally:
        tmp.unlink(missing_ok=True)


def save(path, data):
    with atomic(path) as tmp:
        tmp.write_text(json.dumps(data, ensure_ascii=False, allow_nan=False, indent=1), encoding="utf8")


def paths(lib, name):
    if name not in MODELS:
        raise ValueError("未知的 OCR 模型")
    if name == "v4":
        import rapidocr_onnxruntime

        root = Path(rapidocr_onnxruntime.__file__).parent / "models"
        return [root / n for n in MODELS[name]]
    return [lib.local("ocr-models/" + n) for n in MODELS[name]]


def ready(lib, name):
    return all(p.is_file() and fingerprint(p) == MODELS[name][p.name] for p in paths(lib, name))


def models(lib, install=(), folder=None):
    from . import formula

    for name in install:
        if name == "latex":
            formula.install(lib, folder)
            continue
        if name not in CANDIDATES:
            raise ValueError("仅支持安装 v5-mobile、v6-small")
        for path in paths(lib, name):
            expected = MODELS[name][path.name]
            if path.is_file() and fingerprint(path) == expected:
                continue
            with atomic(path) as tmp:
                if folder is not None:
                    shutil.copyfile(folder / path.name, tmp)
                else:
                    from urllib.request import urlopen
                    kind = "det" if "_det_" in path.name else "rec"
                    url = BASE + f"PP-OCR{name[:2]}/{kind}/{path.name}"
                    with urlopen(url, timeout=120) as response, tmp.open("wb") as out:
                        shutil.copyfileobj(response, out)
                if fingerprint(tmp) != expected:
                    raise ValueError(f"{path.name} 指纹不符，未安装")
    state = {name: ready(lib, name) for name in MODELS}
    state["latex"] = formula.installed(lib)
    return {"models": state, "device": "CPU"}


def engine(lib, name):
    import cv2
    from rapidocr_onnxruntime import RapidOCR

    if not ready(lib, name):
        raise ValueError(f"{name} 文件缺失或指纹不符，请检查 ocr-models")
    cv2.setNumThreads(1)
    det, rec = paths(lib, name)
    obj = RapidOCR(det_model_path=str(det), rec_model_path=str(rec), use_cls=False,
                   intra_op_num_threads=2, inter_op_num_threads=1)
    obj.text_rec.rec_image_shape = [3, 48, 96]
    obj.text_rec.rec_batch_num = 12
    return obj


def raster(page):
    import numpy as np

    w, h = page.get_size()
    bmp = page.render(scale=min(WIDTH / w, 2000 / h))
    try:
        return np.array(bmp.to_pil().convert("RGB"))
    finally:
        bmp.close()


def read_page(model, pixels):
    result, _ = model(pixels, use_cls=False)
    return [{"box": [[int(x), int(y)] for x, y in points], "text": text,
             "confidence": round(float(score), 5)} for points, text, score in (result or [])]
