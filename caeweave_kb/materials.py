"""Local edition-specific material tables and provenance-preserving grade search."""
from __future__ import annotations

import json
import os
import re
import shutil
import sqlite3
import tempfile
import unicodedata
from collections import Counter
from contextlib import closing
from pathlib import Path
from urllib.parse import quote

from . import index, reviews
from .handbook import SOURCE_SHA256
from .library import Library, fingerprint
from .readings import normalized, numeric

NOTE = "图片表格识别结果，未逐项人工核验。请按表号核对原表、适用条件和单位，不要合并不同来源的参数。"
SCHEMA = """
CREATE TABLE source(id TEXT,revision INTEGER,digest TEXT,summary TEXT);
CREATE TABLE grades(page INTEGER PRIMARY KEY, last_page INTEGER, name TEXT,
                    chapter TEXT, aliases TEXT);
CREATE TABLE tables(code TEXT PRIMARY KEY, grade_page INTEGER, title TEXT,
                    caption_page INTEGER, pages TEXT, units TEXT);
CREATE TABLE fragments(code TEXT, part INTEGER, page INTEGER, image TEXT,
                       cells TEXT, boxes TEXT, observations TEXT, PRIMARY KEY(code,part));
CREATE TABLE parameters(code TEXT, part INTEGER, row_no INTEGER, col_no INTEGER,
                        label TEXT, unit TEXT, value TEXT, reading TEXT, header_reading TEXT,
                        PRIMARY KEY(code,part,row_no,col_no,label));
CREATE TABLE cell_reviews(id INTEGER PRIMARY KEY, image TEXT, row_no INTEGER, col_no INTEGER,
                          original TEXT, replacement TEXT, state TEXT, note TEXT, proof TEXT,
                          UNIQUE(image,row_no,col_no));
CREATE INDEX by_grade ON tables(grade_page);
"""


def key(text):
    # Keep dots and slashes: they distinguish EN numbers and composite systems.
    return re.sub(r"[\s_‐‑‒–—−-]+", "", unicodedata.normalize("NFKC", text).casefold())


def aliases(name):
    normal = unicodedata.normalize("NFKC", name).strip()
    base = normal.split("(")[0].strip()
    labels = {name, base}
    for term in [base, *re.findall(r"\(([^()]+)\)", normal)]:
        if re.fullmatch(r"(?=.*[A-Za-z])(?=.*\d)[A-Za-z0-9\-/. ]+", term):
            labels.add(term)
        code = re.match(r"^([A-Za-z0-9][A-Za-z0-9 .\-−/]*\d[A-Za-z0-9.\-−/]*)", term)
        if code:
            labels.add(code[1])
    # Symbolic aliases should only come from the actual heading.
    return sorted({key(s) for s in labels if key(s)})


def unit_system(title):
    match = re.search(r"单位制(?:为|是)?\s*[：:]?\s*([^，。；,（）()]+)", title)
    return match[1].strip() if match else ""


def parameters(rows):
    """Project only aligned header/value bands. Keep complex grids intact."""
    labels = None
    for ri, row in enumerate(rows, 1):
        filled = [c for c in row if c[0]]
        values = sum(numeric(c[0]) is not None for c in filled)
        if len(row) < 2 or not filled:
            labels = None
            continue
        if not values:
            labels = row
            continue
        if labels is None or len(labels) != len(row) or values * 2 < len(filled):
            labels = None
            continue
        for ci, (label, cell) in enumerate(zip(labels, row), 1):
            value = numeric(cell[0])
            if (label[0] in ("", "?", "—", "…", "一") or value is None
                    or "unresolved" in (cell[1], label[1])):
                continue
            # A leading parenthesized ratio can itself contain a slash.
            match = re.match(r"^(\([^()]+\))/(.+)$", label[0])
            if match:
                name, unit = match.groups()
            else:
                name, _, unit = label[0].partition("/")
            yield (ri, ci, name.strip(), unit.strip(), value, cell[1], label[1])


def dump(value):
    return json.dumps(value, ensure_ascii=False, separators=(",", ":"), allow_nan=False)


def inline_parameters(record):
    """Only split explicitly verified assignments. Retain their shared source cell."""
    if record.get("inline") is not True or record["state"] == "unresolved":
        return
    labels = set()
    for pair in record["value"].split("，"):
        label, _, rhs = pair.strip().partition("=")
        text, _, unit = rhs.strip().partition(" ")
        text = re.sub(r"×10([⁺⁻]?[⁰¹²³⁴⁵⁶⁷⁸⁹]+)$", lambda m: "E" + normalized(m[1]), text)
        value = numeric(text)
        if (not label or label in labels or value is None or "=" in unit
                or any(c.isspace() for c in label + unit)):
            raise ValueError(f"复核记录 #{record['id']} 的格内参数格式不符或名称重复")
        labels.add(label)
        yield (record["row"], record["col"], label, unit, value, "reviewed", "reviewed")


def populate(db, manifest, card, records=()):
    db.executescript(SCHEMA)
    grades, tables = manifest["grades"], manifest["tables"]
    counts = Counter()
    inline = {}
    for record in records:
        if record.get("inline") is True:
            inline.setdefault(record["key"], []).extend(inline_parameters(record))
    for g in grades:
        g["aliases"] = aliases(g["name"])
        db.execute("INSERT INTO grades VALUES (?,?,?,?,?)",
                   (g["page"], g["end"], g["name"], g["chapter"], dump(g["aliases"])))
    for t in tables:
        code, parts = t["code"], t["parts"]
        t["title"] = t["title"].replace("\ufffe", "-")
        t["units"] = unit_system(t["title"])
        db.execute("INSERT INTO tables VALUES (?,?,?,?,?,?)",
                   (code, t["grade_page"], t["title"], t["caption_page"],
                    dump([p["page"] for p in parts]), t["units"]))
        for num, p in enumerate(parts, 1):
            db.execute("INSERT INTO fragments VALUES (?,?,?,?,?,?,?)",
                       (code, num, p["page"], p["key"] + ".png", dump(p["cells"]),
                        dump(p["boxes"]), dump(p["raw"])))
            counts.update(c[1] for row in p["cells"] for c in row)
            db.executemany("INSERT INTO parameters VALUES (?,?,?,?,?,?,?,?,?)",
                           ((code, num, *row) for row in parameters(p["cells"])))
            db.executemany("INSERT INTO parameters VALUES (?,?,?,?,?,?,?,?,?)",
                           ((code, num, *row) for row in inline.get(p["key"], ())))
    stats = dict(grades=len(grades), with_tables=len({t["grade_page"] for t in tables} - {0}),
                 tables=len(tables), grade_tables=sum(bool(t["grade_page"]) for t in tables),
                 fragments=sum(len(t["parts"]) for t in tables), cells=dict(counts),
                 parameters=db.execute("SELECT count(*) FROM parameters").fetchone()[0],
                 source_sha256=manifest["source"])
    if records:
        db.executemany("INSERT INTO cell_reviews VALUES (?,?,?,?,?,?,?,?,?)",
                       ((r["id"], r["key"] + ".png", r["row"], r["col"], r["old"],
                         r["value"], r["state"], r["note"], r["proof"]) for r in records))
        totals = Counter(r["state"] for r in records)
        stats["reviews"] = {state: totals[state] for state in reviews.TITLES}
    db.execute("INSERT INTO source VALUES (?,?,?,?)",
               (card["id"], card["revision"], manifest["source"], dump(stats)))
    db.commit()
    if db.execute("PRAGMA integrity_check").fetchone()[0] != "ok":
        raise ValueError("材料数据库校验未通过")
    return stats


def publish(lib, card, manifest, cache):
    root = lib.local("materials")
    root.mkdir(exist_ok=True)
    with tempfile.TemporaryDirectory(prefix="stage-", dir=root) as tmp:
        stage = Path(tmp)
        images = stage / "images"
        images.mkdir()
        browser_tables = []
        for t in manifest["tables"]:
            for p in t["parts"]:
                filename = p["key"]+".png"
                shutil.copyfile(cache / filename, images / filename)
        records = reviews.apply_reviews(lib.local("materials/cell_reviews.json"), manifest, images)
        with closing(sqlite3.connect(stage / "parameters.sqlite3")) as db:
            stats = populate(db, manifest, card, records)
        for t in manifest["tables"]:
            parts = [{k: p[k] for k in ("key", "page", "cells")} for p in t["parts"]]
            browser_tables.append({**t, "parts": parts})
        ref = card["source"]
        pdf = lib.resolve(ref)
        if fingerprint(pdf) != manifest["source"]:
            raise ValueError("手册已变化，未发布本次结果")
        href = ("../" + quote(ref["path"].replace("\\", "/"), safe="/")
                if ref["root"] == "personal" else pdf.as_uri())
        if records:
            reviews.write_reports(stage, records, href)
        payload = dump(dict(stats=stats, grades=manifest["grades"], tables=browser_tables,
                            pdf=href, book=card["title"], note=NOTE))
        template = Path(__file__).with_name("material_view.html").read_text(encoding="utf8")
        html = template.replace("/*DATA*/", payload.replace("<", "\\u003c"))
        (stage / "index.html").write_text(html, encoding="utf8")
        (stage / "coverage.json").write_text(json.dumps(stats, ensure_ascii=False, indent=2), encoding="utf8")
        dest = lib.local("materials/images")
        dest.mkdir(exist_ok=True)
        for path in images.iterdir():
            os.replace(path, dest / path.name)
        reports = reviews.REPORTS if records else ()
        for name in (*reports, "coverage.json", "index.html", "parameters.sqlite3"):
            os.replace(stage / name, root / name)
    return {**stats, "path": str(root / "index.html")}


def build(lib: Library, ident: str, jobs=4, cache=None):
    from .handbook import prepare
    from .readings import interpret
    from .table_ocr import run_ocr

    result = index.get(lib, ident)
    card = result["card"]
    if result["status"] != "ok" or card.get("source", {}).get("sha256") != SOURCE_SHA256:
        raise ValueError("请指定已登记且指纹匹配的 2020 年版材料手册")
    if cache is None:
        cache = lib.local("indexes/handbook-v04")
    manifest = prepare(lib.resolve(card["source"]), cache)
    run_ocr(manifest, cache, jobs)
    interpret(manifest, cache)
    return publish(lib, card, manifest, cache)


def _authorized(db, origin, private):
    ident, revision, digest = origin[:3]
    if digest != SOURCE_SHA256:
        raise ValueError("材料库与支持的手册版本不符")
    if private:
        row = db.execute("SELECT data,status FROM cards WHERE id=? AND revision=?",
                         (ident, revision)).fetchone()
        if row and row["status"] == "ok" and json.loads(row["data"]).get("source", {}).get("sha256") == digest:
            return
    else:
        row = db.execute("SELECT 1 FROM cards c JOIN passages p ON p.card_row=c.rowid "
                         "WHERE c.id=? AND c.revision=? AND c.status='ok' AND p.digest=? LIMIT 1",
                         (ident, revision, digest)).fetchone()
        if row:
            return
    raise ValueError("材料手册不可用或未授权")


def query(lib, grade, *, model="", table="", prefix=False, limit=20, offset=0, view=None):
    """Only local users get the grid. MCP requests always use the filtered snapshot."""
    needle = key(grade)
    if not needle or len(grade) > 100 or not 1 <= limit <= 100 or offset < 0:
        raise ValueError("请提供有效的材料名称或牌号，limit 为 1–100，offset 不得为负")
    path = lib.local("materials/parameters.sqlite3")
    if not path.is_file():
        raise ValueError("请先运行 materials-build 生成材料库")
    with closing(sqlite3.connect(path.as_uri()+"?mode=ro", uri=True)) as db:
        db.row_factory = sqlite3.Row
        origin = db.execute("SELECT * FROM source").fetchone()
        if view is None:
            with closing(index.reader(lib)) as local:
                _authorized(local, origin, True)
        else:
            _authorized(view, origin, False)
        matches = []
        for row in db.execute("SELECT * FROM grades ORDER BY page"):
            terms = json.loads(row["aliases"])
            if needle in terms or (prefix and any(a.startswith(needle) for a in terms)):
                matches.append(row)
        results = []
        count = 0
        for g in matches:
            for t in db.execute("SELECT * FROM tables WHERE grade_page=? ORDER BY rowid", (g["page"],)):
                if (table and table.removeprefix("表") != t["code"]) or key(model) not in key(t["title"]):
                    continue
                count += 1
                if count <= offset or len(results) >= limit:
                    continue
                item = dict(grade=g["name"], table=t["code"], title=t["title"], caption_page=t["caption_page"],
                            pdf_pages=json.loads(t["pages"]), unit_system=t["units"])
                if view is None:
                    item["parts"] = [
                        dict(page=r["page"], image=r["image"], rows=json.loads(r["cells"]))
                        for r in db.execute("SELECT * FROM fragments WHERE code=? ORDER BY part", (t["code"],))
                    ]
                    item["parameters"] = [dict(r) for r in db.execute(
                        "SELECT * FROM parameters WHERE code=? ORDER BY part,row_no,col_no", (t["code"],))]
                results.append(item)
        return dict(id=origin["id"], revision=origin["revision"], note=NOTE, total=count,
                    materials=[dict(grade=g["name"], chapter=g["chapter"], page=g["page"],
                                    end=g["last_page"]) for g in matches[:limit]],
                    returned=len(results), offset=offset, results=results)
