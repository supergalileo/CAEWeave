"""CAEWeave 个人工程知识库 V0.6，本机识别与检索。"""
from __future__ import annotations

import argparse
import json
import os
import sqlite3
import sys
from contextlib import closing
from pathlib import Path

from . import index, ocr, passages
from .catalog import headings
from .library import KINDS, Library, initialize, read_json


def parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False, argument_default=argparse.SUPPRESS)
    common.add_argument("--root", type=Path, help="资料库目录（默认 CAEWEAVE_KB_ROOT 或 ~/CAE-Knowledge）")
    common.add_argument("--json", action="store_true", help="输出 JSON")
    ap = argparse.ArgumentParser(prog="caeweave-kb", description=__doc__, parents=[common])
    commands = ap.add_subparsers(dest="command", required=True)

    def command(name, help_text):
        return commands.add_parser(name, help=help_text, description=help_text, parents=[common])

    init = command("init", "初始化独立资料库，保留原有卡片")
    init.add_argument("--repo", type=Path, help="登记 CAEWeave 仓库目录为 repo，不扫描仓库")
    rebuild = command("index", "登记分类目录中的新资料，校验指纹并重建全文索引")
    rebuild.add_argument("--cards-only", action="store_true", help="只索引已有卡片，不扫描分类目录")
    load = command("import-card", "导入 JSON 卡片，为没有指纹的本地来源记录 SHA-256")
    load.add_argument("path", type=Path)
    add = command("add", "登记单个文件或手工笔记，自动写卡并加入索引")
    add.add_argument("kind", choices=KINDS)
    add.add_argument("file", type=Path, nargs="?", help="原文件路径，使用当前工作目录解析")
    add.add_argument("--id", dest="ident", help="自定义稳定编号")
    add.add_argument("--revision", type=int, default=1, help="版本，默认 1")
    add.add_argument("--scope", default="personal", help="资料标签，默认 personal")
    add.add_argument("--title", help="默认使用文件名")
    add.add_argument("--summary", help="摘要或经验笔记")
    add.add_argument("--mcp-catalog", action="store_true", help="允许 MCP 检索书目和目录，不提供正文")
    add.add_argument("--mcp-text", choices=("off", "locations", "excerpts"), default="off",
                     help="同时开启目录授权。正文查询可返回位置或短摘录")
    add.add_argument("--tag", dest="keywords", action="append", help="关键词，可重复")
    add.add_argument("--solver", help="求解器及版本")
    add.add_argument("--analysis", help="分析类型")
    add.add_argument("--units", help="单位制，未提供时留空")
    add.add_argument("--include", dest="includes", action="append", type=Path, help="模型依赖文件，可重复")
    get = command("get", "读取完整卡片及来源状态")
    get.add_argument("id")
    get.add_argument("--revision", type=int, help="默认最新版本")
    sections = command("sections", "查已登记的目录和 PDF 页序")
    sections.add_argument("id")
    sections.add_argument("query", nargs="?", default="", help="章节关键词或编号")
    sections.add_argument("--revision", type=int, help="默认最新版本")
    coverage = command("coverage", "检查 PDF 文字覆盖率、扫描件和 DOCX 提取结果")
    coverage.add_argument("--id")
    coverage.add_argument("--scans", action="store_true")
    text = command("text", "搜索 PDF 页或 DOCX 段落、表格行")
    text.add_argument("query")
    text.add_argument("--id")
    text.add_argument("--kind", choices=KINDS)
    text.add_argument("--revision", type=int)
    text.add_argument("--limit", type=int, default=10)
    text.add_argument("--offset", type=int, default=0)
    text.add_argument("--semantic", action="store_true")
    models = command("ocr-models", "检查本机模型，仅指定 --install 时安装")
    models.add_argument("--install", choices=(*ocr.CANDIDATES, "latex"), action="append", default=[])
    models.add_argument("--from-dir", type=Path, help="从本地目录安装，不下载模型")
    bench = command("ocr-test", "在材料手册原图上比较本机识别模型")
    bench.add_argument("id", help="已登记的材料手册编号")
    bench.add_argument("--model", choices=ocr.CANDIDATES, action="append")
    detail = command("ocr-detail", "提取公式、识别扫描表格、交叉复核低置信度行")
    detail.add_argument("id", help="已导出本地阅读副本的 PDF 编号")
    for name, help_text in (("ocr-export", "按章节导出 PDF，识别无文字层的图片页并重建正文索引"),
                            ("ocr-scans", "仅对已登记且尚未处理的扫描版书籍批量识别")):
        pdf = command(name, help_text)
        if name == "ocr-export":
            pdf.add_argument("id")
        pdf.add_argument("--model", choices=ocr.CANDIDATES, default="v6-small")
        pdf.add_argument("--jobs", type=int, default=4, choices=range(1, 9))
    build = command("materials-build", "单独提取材料手册图片表格，生成本机查询页与数据库")
    build.add_argument("id", help="手册卡片编号")
    build.add_argument("--jobs", type=int, default=4)
    grade = command("material", "按牌号查各套材料参数及来源表格")
    grade.add_argument("grade")
    grade.add_argument("--prefix", action="store_true", help="也查以此牌号开头的材料")
    grade.add_argument("--model", default="", help="筛选表题或本构模型")
    grade.add_argument("--table", default="", help="只查指定表号")
    grade.add_argument("--limit", type=int, default=20)
    grade.add_argument("--offset", type=int, default=0)
    for name, desc in (("list", "列出索引中的卡片"), ("search", "检索中文、英文和工程编号")):
        query = command(name, desc)
        if name == "search":
            query.add_argument("query", help="空格分隔多个关键词，同时满足")
        query.add_argument("--kind", choices=KINDS)
        query.add_argument("--scope", help="按资料标签筛选")
        query.add_argument("--all-revisions", action="store_true", help="包含历史版本")
        query.add_argument("--limit", type=int, default=20, help="最多返回条数，默认 20")
    return ap


def run(args):
    root = getattr(args, "root", Path(os.getenv("CAEWEAVE_KB_ROOT") or "~/CAE-Knowledge"))
    root = root.expanduser().resolve()
    if args.command == "init":
        initialize(root, args.repo)
        lib = Library(root)
        if not lib.database.exists():
            index.rebuild(lib, discover=False)
        return {"root": str(root), "database": str(lib.database)}
    lib = Library(root)
    if args.command.startswith("ocr-"):
        from . import ocr_bench, ocr_export
        try:
            if args.command == "ocr-models":
                return ocr.models(lib, args.install, args.from_dir)
            if args.command == "ocr-test":
                return ocr_bench.evaluate(lib, args.id, args.model or ocr.CANDIDATES)
            if args.command == "ocr-detail":
                from . import details
                return details.run(lib, args.id)
            return ocr_export.run(lib, getattr(args, "id", None), args.model, args.jobs)
        except ImportError as exc:
            raise ValueError("请先安装项目的 materials 可选依赖") from exc
    if args.command in {"materials-build", "material"}:
        from . import materials
        if args.command == "materials-build":
            try:
                return materials.build(lib, args.id, args.jobs)
            except ImportError as exc:
                raise ValueError("请先安装项目的 materials 可选依赖") from exc
        return materials.query(lib, args.grade, model=args.model, table=args.table,
                               prefix=args.prefix, limit=args.limit, offset=args.offset)
    if args.command == "index":
        return index.rebuild(lib, discover=not args.cards_only)
    if args.command == "import-card":
        return index.add(lib, read_json(args.path))
    if args.command == "add":
        card = lib.create(args.kind, args.file, ident=args.ident, revision=args.revision,
                          title=args.title, scope=args.scope, keywords=args.keywords,
                          includes=args.includes, summary=args.summary, solver=args.solver,
                          analysis=args.analysis, units=args.units)
        if args.mcp_catalog or args.mcp_text != "off":
            card["mcp_catalog"] = True
            card["mcp_text"] = args.mcp_text
        return index.add(lib, card)
    if args.command == "coverage":
        with closing(index.reader(lib)) as db:
            records = passages.reports(db, args.id)
            return {"files": [r for r in records if not args.scans or r["state"] == "scan" or r.get("source_scan")]}
    if args.command == "text":
        with closing(index.reader(lib)) as db:
            return passages.find(db, args.query, ident=args.id, kind=args.kind,
                                 limit=args.limit, offset=args.offset, revision=args.revision,
                                 semantic=args.semantic)
    if args.command == "get":
        return index.get(lib, args.id, args.revision)
    if args.command == "sections":
        result = index.get(lib, args.id, args.revision)
        card = result["card"]
        return {"id": card["id"], "title": card["title"], "revision": card["revision"],
                "status": result["status"], "sections": headings(card, args.query)}
    return index.search(lib, getattr(args, "query", None), kind=args.kind, scope=args.scope,
                        all_revisions=args.all_revisions, limit=args.limit)


def display(result) -> None:
    if isinstance(result, dict) and "detail" in result:
        s = result["stats"]
        print(f"公式候选 {s['equations']} 处 · 扫描表格 {s['scanned_grids']} 幅 · "
              f"已有表格 {s['existing_grids']} 幅 · 交叉复核 {s['lines']} 行")
        print(result["detail"])
        return
    if isinstance(result, dict) and "models" in result:
        for model, ok in result["models"].items():
            print(model, "已安装且指纹匹配" if ok else "未安装或指纹不符")
        return
    if isinstance(result, dict) and "approved" in result:
        print("通过测试的模型", "、".join(result["approved"]) or "无，扫描书批处理暂停")
        print(result["path"])
        return
    if isinstance(result, dict) and "books" in result:
        print(f"已导出 {len(result['books'])} 份 PDF")
        if result.get("shelf"):
            print(result["shelf"])
        for book in result["books"]:
            print(f"{book['id']} · 共 {book['pages']} 页 · OCR {book['ocr']} 页 · 需复核 {book['review']} 页")
            print(book["path"])
            print(book["markdown"])
        for warning in result.get("warnings", []):
            print("!", warning)
        return
    if isinstance(result, dict) and "materials" in result:
        if not result["materials"]:
            print("未找到牌号。可用 --prefix 搜索同系列材料。")
            return
        print(result["note"])
        for g in result["materials"]:
            pages = str(g["page"]) if g["page"] == g["end"] else f"{g['page']}–{g['end']}"
            print(f"{g['grade']} · {g['chapter']} · PDF 第 {pages} 页")
        print(f"共 {result['total']} 张表，当前显示 {result['returned']} 张")
        for t in result["results"]:
            print(f"\n{t['grade']} · 表 {t['table']}  {t['title']}")
            for part in t["parts"]:
                print(f"PDF 第 {part['page']} 页")
                for row in part["rows"]:
                    print("  " + " | ".join((c[0] + (" [待核]" if c[1] in ("uncertain", "conflict", "unresolved") else ""))
                                            for c in row))
        return
    if isinstance(result, dict) and "grades" in result:
        print(f"材料条目 {result['grades']}，表格 {result['tables']}，查询页 {result['path']}")
        return
    if isinstance(result, list):
        if not result:
            print("没有匹配的卡片")
        for item in result:
            print(f"[{item['kind']}] {item['title']}  {item['id']} v{item['revision']}"
                  f"  ({item['scope']}, {item['status']})")
            if item["snippet"] and item["snippet"] != item["title"]:
                print("  " + item["snippet"])
            location = item.get("record", "")
            if item.get("origin"):
                location = item["origin"] + " · " + item.get("location", f"行 {item.get('line')}")
            print("  " + location)
            for issue in item.get("issues", []):
                print("  ! " + issue)
    elif "files" in result:
        for item in result["files"]:
            if "pages" in item:
                size = f"{item['text_pages']}/{item['pages']} 页"
                if item.get("ocr_model"):
                    size += f" · OCR 可检索 {len(item['ocr_pages'])} 页，未读出 {len(item['ocr_empty_pages'])} 页"
            elif "paragraphs" in item:
                size = f"{item['indexed_paragraphs']} 段，{item['rows']} 个表格行"
            else:
                size = ""
            print(f"[{item['state']}] {item['title']}  {size}  {item.get('reason','')}")
        print(f"共 {len(result['files'])} 份")
    elif "sections" in result:
        print(f"{result['title']}  v{result['revision']}  ({result['status']})")
        if not result["sections"]:
            print("没有匹配的章节")
        for item in result["sections"]:
            pages = ", ".join(map(str, item.get("pdf_pages_1_based", [])))
            print(f"  {item['chapter']}" + (f"  · PDF 第 {pages} 页" if pages else ""))
    elif "indexed" in result:
        print(f"共索引 {result['indexed']} 张卡片，本次新建 {result['created']} 张")
    elif "root" in result:
        print(f"资料库已就绪 {result['root']}\n将资料放入分类目录后运行 index。")
    elif "card" in result:
        print(json.dumps(result, ensure_ascii=False, indent=2))
    else:
        print(f"已登记 {result['id']} v{result['revision']}  {result['record']}")
    if isinstance(result, dict):
        for warning in result.get("warnings", []):
            print("! " + warning)


def main(argv=None) -> int:
    if sys.platform == "win32":
        for stream in (sys.stdout, sys.stderr):
            if not stream.isatty() and hasattr(stream, "reconfigure"):
                stream.reconfigure(encoding="utf-8")
    args = parser().parse_args(argv)
    as_json = getattr(args, "json", False)
    try:
        result = run(args)
    except (ValueError, OSError, sqlite3.Error) as exc:
        message = str(exc)
        if "no such module: fts5" in message.lower():
            message = "当前 Python 的 SQLite 缺少 FTS5，请使用启用 FTS5 的版本"
        print(json.dumps({"error": message}, ensure_ascii=False) if as_json else f"错误 {message}",
              file=sys.stderr)
        return 2
    if as_json:
        print(json.dumps(result, ensure_ascii=False))
    else:
        display(result)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
