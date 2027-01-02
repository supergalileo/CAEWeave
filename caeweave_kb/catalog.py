"""Read-only MCP view. Filter both searchable text and results before serving."""
from __future__ import annotations

import json
import re
import sqlite3
import threading
import unicodedata
from contextlib import contextmanager

from . import index, passages
from .library import KINDS, Library


def catalog_card(card: dict) -> dict:
    """Allow only typed bibliographic fields, never notes, paths or attachments."""
    result = {k: card[k] for k in ("id", "revision", "title", "kind", "scope")}
    for key in ("edition", "isbn", "publisher"):
        if isinstance(card.get(key), str):
            result[key] = card[key]
    for key in ("publication_year", "page_count"):
        if type(card.get(key)) is int:
            result[key] = card[key]
    for key in ("authors", "keywords"):
        if isinstance(card.get(key), list):
            result[key] = [v for v in card[key] if isinstance(v, str)]
    chapters = []
    passages = card.get("passages", [])
    for section in passages if isinstance(passages, list) else []:
        if not isinstance(section, dict) or not isinstance(section.get("chapter"), str):
            continue
        item = {"chapter": section["chapter"]}
        pages = section.get("pdf_pages_1_based")
        if isinstance(pages, list):
            item["pdf_pages_1_based"] = [p for p in pages if type(p) is int and p >= 1]
        if type(section.get("level")) is int:
            item["level"] = section["level"]
        chapters.append(item)
    if chapters:
        result["passages"] = chapters
    result["mcp_catalog"] = True
    return result


def populate(db: sqlite3.Connection, lib: Library, scopes: frozenset[str]) -> None:
    """Keep the persistent database read-only and detach it before tool calls."""
    db.row_factory = sqlite3.Row
    db.executescript(index.SCHEMA)
    db.execute("ATTACH DATABASE ? AS local_kb", (lib.database.as_uri() + "?mode=ro",))
    db.execute("CREATE TABLE approved(original INTEGER PRIMARY KEY, published INTEGER)")
    db.execute("CREATE TABLE visible_text(original INTEGER PRIMARY KEY, published INTEGER, access TEXT)")
    db.execute("BEGIN")
    for row in db.execute("SELECT rowid, data, status, issues, scope FROM local_kb.cards"):
        if scopes and row["scope"] not in scopes:
            continue
        card = json.loads(row["data"])
        passages.with_outline(db, row["rowid"], card, "local_kb.")
        if card.get("mcp_catalog") is True:
            public = catalog_card(card)
            access = card.get("mcp_text", "off")
            public["mcp_text"] = access
            key = index.insert_card(db, public, "", row["status"], [])
            index.insert_text(db, key, public, None, "")
            if access in ("locations", "excerpts"):
                db.execute("INSERT INTO visible_text VALUES (?,?,?)", (row["rowid"], key, access))
        elif card.get("external_sharing") is True:
            key = index.insert_card(db, card, "", row["status"], json.loads(row["issues"]))
            db.execute("INSERT INTO approved VALUES (?,?)", (row["rowid"], key))
            db.execute("INSERT INTO visible_text VALUES (?,?,?)", (row["rowid"], key, "full"))
    # Remap row IDs only for explicitly shared cards. A catalog-only book
    # cannot be matched by its filename, private notes or indexed source body.
    if db.execute("SELECT 1 FROM approved LIMIT 1").fetchone():
        db.execute("""INSERT INTO documents
                      SELECT d.title,d.tags,d.details,d.body,d.origin,a.published
                      FROM local_kb.documents d JOIN approved a ON d.card_row=a.original""")
    if passages.available(db, "local_kb.") and db.execute("SELECT 1 FROM visible_text LIMIT 1").fetchone():
        # NULL = position only, empty = short extract, named origin = full card.
        db.execute("""INSERT INTO passages
                      SELECT p.body,p.title,p.heading,v.published,
                        CASE v.access WHEN 'full' THEN p.origin WHEN 'excerpts' THEN '' ELSE NULL END,
                        p.digest,p.unit,p.position,p.subposition
                      FROM local_kb.passages p JOIN visible_text v ON p.card_row=v.original""")
    db.commit()
    db.execute("DETACH DATABASE local_kb")
    db.execute("PRAGMA query_only=ON")


class Catalog:
    """Share one immutable snapshot across stdio worker threads until reindex."""

    def __init__(self, lib: Library, scopes=()):
        self.lib = lib
        self.scopes = frozenset(scopes)
        self._lock = threading.Lock()
        self._db = None
        self._stamp = None

    @contextmanager
    def read(self):
        with self._lock:
            stat = self.lib.database.stat()
            stamp = stat.st_ino, stat.st_mtime_ns, stat.st_size
            if self._db is None or stamp != self._stamp:
                db = sqlite3.connect(":memory:", uri=True, check_same_thread=False)
                try:
                    populate(db, self.lib, self.scopes)
                except Exception:
                    db.close()
                    raise
                if self._db is not None:
                    self._db.close()
                self._db, self._stamp = db, stamp
            yield self._db

    def close(self):
        with self._lock:
            if self._db is not None:
                self._db.close()
                self._db = None


def lookup(db, ident: str, revision: int | None = None, kind: str | None = None):
    row = db.execute(
        "SELECT data,status,issues FROM cards WHERE id=? AND (? IS NULL OR revision=?) "
        "ORDER BY revision DESC LIMIT 1", (ident, revision, revision)
    ).fetchone()
    if row:
        card = json.loads(row["data"])
        if kind is None or kind == card["kind"]:
            return card, row["status"], json.loads(row["issues"])
    raise ValueError("未找到可访问的卡片或版本")


def headings(card: dict, query: str = "") -> list[dict]:
    sections = catalog_card(card).get("passages", [])
    if not query:
        return sections
    index.match_query(query)
    terms = re.findall(r"\d+(?:\.\d+)+|[^\W_]+", unicodedata.normalize("NFC", query).casefold())
    # The book title may already satisfy some terms, e.g. 'OptiStruct 灵敏度'.
    title = card["title"].casefold()
    specific = [t for t in terms if t not in title] or terms
    def matches(term, chapter):
        if re.fullmatch(r"\d+(?:\.\d+)+", term):
            return re.search(r"(?<![\d.])" + re.escape(term) + r"(?!\d)", chapter) is not None
        return term in chapter

    return [s for s in sections if all(matches(t, s["chapter"].casefold()) for t in specific)]


def search(db, query="", kind=None, scope=None, limit=10, all_revisions=False):
    if kind is not None and kind not in KINDS:
        raise ValueError("不支持的卡片类型")
    if not 1 <= limit <= 30:
        raise ValueError("limit 应在 1 到 30 之间")
    hits = index.search_rows(db, query or None, kind=kind, scope=scope,
                             all_revisions=all_revisions, limit=limit)
    for hit in hits:
        hit.pop("record")
        card, _, _ = lookup(db, hit["id"], hit["revision"])
        hit["access"] = "catalog" if card.get("mcp_catalog") else "full"
        if query and card.get("passages"):
            matches = headings(card, query)
            if matches:
                hit["sections"] = matches[:3]
                hit["section_count"] = len(matches)
        if hit["access"] == "catalog" and not (
                hit.get("location") and card.get("mcp_text") == "excerpts"):
            hit.pop("snippet", None)
    return {"results": hits, "returned": len(hits)}


def details(db, ident, revision=None, kind=None):
    card, status, issues = lookup(db, ident, revision, kind)
    if card.get("mcp_catalog"):
        card["section_count"] = len(card.pop("passages", []))
    return {"card": card, "status": status, "issues": issues,
            "access": "catalog" if card.get("mcp_catalog") else "full"}


def search_text(db, query, ident=None, kind=None, revision=None, limit=8, offset=0, semantic=False):
    if limit > 20:
        raise ValueError("单次正文查询最多 20 条")
    hits = passages.find(db, query, ident=ident, kind=kind, revision=revision,
                         limit=limit, offset=offset, semantic=semantic)
    return {"results": hits, "returned": len(hits), "offset": offset}


def sections(db, ident, query="", revision=None, offset=0, limit=15):
    if not 1 <= limit <= 40 or offset < 0:
        raise ValueError("offset 应非负，limit 应在 1 到 40 之间")
    card, status, _ = lookup(db, ident, revision)
    rows = headings(card, query)
    return {"id": ident, "revision": card["revision"], "title": card["title"],
            "status": status, "total": len(rows), "offset": offset,
            "sections": rows[offset:offset + limit]}


def compare(db, case_id, current_context, revision=None, run_id=None):
    """Compare explicit fields only. No unit conversion or engineering verdict."""
    card, status, issues = lookup(db, case_id, revision, "case")
    runs = card.get("runs")
    if not isinstance(runs, list) or not runs:
        raise ValueError("案例没有可对照的运行记录")
    matches = [r for r in runs if isinstance(r, dict) and (run_id is None or r.get("id") == run_id)]
    if len(matches) != 1:
        raise ValueError("请用 run_id 指定唯一的运行记录")
    run = matches[0]
    model = card.get("model") if isinstance(card.get("model"), dict) else {}
    fields = ("solver", "analysis", "supports", "load_points", "force_z_N", "torque_Nm",
              "measurement", "lever_arm_mm", "units", "joints", "mesh_target_mm")
    if not current_context or set(current_context) - set(fields):
        raise ValueError("请提供以下字段中的一项或多项 " + ", ".join(fields))
    result = {"id": case_id, "revision": card["revision"], "run_id": run.get("id"),
              "status": status, "issues": issues, "equal": [], "different": {}, "missing": [],
              "note": "仅按原字段值比较。未换算单位，未判定工况等效或工程合格。"}
    for field in fields:
        previous = run.get(field, model.get(field))
        current = current_context.get(field)
        if any(v in (None, "", [], {}) or isinstance(v, bool) for v in (previous, current)):
            result["missing"].append(field)
        elif previous == current:
            result["equal"].append(field)
        else:
            result["different"][field] = {"case": previous, "current": current}
    return result
