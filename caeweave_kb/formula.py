"""Small CPU image-to-LaTeX decoder for RapidAI/RapidLaTeXOCR ONNX weights."""
from __future__ import annotations

import json
import re
import shutil

from . import ocr
from .library import fingerprint

BASE = "https://github.com/RapidAI/RapidLaTeXOCR/releases/download/v0.0.0/"
FILES = {
    "encoder.onnx": "01bf5dc25539ca0cd5b1bd29296ea495977a6ba5f629dc4178277809d26e5e7d",
    "decoder.onnx": "bd695497bf1b22279b7626f5916c79226e1e244c84355f8da7edfd2d921d0072",
    "image_resizer.onnx": "e0b075c39700f64d50400f39c8fc186bbb3b5d84d31864008313f376603aca9d",
    "tokenizer.json": "1dc27b18d6a518d0d5ff3f4bb7bd98521fe80ad39e5b2a246d4109f1bb9d5019",
}


def weights(lib):
    return {name: lib.local(f"ocr-models/latex/{name}") for name in FILES}


def installed(lib):
    return all(path.is_file() and fingerprint(path) == FILES[name] for name, path in weights(lib).items())


def install(lib, folder=None):
    for name, dest in weights(lib).items():
        if dest.is_file() and fingerprint(dest) == FILES[name]:
            continue
        with ocr.atomic(dest) as tmp:
            if folder is not None:
                shutil.copyfile(folder / name, tmp)
            else:
                from urllib.request import urlopen

                with urlopen(BASE+name, timeout=120) as response, tmp.open("wb") as output:
                    shutil.copyfileobj(response, output)
            if fingerprint(tmp) != FILES[name]:
                raise ValueError(f"公式模型文件 {name} 校验失败")


def trim(gray):
    import numpy as np

    y, x = np.where(gray < 155)
    if len(x) < 8:
        return None
    return gray[y.min():y.max()+1, x.min():x.max()+1]


def tensor(gray, ratio):
    import cv2
    import numpy as np

    h, w = gray.shape
    ratio = min(672 / w, 192 / h, ratio)
    w, h = max(1, round(w*ratio)), max(1, round(h*ratio))
    frame = np.full(((h+31)//32*32, (w+31)//32*32), 255, dtype=np.float32)
    frame[:h, :w] = cv2.resize(gray, (w, h), interpolation=cv2.INTER_AREA if ratio < 1 else cv2.INTER_CUBIC)
    return ((frame/255 - .7931) / .1738)[None, None]


def warnings(latex, stopped):
    issues = []
    if not latex:
        issues.append("未读出公式")
    if not stopped:
        issues.append("解码提前结束")
    level = 0
    # A TeX row break (\\) before a group does not escape its opening brace.
    for token in re.findall(r"\\.|[{}]", latex):
        if token.startswith("\\"):
            continue
        level += 1 if token == "{" else -1
        if level < 0:
            break
    if level:
        issues.append("括号未配对")
    if re.search(r"(.{3,25})\1{3,}", latex):
        issues.append("可能重复")
    return issues


class Decoder:
    """Fixed input normalization and greedy token search. Never execute generated TeX."""

    def __init__(self, lib):
        import onnxruntime as ort

        if not installed(lib):
            raise ValueError("请先执行 ocr-models --install latex 并核对模型指纹")
        paths = weights(lib)
        opts = ort.SessionOptions()
        opts.intra_op_num_threads = 2
        opts.inter_op_num_threads = 1

        def session(name):
            return ort.InferenceSession(str(paths[name + ".onnx"]), opts, providers=["CPUExecutionProvider"])

        self.encoder, self.decoder, self.resizer = map(session, ("encoder", "decoder", "image_resizer"))
        vocab = json.loads(paths["tokenizer.json"].read_text(encoding="utf8"))["model"]["vocab"]
        self.words = {idx: word.replace("Ġ", " ") for word, idx in vocab.items()}

    def __call__(self, gray):
        import numpy as np

        gray = trim(gray)
        if gray is None:
            return dict(latex="", issues=["未检测到有效像素"])
        ratio = min(672/gray.shape[1], 192/gray.shape[0], 1.)
        tried = set()
        for _ in range(6):
            image = tensor(gray, ratio)
            tried.add(image.shape[-1])
            width = 32*(1+int(self.resizer.run(None, {"input": image})[0].argmax()))
            if width in tried:
                break
            ratio *= width / image.shape[-1]
        context = self.encoder.run(None, {"input": image})[0]
        ids = [1]
        stopped = False
        for _ in range(180):
            seq = np.array([ids], dtype=np.int64)
            logits = self.decoder.run(None, dict(x=seq, mask=np.ones(seq.shape, dtype=bool), context=context))[0]
            token = int(logits[0, -1].argmax())
            if token == 2:
                stopped = True
                break
            if token <= 1 or token not in self.words:
                break
            ids.append(token)
            if len(ids) > 24 and ids[-8:] == ids[-16:-8] == ids[-24:-16]:
                break
        latex = "".join(self.words[t] for t in ids[1:]).strip()
        return dict(latex=latex, issues=warnings(latex, stopped))
