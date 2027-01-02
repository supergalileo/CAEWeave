"""Build a disposable SQLite index from cards and approved text sources."""
from __future__ import annotations

import hashlib
import io
import json
import os
import re
import sqlite3
import tempfile
import time
import unicodedata
from contextlib import closing
from pathlib import Path

from . import passages
from .library import TEXT, Library, fingerprint, references, write_new

SCHEMA = """
CREATE TABLE cards(
    id TEXT, revision INTEGER, kind TEXT, scope TEXT, title TEXT,
    record TEXT, data TEXT, status TEXT, issues TEXT,
    UNIQUE(id, revision)
);
CREATE VIRTUAL TABLE documents USING fts5(
    title, tags, details, body, origin UNINDEXED, card_row UNINDEXED
);
""" + passages.SCHEMA
MAX_TEXT = 8 * 1024 * 1024
HAN = re.compile(r"[\u3400-\u9fff\uf900-\ufaff\U00020000-\U000323af]")


def tokenize(text: str) -> str:
    # unicode61 keeps unspaced Chinese in a single token. Index Han characters
    # separately, then use phrase matching so their order and adjacency matter.
    text = text.replace("\x01", " ").replace("\x02", " ")
    return HAN.sub(r" \g<0> ", unicodedata.normalize("NFC", text))


def match_query(query: str) -> str:
    terms = re.findall(r"[^\W_]+", unicodedata.normalize("NFC", query))
    if not terms or len(terms) > 32 or len(query) > 512:
        raise ValueError("请输入 1–32 个检索词，最多 512 字符")
    # Never pass user-provided operators, wildcards or field names to FTS.
    return " AND ".join('"' + tokenize(t) + '"' for t in terms)


def excerpt(value: str) -> str:
    value = re.sub(r" ?(" + HAN.pattern + r") ?", r"\1", value)
    return " ".join(value.split())[:260]


def source_excerpt(db, rowid: int, match: str) -> tuple[int, str] | None:
    """Return a source line from the indexed snapshot, even if the file moved."""
    marked = db.execute(
        "SELECT highlight(documents,3,char(1),char(2)) FROM documents "
        "WHERE rowid=? AND documents MATCH ?", (rowid, match)
    ).fetchone()[0]
    if "\x01" not in marked:
        return None
    # Prefer the line with both "ERROR" and the requested number to the
    # first occurrence of the word "ERROR" elsewhere in a troubleshooting table.
    best, result = 0, None
    for number, line in enumerate(io.StringIO(marked), 1):
        first = line.find("\x01")
        if first < 0:
            continue
        count = len(set(re.findall("\x01(.*?)\x02", line.casefold())))
        if count > best:
            best = count
            text = line[max(0, first - 72):first + 540]
            result = number, excerpt(text.replace("\x01", "").replace("\x02", ""))
            if best >= match.count('"') // 2:
                break
    return result


def describe(value):
    if isinstance(value, dict):
        for key, item in value.items():
            if item is not None and key not in ("sha256", "external_sharing"):
                yield key
                yield from describe(item)
    elif isinstance(value, list):
        for item in value:
            yield from describe(item)
    elif value is not None:
        yield str(value)


def inspect_files(lib: Library, card: dict, *, pin: bool):
    """Pin only new cards. Preserve old evidence if a file has been replaced."""
    issues, bodies = [], []
    state = "ok"
    origin = None
    for ref in references(card):
        path = lib.resolve(ref)
        label = f"{ref['root']}:{ref['path']}"
        origin = origin or label
        if not path.is_file():
            state = "missing"
            issues.append(f"文件缺失 {label}")
            continue
        size = path.stat().st_size
        text_file = card["kind"] != "model" and path.suffix.lower() in TEXT
        data = path.read_bytes() if text_file and size <= MAX_TEXT else None
        sha = hashlib.sha256(data).hexdigest() if data is not None else fingerprint(path)
        if pin and not ref.get("sha256"):
            ref.update(sha256=sha, size_bytes=size)
        if not ref.get("sha256"):
            if state == "ok":
                state = "unverified"
            issues.append(f"未固定文件指纹 {label}")
        elif sha != ref["sha256"].lower():
            if state != "missing":
                state = "changed"
            issues.append(f"文件已变化，未索引新正文 {label}")
            continue
        if data is not None:
            try:
                bodies.append((label, data.decode("utf-8-sig")))
            except UnicodeError:
                issues.append(f"非 UTF-8 文本，仅索引卡片 {label}")
        elif text_file:
            issues.append(f"文本超过 8 MiB，仅索引卡片 {label}")
    return state, issues, bodies or [(origin, "")]


def insert(db: sqlite3.Connection, lib: Library, path: Path, card: dict, *, pin: bool,
           previously_indexed=False):
    status, issues, bodies = inspect_files(lib, card, pin=pin)
    row = insert_card(db, card, path.relative_to(lib.root).as_posix(), status, issues)
    for origin, body in bodies:
        insert_text(db, row, card, origin, body)
    if status in ("ok", "unverified"):
        passages.add(db, lib, card, row, issues, previously_indexed=previously_indexed)
        db.execute("UPDATE cards SET issues=? WHERE rowid=?", (json.dumps(issues), row))
    return issues


def insert_card(db, card, record, status, issues):
    row = db.execute(
        "INSERT INTO cards VALUES (?,?,?,?,?,?,?,?,?)",
        (card["id"], card["revision"], card["kind"], card["scope"], card["title"],
         record, json.dumps(card, ensure_ascii=False),
         status, json.dumps(issues, ensure_ascii=False)),
    ).lastrowid
    return row


def insert_text(db, row, card, origin, body):
    tags = " ".join(card.get("keywords", []))
    details = {k: v for k, v in card.items() if k not in ("title", "keywords", "scope", "revision")}
    fields = (tokenize(card["title"]), tokenize(tags), tokenize(" ".join(describe(details))))
    db.execute("INSERT INTO documents VALUES (?,?,?,?,?,?)",
               (*fields, tokenize(body), origin, row))


def publish(scratch: Path, target: Path):
    """Windows readers may prevent renames even when SQLite allows a write."""
    try:
        os.replace(scratch, target)
    except PermissionError as exc:
        if (getattr(exc, "winerror", None) not in (5, 32) or not target.is_file()
                or target.is_symlink() or target.stat().st_nlink != 1):
            raise
        # SQLite's online backup commits the entire new snapshot in one write
        # transaction. Abort if a long-running reader prevents that commit.
        deadline = time.monotonic() + 10

        def check(status, remaining, total):
            if status in (sqlite3.SQLITE_BUSY, sqlite3.SQLITE_LOCKED) and time.monotonic() > deadline:
                raise PermissionError("知识库索引正被占用，请稍后重试") from None

        with closing(sqlite3.connect(scratch.as_uri() + "?mode=ro", uri=True)) as src, \
                closing(sqlite3.connect(target.as_uri() + "?mode=rw", uri=True, timeout=1)) as dest:
            src.backup(dest, progress=check)


def rebuild(lib: Library, discover: bool = True) -> dict:
    """Publish only a complete database. The old one survives bad JSON or I/O."""
    cards = list(lib.cards())
    registered = {lib.resolve(ref) for _, card in cards for ref in references(card)}
    new = list(lib.discover(registered)) if discover else []
    warnings = []
    protected = set()
    if lib.database.is_file():
        try:
            with closing(reader(lib)) as previous:
                protected = {(r["id"], r["revision"]) for r in passages.reports(previous)
                             if r["state"] == "indexed"}
        except sqlite3.DatabaseError as exc:
            # A disposable index must be recoverable from the original cards.
            # File locks and I/O errors still abort publication.
            if getattr(exc, "sqlite_errorname", "") not in {"SQLITE_CORRUPT", "SQLITE_NOTADB"} and (
                "file is not a database" not in str(exc) and "database disk image is malformed" not in str(exc)
            ):
                raise
            warnings.append("原索引损坏，已从卡片和原件重新生成")
    lib.database.parent.mkdir(exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=lib.database.parent, delete=False) as temp:
        scratch = Path(temp.name)
    try:
        with closing(sqlite3.connect(scratch)) as db:
            db.executescript(SCHEMA)
            for path, card in cards:
                warnings.extend(insert(db, lib, path, card, pin=False,
                                       previously_indexed=(card["id"], card["revision"]) in protected))
            for card in new:
                path = lib.record_path(card)
                warnings.extend(insert(db, lib, path, card, pin=True))
            db.commit()
        for card in new:
            write_new(lib.record_path(card), card)
        publish(scratch, lib.database)
    finally:
        scratch.unlink(missing_ok=True)
    return {"indexed": len(cards) + len(new), "created": len(new), "warnings": warnings}


def add(lib: Library, card: dict) -> dict:
    """Incremental registration avoids rereading every existing large model."""
    path = lib.record_path(card)
    for _, other in lib.cards():
        if (card["id"], card["revision"]) == (other["id"], other["revision"]):
            raise ValueError(f"卡片 {card['id']} v{card['revision']} 已存在，请指定新版本")
    if not lib.database.is_file():
        rebuild(lib, discover=False)
    with closing(sqlite3.connect(lib.database)) as db:
        db.executescript(passages.SCHEMA)
        issues = insert(db, lib, path, card, pin=True)
        write_new(path, card)
        db.commit()
    return {"id": card["id"], "revision": card["revision"], "record": str(path),
            "warnings": issues}


def reader(lib: Library) -> sqlite3.Connection:
    if not lib.database.is_file():
        raise ValueError("请先运行 index 构建索引")
    db = sqlite3.connect(lib.database.as_uri() + "?mode=ro", uri=True)
    db.row_factory = sqlite3.Row
    return db


def get(lib: Library, ident: str, revision: int | None = None) -> dict:
    with closing(reader(lib)) as db:
        row = db.execute(
            "SELECT rowid,* FROM cards WHERE id=? AND (? IS NULL OR revision=?) "
            "ORDER BY revision DESC LIMIT 1", (ident, revision, revision)
        ).fetchone()
        if not row:
            raise ValueError(f"找不到卡片 {ident} 的指定版本")
        card = passages.with_outline(db, row["rowid"], json.loads(row["data"]))
    return {"card": card, "record": str(lib.root / row["record"]),
            "status": row["status"], "issues": json.loads(row["issues"])}


def search(lib: Library, query: str | None = None, **filters) -> list[dict]:
    with closing(reader(lib)) as db:
        return search_rows(db, query, **filters)


def search_rows(db: sqlite3.Connection, query: str | None = None, *, kind: str | None = None,
                scope: str | None = None, all_revisions: bool = False, limit: int = 20) -> list[dict]:
    if not 1 <= limit <= 1000:
        raise ValueError("limit 需要在 1 和 1000 之间")
    conditions, params = [], []
    if not all_revisions:
        conditions.append("c.revision=(SELECT max(revision) FROM cards WHERE id=c.id)")
    for name, value in (("kind", kind), ("scope", scope)):
        if value is not None:
            conditions.append(f"c.{name}=?")
            params.append(value)
    source = "cards c"
    extra = "NULL AS origin, '' AS snippet, NULL AS doc"
    order = "c.id, c.revision DESC"
    if query is not None:
        conditions.append("documents MATCH ?")
        match = match_query(query)
        params.append(match)
        source += " JOIN documents ON documents.card_row=c.rowid"
        extra = "origin, snippet(documents,-1,'','',' … ',36) AS snippet, documents.rowid AS doc"
        order = "bm25(documents,8,5,2,1), " + order
    where = " WHERE " + " AND ".join(conditions) if conditions else ""
    sql = ("SELECT c.id,c.revision,c.title,c.kind,c.scope,c.record,c.status,c.issues,"
           + extra + " FROM " + source + where + " ORDER BY " + order)
    seen, result = set(), []
    for row in db.execute(sql, params):
        key = row["id"], row["revision"]
        if key in seen:
            continue
        seen.add(key)
        item = dict(row)
        item["issues"] = json.loads(item["issues"])
        doc = item.pop("doc")
        passage = source_excerpt(db, doc, match) if query is not None and item["origin"] else None
        item["line"] = None
        if passage:
            item["line"], item["snippet"] = passage
        else:
            # A metadata-only match belongs to the card, not a random
            # attachment that happened to rank first for the same card.
            item["origin"] = None
            item["snippet"] = excerpt(item["snippet"])
        result.append(item)
        if len(result) == limit:
            break
    return passages.merge(db, result, query, limit, kind=kind, scope=scope, all_revisions=all_revisions)
