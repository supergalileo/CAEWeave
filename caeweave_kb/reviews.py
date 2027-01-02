"""Replay private, image-bound transcriptions and publish their local audit trail."""
from __future__ import annotations

import base64
import hashlib
import io
import json
import re
from collections import defaultdict
from html import escape
from pathlib import Path

TITLES = {"corrected": "已修改", "confirmed": "原读数一致", "unresolved": "待确认"}
REPORTS = ("逐格复核记录.html", "待确认清单.html")


def apply_reviews(path, manifest, images):
    if not path.exists():
        return []
    from PIL import Image

    data = json.loads(path.read_text(encoding="utf8"))
    if (not isinstance(data, dict) or data.get("source") != manifest["source"]
            or data.get("version") != 1 or not isinstance(data.get("items"), list)
            or not data["items"] or data.get("count") != len(data["items"])):
        raise ValueError("复核记录版本、手册指纹或条数不符")
    grades = {g["page"]: g["name"] for g in manifest["grades"]}
    parts = {p["key"]: (t, p) for t in manifest["tables"] for p in t["parts"]}
    groups = defaultdict(list)
    seen = set()
    for i, item in enumerate(data["items"], 1):
        if not isinstance(item, dict) or item.get("id") != i:
            raise ValueError(f"复核记录序号不连续，第 {i} 条")
        key, row, col = (item.get(k) for k in ("key", "row", "col"))
        if (not isinstance(key, str) or not re.fullmatch(r"\d+-\d+_\d+", key) or key not in parts
                or any(type(n) is not int or n < 1 for n in (row, col)) or (key, row, col) in seen):
            raise ValueError(f"复核记录位置无效或重复，第 {i} 条")
        seen.add((key, row, col))
        groups[key].append(item)

    # Finish validating the entire batch before modifying a single grid.
    pending = []
    for key, entries in groups.items():
        table, part = parts[key]
        with Image.open(images / (key + ".png")) as source:
            for entry in entries:
                r, c = entry["row"] - 1, entry["col"] - 1
                where = f"{key} 第 {r+1} 行第 {c+1} 列"
                try:
                    cell = part["cells"][r][c]
                    box = part["boxes"][r][c]
                except IndexError as exc:
                    raise ValueError(f"复核位置越界，{where}") from exc
                if (entry.get("page") != part["page"] or entry.get("box") != list(box)
                        or entry.get("old") != cell[0] or cell[1] not in ("uncertain", "conflict")
                        or hashlib.sha256(source.crop(box).tobytes()).hexdigest() != entry.get("proof")):
                    raise ValueError(f"复核资料与原图或原读数不符，{where}")
                value, note = entry.get("value"), entry.get("note", "")
                if (not isinstance(note, str) or "value" not in entry
                        or (value is None and not note.strip())
                        or (value is not None and (not isinstance(value, str) or not value.strip()))):
                    raise ValueError(f"复核读数无效或缺少待确认原因，{where}")
                state = "confirmed" if value == cell[0] else "corrected"
                if value is None:
                    state = "unresolved"
                record = dict(entry, state=state, note=note, code=table["code"], title=table["title"],
                              material=grades.get(table["grade_page"], "通用表"))
                pending.append((cell, record))
    for cell, record in pending:
        cell[:2] = ([record["value"], "reviewed"] if record["value"] is not None
                    else ["待确认", "unresolved"])
    return sorted((record for _, record in pending), key=lambda x: x["id"])


def write_reports(stage, records, pdf):
    from PIL import Image

    template = Path(__file__).with_name("material_reviews.html").read_text(encoding="utf8")
    # Embed the original pixels so a report can be read without the OCR cache.
    groups = defaultdict(list)
    for record in records:
        groups[record["key"]].append(record)
    rows = {}
    for key, entries in groups.items():
        with Image.open(stage / "images" / (key + ".png")) as source:
            for e in entries:
                buf = io.BytesIO()
                source.crop(e["box"]).save(buf, "PNG")
                image = base64.b64encode(buf.getvalue()).decode("ascii")
                state, page = e["state"], e["page"]
                rows[e["id"]] = (
                    f'<tr data-state="{state}"><td>#{e["id"]}<br><b>{TITLES[state]}</b></td>'
                    f'<td>{escape(e["material"])} · 表 {escape(e["code"])} · 分表 {key.split("_")[1]}'
                    f'<br>{escape(e["title"])}<br><a href="{escape(pdf)}#page={page}" target="_blank" '
                    f'rel="noopener">PDF 第 {page} 页</a> · 第 {e["row"]} 行第 {e["col"]} 列</td>'
                    f'<td><a href="images/{key}.png" target="_blank" rel="noopener" title="查看完整原表">'
                    f'<img loading="lazy" src="data:image/png;base64,{image}" alt="原格 {e["id"]}"></a></td>'
                    f'<td>{escape(e["old"])}</td><td><strong>{escape(e["value"] or "待确认")}</strong>'
                    f'<small>{escape(e["note"])}</small></td></tr>'
                )
    for i, name in enumerate(REPORTS):
        selected = [e for e in records if i == 0 or e["state"] == "unresolved"]
        other = REPORTS[1-i]
        html = (template.replace("{{title}}", Path(name).stem).replace("{{count}}", str(len(selected)))
                .replace("{{other}}", other).replace("{{link}}", Path(other).stem)
                .replace("<!--rows-->", "".join(rows[e["id"]] for e in selected)))
        (stage / name).write_text(html, encoding="utf8")
