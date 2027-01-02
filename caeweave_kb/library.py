"""Portable JSON cards. Files stay in their registered source directories."""
from __future__ import annotations

import hashlib
import json
import os
import re
from pathlib import Path, PureWindowsPath
from typing import Iterator

FOLDERS = {
    "01-Books": "reference", "02-Standards": "standard", "03-Manuals": "manual",
    "04-Papers": "paper", "05-Cases": "case", "06-Models": "model",
    "07-Experience": "experience", "08-Materials": "material",
}
KINDS = tuple(FOLDERS.values())
TEXT = {".md", ".txt", ".rst", ".csv", ".json"}
DOCUMENTS = TEXT | {".pdf", ".epub", ".doc", ".docx", ".ppt", ".pptx", ".xls", ".xlsx", ".html"}
MODELS = {".nas", ".bdf", ".fem", ".inp", ".k", ".key", ".ansa", ".cdb", ".rad",
          ".step", ".stp", ".igs", ".iges", ".x_t", ".op2", ".h3d", ".odb"}
CONFIG = "library.json"
IDENTIFIER = re.compile(r"[\w-][\w.-]{0,99}")


def read_json(path: Path) -> dict:
    try:
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    if not isinstance(obj, dict):
        raise ValueError(f"{path} 需要 JSON 对象")
    return obj


def write_new(path: Path, obj: dict) -> None:
    data = json.dumps(obj, ensure_ascii=False, indent=2, allow_nan=False) + "\n"
    with path.open("x", encoding="utf-8") as stream:
        stream.write(data)


def fingerprint(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def references(card: dict) -> Iterator[dict]:
    """The first file is the primary source. Never follow arbitrary nested paths."""
    for key in ("entry", "source"):
        if key in card:
            yield card[key]
    sources = card.get("sources", {})
    if not isinstance(sources, dict):
        raise ValueError("sources 需要具名来源对象")
    yield from sources.values()
    for key in ("includes", "related_files"):
        files = card.get(key, [])
        if not isinstance(files, list):
            raise ValueError(f"{key} 需要数组")
        yield from files


def validate(card: dict) -> None:
    ident = card.get("id")
    if not isinstance(ident, str) or not IDENTIFIER.fullmatch(ident) or ident.endswith("."):
        raise ValueError("id 只允许文字、数字、连字符、下划线和内部句点，最多 100 字符")
    if type(card.get("revision")) is not int or not 1 <= card["revision"] <= 2147483647:
        raise ValueError("revision 需要正整数（不超过 2147483647）")
    if card.get("kind") not in KINDS:
        raise ValueError(f"未知 kind，支持 {', '.join(KINDS)}")
    for key in ("title", "scope"):
        if not isinstance(card.get(key), str) or not card[key].strip():
            raise ValueError(f"{key} 不能为空")
    tags = card.get("keywords", [])
    if not isinstance(tags, list) or not all(isinstance(t, str) and t.strip() for t in tags):
        raise ValueError("keywords 需要非空字符串组成的数组")
    if card["kind"] == "model" and "entry" not in card:
        raise ValueError("模型卡需要 entry")
    for flag in ("external_sharing", "mcp_catalog"):
        if flag in card and type(card[flag]) is not bool:
            raise ValueError(f"{flag} 需要布尔值")
    if card.get("mcp_text", "off") not in ("off", "locations", "excerpts"):
        raise ValueError("mcp_text 必须是 off、locations 或 excerpts")
    for ref in references(card):
        if not isinstance(ref, dict) or not all(isinstance(ref.get(k), str) and ref[k].strip()
                                               for k in ("root", "path")):
            raise ValueError("文件引用需要 root 和 path")
        sha = ref.get("sha256")
        if sha is not None and (not isinstance(sha, str) or not re.fullmatch("[0-9a-fA-F]{64}", sha)):
            raise ValueError(f"{ref['path']} 的 sha256 格式错误")


def initialize(root: Path, repo: Path | None = None) -> None:
    root.mkdir(parents=True, exist_ok=True)
    config = root / CONFIG
    if not config.exists():
        if any(root.iterdir()):
            raise ValueError("请选择空目录初始化，已有外部资料可通过 library.json 映射")
        roots = {}
        if repo:
            if not repo.is_dir():
                raise ValueError(f"仓库目录不存在 {repo}")
            roots["repo"] = str(repo.resolve())
        write_new(config, {"format": 1, "roots": roots})
    lib = Library(root)
    if repo and lib.roots.get("repo") != repo.resolve():
        raise ValueError("已初始化，修改 repo 映射请编辑 library.json")
    for folder in (*FOLDERS, "records", "indexes"):
        lib.local(folder).mkdir(exist_ok=True)
    ignore = root / ".gitignore"
    if not ignore.exists():
        with ignore.open("x", encoding="utf-8") as stream:
            stream.write("*\n")


class Library:
    def __init__(self, root: Path):
        self.root = root.resolve()
        config = self.local(CONFIG)
        if not config.is_file():
            raise ValueError(f"请先运行 init 初始化知识库 {self.root}")
        obj = read_json(config)
        if obj.get("format") != 1 or not isinstance(obj.get("roots"), dict):
            raise ValueError(f"{config} 格式或版本不受支持")
        self.roots = {"personal": self.root}
        for name, path in obj["roots"].items():
            if (not IDENTIFIER.fullmatch(name) or name == "personal"
                    or not isinstance(path, str) or not path.strip()):
                raise ValueError(f"{config} 无效目录映射 {name}")
            self.roots[name] = (self.root / Path(path).expanduser()).resolve()
        self.records = self.local("records")
        self.database = self.local("indexes/knowledge.sqlite3")

    def local(self, name: str) -> Path:
        path = self.root / name
        if path.resolve() != path:
            raise ValueError(f"知识库目录或配置不支持链接 {path}")
        return path

    def resolve(self, ref: dict) -> Path:
        name, rel = ref["root"], ref["path"]
        if name not in self.roots:
            raise ValueError(f"未配置的目录 {name}，请检查 {CONFIG}")
        base = self.roots[name]
        win = PureWindowsPath(rel)
        if win.anchor or ".." in win.parts or ":" in rel:
            raise ValueError(f"来源需要目录内的相对路径 {rel}")
        path = (base / rel.replace("\\", "/")).resolve()
        if not path.is_relative_to(base):
            raise ValueError(f"来源越出目录 {rel}")
        return path

    def locate(self, path: Path) -> dict:
        path = path.expanduser().resolve()
        for name, base in self.roots.items():
            if path.is_relative_to(base):
                ref = {"root": name, "path": path.relative_to(base).as_posix()}
                if self.resolve(ref) == path:
                    return ref
        raise ValueError(f"{path} 在资料目录外，请先在 {CONFIG} 的 roots 登记所在目录")

    def create(self, kind: str, source: Path | None, *, ident: str | None = None,
               title: str | None = None, revision: int = 1, scope: str = "personal",
               keywords: list[str] | None = None, includes: list[Path] | None = None,
               **details: str | None) -> dict:
        if kind != "model" and includes:
            raise ValueError("仅模型卡可指定 --include")
        if not source and (not title or kind == "model"):
            raise ValueError("模型需要入口文件，无文件的笔记需要 --title")
        if source and not source.expanduser().is_file():
            raise ValueError(f"找不到文件 {source}")
        title = title or source.stem
        ref = self.locate(source) if source else None
        if not ident:
            key = f"{ref['root']}/{ref['path']}" if ref else title
            ident = kind + "-" + hashlib.sha256(key.encode()).hexdigest()[:12]
        card = dict(kind=kind, id=ident, revision=revision, scope=scope, title=title,
                    keywords=keywords or [], external_sharing=False)
        if kind == "model":
            card["units_confirmed"] = details.pop("units", None)
        card.update({key: value for key, value in details.items() if value})
        if ref:
            card["entry" if kind == "model" else "source"] = ref
        if kind == "model":
            card["includes"] = [self.locate(path) for path in includes or []]
            card["format"] = source.suffix.lower().lstrip(".")
        validate(card)
        return card

    def record_path(self, card: dict) -> Path:
        validate(card)
        path = self.records / f"{card['id']}.v{card['revision']}.json"
        if PureWindowsPath(path.name).is_reserved():
            raise ValueError(f"不支持的文件名 {path.name}")
        return path

    def cards(self):
        if not self.records.is_dir():
            raise ValueError(f"缺少卡片目录 {self.records}，请检查资料库")
        seen = set()
        for path in sorted(self.records.glob("*.json")):
            if path.resolve() != path:
                raise ValueError(f"卡片不支持链接 {path}")
            card = read_json(path)
            try:
                validate(card)
                key = card["id"], card["revision"]
                if key in seen:
                    raise ValueError(f"重复的 id 和 revision {key}")
                seen.add(key)
                for ref in references(card):
                    self.resolve(ref)
            except ValueError as exc:
                raise ValueError(f"{path}: {exc}") from exc
            yield path, card

    def discover(self, registered: set[Path]):
        """Only scan the eight dedicated folders. Never traverse external roots."""
        for folder, kind in FOLDERS.items():
            start = self.local(folder)
            for current, dirs, files in os.walk(start):
                base = Path(current)
                dirs[:] = sorted(d for d in dirs if not d.startswith(".")
                                 and (base / d).resolve() == base / d)
                for name in sorted(files):
                    path = base / name
                    if (name.startswith((".", "~$")) or path.resolve() != path
                            or path in registered or not path.is_file()):
                        continue
                    ext = path.suffix.lower()
                    if ext in MODELS:
                        yield self.create("model", path)
                    elif ext in DOCUMENTS and kind != "model":
                        yield self.create(kind, path)
