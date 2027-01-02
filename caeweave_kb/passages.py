"""Search page and paragraph evidence separately from card metadata."""
from __future__ import annotations

import json

from .extract import extract

SCHEMA = """
CREATE TABLE IF NOT EXISTS coverage(
    card_row INTEGER, origin TEXT, digest TEXT, report TEXT, PRIMARY KEY(card_row,origin)
);
CREATE VIRTUAL TABLE IF NOT EXISTS passages USING fts5(
    body, title, heading, card_row UNINDEXED, origin UNINDEXED, digest UNINDEXED,
    unit UNINDEXED, position UNINDEXED, subposition UNINDEXED
);
"""


def available(db, prefix=""):
    return db.execute(f"SELECT 1 FROM {prefix}sqlite_master WHERE name='coverage'").fetchone() is not None


def add(db, lib, card, row, warnings, *, previously_indexed=False):
    from .index import tokenize
    from .library import fingerprint

    ref = card.get("source")
    if not ref or card["kind"] == "model":
        return
    path = lib.resolve(ref)
    if path.suffix.lower() not in {".pdf", ".docx"} or not path.is_file():
        return
    digest = ref.get("sha256") or fingerprint(path)
    result = extract(path)
    info = result.info
    if info.get("format") == "pdf" and info["state"] in ("scan", "indexed"):
        from .processed import supplement
        supplement(lib, card, digest, result)
    origin = f"{ref['root']}:{ref['path']}"
    if info["state"] in ("unavailable", "error"):
        msg = f"{origin} {info['reason']}，未索引正文"
        if previously_indexed:
            raise ValueError(msg + "，已保留旧索引")
        warnings.append(msg)
    if result.outline and not card.get("passages"):
        info["outline"] = result.outline
    db.execute("INSERT INTO coverage VALUES (?,?,?,?)",
               (row, origin, digest, json.dumps(info, ensure_ascii=False)))
    title = tokenize(" ".join([card["title"], *card.get("keywords", [])]))
    db.executemany("INSERT INTO passages VALUES (?,?,?,?,?,?,?,?,?)", (
        (tokenize(text), title, tokenize(heading), row, origin, digest, unit, start, end)
        for unit, start, end, heading, text in result.blocks
    ))


def reports(db, ident=None):
    if not available(db):
        return []
    result = []
    paragraph_counts = dict(db.execute(
        "SELECT card_row,count(*) FROM passages WHERE unit='paragraph' GROUP BY card_row"
    ))
    for data in db.execute(
        "SELECT c.id,c.title,c.kind,c.revision,v.origin,v.digest,v.report,v.card_row "
        "FROM coverage v JOIN cards c ON v.card_row=c.rowid "
        "WHERE (? IS NULL OR c.id=?) ORDER BY c.kind,c.id,c.revision", (ident, ident)
    ):
        item = dict(data)
        info = json.loads(item.pop("report"))
        info.pop("outline", None)
        row = item.pop("card_row")
        if info.get("format") == "docx":
            info["indexed_paragraphs"] = paragraph_counts.get(row, 0)
        result.append({**item, **info})
    return result


def with_outline(db, rowid, card, prefix=""):
    if not card.get("passages") and available(db, prefix):
        row = db.execute(f"SELECT report FROM {prefix}coverage WHERE card_row=?", (rowid,)).fetchone()
        if row:
            info = json.loads(row[0])
            if info.get("outline"):
                card["passages"] = info["outline"]
            if info.get("pages"):
                card.setdefault("page_count", info["pages"])
    return card


def location(unit, pos, sub):
    if unit == "pdf_ocr":
        return f"PDF 第 {pos} 页（OCR 待核）"
    if unit == "pdf":
        return f"PDF 第 {pos} 页"
    if unit == "table":
        return f"表 {pos} 第 {sub} 行"
    return f"正文第 {pos} 段"


def _hit(row, text, *, excerpt_allowed=True):
    from .index import excerpt

    item = {key: row[key] for key in ("id", "revision", "kind", "title", "scope", "status")}
    unit = row["unit"]
    item["location"] = location(unit, row["position"], row["subposition"])
    item["pdf_page" if unit in ("pdf", "pdf_ocr") else unit] = row["position"]
    if unit == "pdf_ocr":
        item["ocr"] = True
    if unit == "table":
        item["row"] = row["subposition"]
    if row["origin"]:
        item["origin"] = row["origin"]
    if excerpt_allowed:
        item["snippet"] = excerpt(text)[:180]
        if row["heading"]:
            item["heading"] = excerpt(row["heading"])[:100]
    return item


def find(db, query, *, ident=None, kind=None, scope=None, revision=None, limit=10,
         offset=0, semantic=False, unique=False, all_revisions=False):
    from .index import match_query

    if not 1 <= limit <= 100 or offset < 0:
        raise ValueError("limit 应在 1 到 100 之间，offset 不能为负")
    match = match_query(query)
    if not available(db):
        return []
    where, params = [], []
    for column, value in (("id", ident), ("kind", kind), ("scope", scope), ("revision", revision)):
        if value is not None:
            where.append(f"c.{column}=?")
            params.append(value)
    if revision is None and not all_revisions:
        where.append("c.revision=(SELECT max(revision) FROM cards WHERE id=c.id)")
    select = ("SELECT c.id,c.kind,c.title,c.revision,c.status,c.scope,p.unit,p.position,"
              "p.subposition,p.origin,p.heading,p.digest,p.rowid AS pid ")
    source = " FROM passages p JOIN cards c ON c.rowid=p.card_row WHERE " + (
        " AND ".join(where) if where else "1")
    if semantic:
        from .semantic import related
        return related(db, query, select, source, params, limit, offset, unique)

    # A book title alone is not evidence. Require at least one hit in the body.
    body = match.replace(" AND ", " OR ")
    sql = (select + ",snippet(passages,0,'','',' … ',34) AS quote" + source +
           " AND passages MATCH ? ORDER BY bm25(passages,4,0.4,0.8),c.id,p.rowid")
    hits, seen = [], set()
    for row in db.execute(sql, (*params, f"({match}) AND body:({body})")):
        key = (row["id"], row["revision"]) if unique else (row["digest"], row["unit"],
                                                           row["position"], row["subposition"])
        if key in seen:
            continue
        seen.add(key)
        if len(seen) <= offset:
            continue
        hits.append(_hit(row, row["quote"], excerpt_allowed=row["origin"] is not None))
        if len(hits) >= limit:
            break
    return hits


def merge(db, items, query, limit, **filters):
    """Enrich card results and include documents found only in the body."""
    if not query or not available(db):
        return items
    matches = find(db, query, unique=True, limit=100, **filters)
    by_id = {(item["id"], item["revision"]): item for item in items}
    for hit in matches:
        key = hit["id"], hit["revision"]
        if key not in by_id:
            meta = db.execute("SELECT record,issues FROM cards WHERE id=? AND revision=?", key).fetchone()
            item = {"record": meta["record"], "issues": json.loads(meta["issues"]),
                    "line": None, "snippet": "", "origin": None}
            by_id[key] = item
        by_id[key].update(hit)
    return list(by_id.values())[:limit]
