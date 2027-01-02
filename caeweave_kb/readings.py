"""Independent font checks for an edition with repeated, consistent table typography."""
from __future__ import annotations

import hashlib
import re
import unicodedata
from collections import Counter

from .calibration import LABELS, curve_headers
from .table_ocr import crop

NUMBER = re.compile(r"[+-]?(?:\d+(?:\.\d*)?|\.\d+)(?:[Ee][+-]?\d+)?", re.ASCII)
DASHES = str.maketrans("−–—﹣－", "-----")


def normalized(value):
    return unicodedata.normalize("NFKC", value).translate(DASHES).strip()


def numeric(text):
    # NFKC would append a footnote or exponent as another decimal digit.
    if re.search("[①-⑳⁰¹²³⁴-⁹₀-₉]", text):
        return None
    value = normalized(text)
    return value if NUMBER.fullmatch(value) else None


def label_match(raw, candidate, score, similarity):
    """Reject visually similar labels when the letter or subscript differs."""
    value = normalized(raw).replace(" ", "")
    label = normalized(candidate).replace(" ", "")
    if value == label:
        return True
    if similarity < .90 and score > .88:
        return False
    if numeric(value):
        return False
    if value and re.match("[A-Za-z]", value) and re.match("[A-Za-z]", label):
        if value[0].casefold() != label[0].casefold():
            return False
        prefix, expected = value.split("/")[0], label.split("/")[0]
        if re.search(r"\d", prefix) and prefix != expected:
            return False
        if score > .92 and len(prefix) > 1 and prefix.isalpha() and prefix != expected:
            return False
        if prefix == "E" and expected != "E" and score > .9:
            return False
    return True


def glyphs(a):
    import numpy as np

    pos = np.flatnonzero((a < 145).any(axis=0))
    for group in np.split(pos, np.where(np.diff(pos) > 1)[0]+1):
        if not group.size:
            continue
        part = a[:, group[0]:group[-1]+1]
        y = np.flatnonzero((part < 145).any(axis=1))
        yield part[y[0]:y[-1]+1], y[0]


def vector(a, size):
    import cv2
    import numpy as np

    mask = 255. - cv2.resize(a, size, interpolation=cv2.INTER_AREA).astype(np.float32)
    return mask.ravel() / max(float(np.linalg.norm(mask)), 1e-6)


# Grid positions of visually identified symbols. No table value is supplied to OCR.
SYMBOLS = {
    "2-220_1": {0: ["ρ/(kg/m³)", "E/GPa", "ν", "σ₀/MPa", "Eₜ/MPa", "C/s⁻¹", "P", "Fₛ"]},
    "2-221_1": {0: ["ρ/(kg/m³)", "G/GPa", "硬化模量/GPa", "屈服强度/MPa"]},
    "2-222_1": {0: ["C/(m/s)", "S₁", "S₂", "S₃", "γ₀", "α"]},
    "2-223_1": {0: ["ρ/(kg/m³)", "E/GPa", "ν", "σ₀/MPa", "Eₚ/GPa", "Fₛ"]},
    "2-224_1": {0: ["ρ/(kg/m³)", "E/GPa", "ν", "σ₀/MPa", "Eₜ/MPa", "C/s⁻¹", "P", "Fₛ"]},
    "2-225_1": {0: ["ρ/(kg/m³)", "E/GPa", "ν", "σ₀/MPa", "Etan/GPa", "β", "C/s⁻¹", "P", "Fₛ"]},
    "2-226_1": {0: ["ρ/(kg/m³)", "E/GPa", "ν", "σ₀/MPa", "Eₜ/GPa", "β"]},
    "2-227_1": {0: ["A/MPa", "B/MPa", "n", "C", "m"]},
    "3-57_1": {0: ["ρ/(kg/m³)", "E/GPa", "A/MPa", "B/MPa", "n", "C", "m"],
               2: ["Cₚ/(J·kg⁻¹·K⁻¹)", "Tᵣ/K", "Tₘ/K", "K₁/GPa", "K₂/GPa", "K₃/GPa", "Γ₀"]},
    "2-146_1": {0: ["厚度/mm", "K/MPa", "n", "ε₀"]},
    "2-148_1": {0: ["C₀/MPa", "C₁/MPa", "C₃", "C₄", "C₅/MPa", "q"]},
    "2-149_1": {0: ["ρ/(ton/mm³)", "E/MPa", "PR", "HR", "P1", "P2", "M", "R00", "R45", "R90"],
                2: ["LCID", "E₀", "AOPT", "A₁", "A₂", "A₃", "V₁", "V₂", "V₃"]},
    "2-150_1": {0: ["ρ/(ton/mm³)", "E/MPa", "PR", "HR", "P1", "P2", "R00", "R45", "R90"],
                2: ["LCID", "E₀", "AOPT", "A₁", "A₂", "A₃", "V₁", "V₂", "V₃"],
                4: ["D₁", "D₂", "D₃", "BETA"]},
    "2-153_1": {0: ["厚度/mm", "K/MPa", "n", "ε₀"]},
    "2-145_1": {0: ["厚度/mm", "A/MPa", "B/MPa", "n", "C", "m"]},
    "2-216_1": {0: ["A/MPa", "B/MPa", "n", "C", "m", "D₁", "D₂", "D₃", "D₄", "D₅"]},
    "2-217_1": {0: ["ρ/(kg/m³)", "E/GPa", "ν", "Cₚ/(J·kg⁻¹·K⁻¹)", "Tᵣ/K", "Tₘ/K", "ε̇₀", "A/MPa", "B/MPa"],
                2: ["n", "C", "m", "D₁", "D₂", "D₃", "D₄", "D₅"]},
    "2-219_1": {0: ["ρ/(kg/m³)", "G/Pa", "E/Pa", "PR", "DTF", "VP"],
                2: ["A/Pa", "B/Pa", "n", "C", "m", "TM/K", "TR/K", "EPSO/s⁻¹"],
                4: ["Cₚ/(J·kg⁻¹·K⁻¹)", "PC/Pa", "SPALL", "IT", "D₁", "D₂", "D₃", "D₄"]},
    "7-48_1": {0: ["ρ/(g/cm³)", "C₁/(cm/μs)", "S₁", "Gruneisen 系数"]},
    "3-104_1": {1: ["ρ", "E", "PR", "SIGY", "VF", "MU", "BULK", "AOPT"],
                6: ["A₁", "A₂", "A₃"], 8: ["O₁", "O₂", "O₃"]},
}


class FontCheck:
    def __init__(self, folder, parts):
        import cv2
        import numpy as np
        from PIL import Image

        cv2.setNumThreads(1)
        digits, symbols = [], []
        by_part = {key: [(r, c, name) for r, names in headers.items()
                         for c, name in enumerate(names)] for key, headers in SYMBOLS.items()}
        for key, i, j, name in LABELS:
            by_part.setdefault(key, []).append((i, j, name))
        for key, labels in by_part.items():
            with Image.open(folder / (key + ".png")) as img:
                pixels = np.asarray(img)
            grid = parts[key]["boxes"]
            for row, col, name in labels:
                a = crop(pixels, grid[row][col])
                symbols.append((name, a.shape[1]/a.shape[0], vector(a, (60, 28))))
            if key == "2-216_1":
                # Visual calibration at the individual digit level.
                for col, entries in {
                    0: {0:"2", 1:"4", 2:"9"}, 1: {0:"8"}, 2: {0:"0", 2:"7", 4:"6"},
                    3: {3:"5"}, 5: {2:"3"}, 6: {0:"1"},
                }.items():
                    pieces = list(glyphs(crop(pixels, grid[1][col])))
                    for index, digit in entries.items():
                        digits.append((digit, vector(pieces[index][0], (16, 24))))
            if key == "2-219_1":
                pieces = list(glyphs(crop(pixels, grid[1][0])))
                digits.append(("E", vector(pieces[4][0], (16, 24))))
        self.digits = [d[0] for d in digits]
        self.digit_vectors = np.stack([d[1] for d in digits])
        self.symbols = [s[0] for s in symbols]
        self.aspect = np.array([s[1] for s in symbols])
        self.shape_vectors = np.stack([s[2] for s in symbols])

    def number(self, a):
        h, w = a.shape
        if not 12 <= h <= 45 or w > h * 10:
            return None
        chars = []
        for piece, y in glyphs(a):
            ph, pw = piece.shape
            if ph < h * .34:
                if .70*h < y and .08*h < pw < .32*h and ph > .09*h:
                    chars.append(".")
                elif .28*h < y < .68*h and .36*h < pw < .92*h:
                    chars.append("-")
                else:
                    return None
            elif ph < h*.76 or pw > h*.96 or pw < h*.22:
                return None
            else:
                confidence = self.digit_vectors @ vector(piece, (16, 24))
                best = int(confidence.argmax())
                if confidence[best] < .845:
                    return None
                chars.append(self.digits[best])
        return numeric("".join(chars))

    def read(self, a, cell):
        import numpy as np

        raw = " ".join(line[0] for line in cell)
        score = min((line[1] for line in cell), default=0)
        if a is None:
            return ["", "blank", None]
        n = self.number(a)
        if n is not None:
            if numeric(raw) == n:
                return [n, "agree", score]
            if n == "8" and normalized(raw) == "S":
                return ["S", "uncertain", score]
            return [n, "conflict", score]
        asp = a.shape[1]/a.shape[0]
        weights = np.minimum(self.aspect / asp, asp / self.aspect)
        confidence = weights ** .45 * (self.shape_vectors @ vector(a, (60, 28)))
        best = int(confidence.argmax())
        if confidence[best] > .88 and label_match(raw, self.symbols[best], score, confidence[best]):
            return [self.symbols[best], "symbol", score]
        if not raw or score < .91 or (numeric(raw) and score < .98):
            return [raw or "?", "uncertain", score]
        return [raw, "ocr", score]


def interpret(manifest, folder):
    import numpy as np
    from PIL import Image

    parts = {p["key"]: p for t in manifest["tables"] for p in t["parts"]}
    checker = FontCheck(folder, parts)
    for key, part in parts.items():
        with Image.open(folder / (key+".png")) as source:
            gray = np.asarray(source)
        part["cells"] = [
            [checker.read(crop(gray, box), cell) for box, cell in zip(boxes, observations)]
            for boxes, observations in zip(part["boxes"], part["raw"])
        ]
        for i, row in enumerate(part["cells"]):
            curve = curve_headers(key, i, len(row))
            for j, cell in enumerate(row):
                box = part["boxes"][i][j]
                if box[1] == box[3]:
                    row[j] = ["", "merged", None]
                elif j < len(curve):
                    cell[0], cell[1] = curve[j], "symbol"
                elif j < len(SYMBOLS.get(key, {}).get(i, [])):
                    cell[0], cell[1] = SYMBOLS[key][i][j], "symbol"
                elif cell[0] == "?" and (key, i, j) in MISSING:
                    cell[0] = MISSING[key, i, j]
                elif cell[1] == "conflict":
                    # Conflicting readings checked against the source crops. Apply
                    # only if the same two independent readings recur.
                    raw = " ".join(line[0] for line in part["raw"][i][j])
                    pair = hashlib.sha256((raw + '\0' + cell[0]).encode()).hexdigest()[:20]
                    resolution = REVIEW.get((key, i, j, pair))
                    if resolution is not None:
                        cell[0], cell[1] = (raw if resolution == "ocr" else cell[0]), "reviewed"
            # Repeated labels can signal lost subscripts. Never renumber by guess.
            counts = Counter(normalized(c[0]) for c in row if c[0] and not numeric(c[0]))
            for c in row:
                if not curve and counts[normalized(c[0])] > 1 and c[0] not in ("—", "none"):
                    c[1] = "uncertain"


MISSING = {
    ("2-122_1", 0, 4): "χ",
    ("2-143_1", 0, 4): "χ",
    ("2-239_1", 1, 7): "θ₁I₁",
    ("8-6_2", 7, 1): "—",
    ("8-27_1", 16, 1): "φ",
    ("11-53_1", 4, 2): "—",
    ("11-53_1", 5, 2): "—",
    ("11-53_1", 6, 2): "—",
    ("11-53_1", 7, 2): "—",
    ("11-53_1", 11, 2): "—",
    ("11-53_1", 14, 2): "—",
    ("11-53_1", 16, 2): "—",
    ("11-57_1", 2, 5): "—",
    ("11-57_1", 4, 0): "—",
    ("11-57_1", 4, 1): "—",
    ("11-57_1", 4, 2): "—",
    ("11-57_1", 4, 4): "—",
    ("11-57_1", 4, 5): "—",
    ("11-57_1", 4, 6): "—",
    ("11-57_1", 4, 7): "—",
    ("11-57_1", 4, 8): "—",
    ("11-57_1", 6, 0): "—",
    ("11-57_1", 6, 1): "—",
    ("11-57_1", 6, 3): "—",
    ("11-57_1", 6, 4): "—",
    ("11-57_1", 6, 5): "—",
    ("11-57_1", 8, 1): "—",
    ("11-57_1", 8, 7): "—",
    ("11-57_1", 8, 8): "—",
    ("11-57_1", 10, 2): "—",
    ("11-57_1", 10, 3): "—",
    ("12-2_1", 0, 7): "ω",
    ("12-17_1", 6, 0): "λ",
    ("12-35_1", 0, 8): "ω",
    ("12-47_1", 0, 8): "ω",
    ("12-48_1", 0, 8): "ω",
    ("12-49_1", 0, 8): "ω",
    ("12-51_1", 0, 7): "ω",
    ("12-74_1", 0, 8): "ω",
    ("12-75_1", 0, 4): "ω",
    ("12-84_1", 0, 7): "ω",
    ("12-101_1", 10, 0): "ω",
    ("12-102_1", 0, 8): "ω",
    ("12-107_1", 0, 8): "ω",
    ("12-116_1", 0, 4): "ω",
    ("12-118_1", 0, 7): "ω",
    ("12-122_1", 0, 7): "ω",
    ("12-130_1", 0, 7): "ω",
    ("12-150_2", 0, 1): "ω",
    ("12-156_1", 0, 8): "ω",
    ("12-158_1", 5, 0): "ω",
    ("13-8_1", 6, 1): "—",
    ("13-51_2", 11, 1): "—",
    ("13-51_2", 13, 1): "—",
    ("13-65_1", 0, 5): "Γ",
    ("13-75_1", 0, 5): "Γ",
    ("13-109_1", 0, 3): "Γ",
}


REVIEW = {
    ("2-235_1", 1, 4, "2bf0629278ebf4be69c0"): "shape",
    ("6-11_1", 1, 3, "079596e53a05e97b768c"): "shape",
    ("7-33_1", 1, 2, "0640eb80add0cfbec06d"): "shape",
    ("10-2_1", 6, 0, "89d9d6d5b692afc5448b"): "shape",
    ("11-21_1", 2, 4, "238f7c1cab382de453b5"): "shape",
    ("11-32_1", 16, 1, "7d8f9bb5f168e9e3343c"): "shape",
    ("11-90_1", 3, 5, "cc02c4cca6e0847a1a2c"): "shape",
    ("13-18_1", 2, 3, "89d9d6d5b692afc5448b"): "shape",
    ("13-36_1", 3, 3, "bbb052f0d5bd09c5d070"): "ocr",
    ("13-139_1", 8, 6, "f4d1b677184c6409c722"): "ocr",
    ("13-140_1", 8, 6, "f4d1b677184c6409c722"): "ocr",
    ("13-144_1", 2, 3, "60bb56bf69206e928295"): "shape",
}
