"""Offline tests for biw-stiffness-report (no ANSA, no OptiStruct, no network).

The report layer owns no physics and does no arithmetic at render time. What is
pinned here is the part that rots silently:

  * 缺表必须标 not_provided，不能被 0 顶上 —— 「未提供」和「结果为 0」是两件事；
  * 门禁的「同家族取 mtime 最新」—— 否则已修好的项会被历史失败永久染红；
  * G1 的 pct10 / eff 口径必须与 biw-thickness-sensitivity/make_report.py 逐位一致，
    同一个数在两份报告里算出两个值，比没有报告更糟；
  * 渲染层必须转义用户数据，且不得把空值打印成 0。

    python skills/biw-stiffness-report/tests/test_report.py
"""
from __future__ import annotations

import importlib.util
import json
import os
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SKILL = Path(__file__).resolve().parents[1]
TOTAL, FAIL = [0], []


def check(name, cond, detail=""):
    TOTAL[0] += 1
    if cond:
        print("ok   %s" % name)
    else:
        FAIL.append(name)
        print("FAIL %s  %s" % (name, detail))


def load(name, path):
    spec = importlib.util.spec_from_file_location(name, path)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


CC = load("collect_context", SKILL / "scripts" / "collect_context.py")
BH = load("build_html", SKILL / "scripts" / "build_html.py")

HEAD_CLS = "序号,原索引,文件名,件号,中文名称,来源类别,分类,文件夹,判定依据,网格,链接"
HEAD_SPOT = "序号,X,Y,Z,直径mm,来源文件,Body序号,名称"
HEAD_LINE = "序号,中心X,中心Y,中心Z,长度mm,最小边mm,来源文件,Body序号,名称"


def w(p, text):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def make_run(d, with_adhesive=True, materials_todo=False, links=True):
    """造一个最小的 run 目录：2 钣金 + 1 紧固件 + 2 焊点 + 1 焊缝 (+1 胶粘)。"""
    link = "link" if links else ""
    w(d / "00_分类表.csv",
      HEAD_CLS + "\n"
      "1,O1,a.CATPart,A001,前地板,原有,sheet,01_钣金件,x,5mm,%s\n"
      "2,O2,b.CATPart,A002,侧围,原有,sheet,01_钣金件,x,5mm,%s\n"
      "3,O3,c.CATPart,A003,法兰螺母,原有,hardware,02_紧固件,标准件,n/a,%s\n"
      % (link, link, link))
    w(d / "03_焊点" / "焊点清单.csv",
      HEAD_SPOT + "\n1,1,2,3,8.0,R1,1,s1\n2,4,5,6,6.0,R1,2,s2\n")
    w(d / "04_焊缝" / "焊缝清单.csv",
      HEAD_LINE + "\n1,10,0,100,120.5,1.8,R3,1,w1\n")
    if with_adhesive:
        w(d / "05_胶粘" / "胶粘清单.csv",
          HEAD_LINE + "\n1,20,0,200,300.0,1.5,R1,1,a1\n")
    src = "TODO-UNVERIFIED#00_分类表.csv" if materials_todo else "材料表 p12"
    w(d / "materials.json", json.dumps({
        "_meta": {"units": "mm-t-MPa", "counts": {"entries": 2}},
        "by_part_code": {"A001": {"source": src, "E": 210000.0},
                         "A002": {"source": src, "E": 210000.0}},
    }, ensure_ascii=False))
    return d


def test_empty_dir():
    with tempfile.TemporaryDirectory() as t:
        ctx = CC.collect(t)
        check("空目录不崩", ctx["schema"] == CC.SCHEMA)
        check("空目录前处理标 not_provided",
              ctx["preprocess"]["status"] == "not_provided")
        check("空目录门禁 WARNING 而非 PASS",
              ctx["gate_status"] == "WARNING", ctx["gate_status"])
        check("空目录有 no_data 门禁",
              any(g["id"] == "no_data" for g in ctx["gates"]))
        check("空目录 findings 说明缺产物",
              any("尚未提供" in f for f in ctx["findings"]), ctx["findings"])
        cards = ctx["kpi"]
        check("KPI 空值 status=not_provided",
              all(c["status"] == "not_provided" for c in cards))
        check("KPI 空值 value 为 None 而非 0",
              all(c["value"] is None for c in cards))


def test_full_preprocess():
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t))
        ctx = CC.collect(str(d))
        pre = ctx["preprocess"]
        c = pre["classification"]
        check("分类表总数 3", c["total"] == 3, c)
        check("分类 sheet=2 hardware=1", c["by_class"] == {"sheet": 2, "hardware": 1}, c["by_class"])
        check("链接齐全时 unlinked=0", c["unlinked"] == 0, c)
        check("焊点 2 条", pre["connections"]["spot"]["total"] == 2)
        check("焊点直径中位数 7.0",
              abs(pre["connections"]["spot"]["diameter"]["median"] - 7.0) < 1e-9)
        check("焊缝 1 条", pre["connections"]["seam"]["total"] == 1)
        check("胶粘 1 条", pre["connections"]["adhesive"]["total"] == 1)
        check("材料 2 条", pre["materials"]["entries"] == 2)


def test_missing_table():
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t), with_adhesive=False)
        ctx = CC.collect(str(d))
        check("缺胶粘表标 not_provided",
              ctx["preprocess"]["connections"]["adhesive"]["status"] == "not_provided")
        check("缺胶粘表不影响焊点",
              ctx["preprocess"]["connections"]["spot"]["status"] == "ok")
        check("缺胶粘表不报 FAIL", ctx["gate_status"] != "FAIL")


def test_unlinked_warns():
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t), links=False)
        ctx = CC.collect(str(d))
        g = [x for x in ctx["gates"] if x["id"] == "classification_links"][0]
        check("未链源文件报 WARNING", g["status"] == "WARNING", g)


def test_materials_todo_warns():
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t), materials_todo=True)
        ctx = CC.collect(str(d))
        g = [x for x in ctx["gates"] if x["id"] == "materials_verified"][0]
        check("材料 TODO 报 WARNING", g["status"] == "WARNING", g)
        check("材料 detail 带分子分母", "2 / 2" in g["detail"], g["detail"])


def test_verify_family_latest():
    """旧版自证说 False、新版说 True —— 必须采信新版，否则已修好的项永远红着。"""
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t))
        logs = d / "08_日志"
        old = logs / "_x_verify.json"
        new = logs / "_x_verify_forced.json"
        w(old, json.dumps({"gates": {"thickness_not_collapsed": False}}))
        w(new, json.dumps({"gates": {"thickness_not_collapsed": True,
                                     "no_free_grid": True}}))
        os.utime(old, (1000000, 1000000))
        ctx = CC.collect(str(d))
        gs = {g["label"]: g for g in ctx["gates"] if g["id"].startswith("verify:")}
        check("旧版 verify 被忽略",
              not any(g["status"] == "FAIL" and "thickness" in g["label"]
                      for g in ctx["gates"]), ctx["gates"])
        check("采信强制后的新版",
              gs.get("回读自证 · thickness_not_collapsed", {}).get("status") == "PASS")
        check("被取代版本记入 trace",
              any("_x_verify.json" in x["path"] for x in ctx["grading_trace"]["verify_superseded"]),
              ctx["grading_trace"]["verify_superseded"])
        check("新版的 no_free_grid 也在", "回读自证 · no_free_grid" in gs)


def test_failed_artifacts():
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t))
        w(d / "07_网格" / "_failed" / "A001.nas", "GRID\n")
        ctx = CC.collect(str(d))
        g = [x for x in ctx["gates"] if x["id"] == "failed_artifacts"][0]
        check("隔离件报 FAIL", g["status"] == "FAIL", g)
        check("隔离件触发总判定 FAIL", ctx["gate_status"] == "FAIL", ctx["gate_status"])


def test_g1_numbers():
    """pct10 / eff 必须与 make_report.py 的公式逐位一致。"""
    with tempfile.TemporaryDirectory() as t:
        g1 = Path(t) / "g1"
        w(g1 / "sens_rank.csv",
          "pid,t,dK_Nmdeg_per_mm,dM_kg_per_mm\n"
          "P1,1.5,300.0,1.5\n"
          "P2,1.0,-150.0,1.0\n")
        w(g1 / "sens_meta.json", json.dumps({"k0": 10000.0, "mass_kg": 400.0}))
        ctx = CC.collect(str(Path(t) / "run_none"), g1_dir=str(g1))
        b = ctx["g1"]
        check("G1 status ok", b["status"] == "ok", b)
        check("G1 排序按 |dK| 降序", b["top"][0]["pid"] == "P1", b["top"])
        r = b["top"][0]
        expect_pct = 300.0 * 0.1 * 1.5 / 10000.0 * 100.0
        check("pct10 与 make_report 同式",
              abs(r["pct10"] - expect_pct) < 1e-9, (r["pct10"], expect_pct))
        expect_eff = 300.0 / 10000.0 * 100.0 / 1.5
        check("eff 与 make_report 同式",
              abs(r["eff"] - expect_eff) < 1e-9, (r["eff"], expect_eff))
        check("负灵敏度计入 neg_count", b["agg"]["neg_count"] == 1, b["agg"])
        check("正灵敏度计入 pos_count", b["agg"]["pos_count"] == 1, b["agg"])
        check("零导数单列 zero_count", b["agg"].get("zero_count") == 0, b["agg"])
        check("top10 汇总 = 两条之和",
              abs(b["agg"]["top10_pct10"] - (expect_pct - 150.0 * 0.1 * 1.0 / 10000.0 * 100.0)) < 1e-9,
              b["agg"])


def test_g1_malformed():
    with tempfile.TemporaryDirectory() as t:
        g1 = Path(t) / "g1"
        w(g1 / "sens_rank.csv", "pid,t\nP1,1.0\n")
        ctx = CC.collect(str(Path(t) / "run_none"), g1_dir=str(g1))
        check("缺刚度列标 malformed", ctx["g1"]["status"] == "malformed", ctx["g1"])


def test_solver_only_scope():
    """只有 G0/G1/G2 的案例：前处理四表不适用，G2 溯源指向实际 topo_post.json。"""
    with tempfile.TemporaryDirectory() as t:
        g2 = Path(t) / "g2"
        w(g2 / "topo_post.json", json.dumps({"history": [], "thresholds": []}))
        ctx = CC.collect(str(Path(t) / "run_none"), g2_dir=str(g2))
        check("solver-only case marks preprocess not_applicable",
              ctx["preprocess"]["status"] == "not_applicable", ctx["preprocess"].get("status"))
        check("solver-only gate is NOT_APPLICABLE not WARNING",
              ctx["gate_status"] == "NOT_APPLICABLE", ctx["gate_status"])
        g2src = next((x for x in ctx["sources"] if x["role"] == "g2"), {})
        check("g2 provenance points at topo_post.json",
              g2src.get("exists") and str(g2src.get("path", "")).endswith("topo_post.json"), g2src)
        check("findings explain the preprocess scope", any("前处理" in f for f in ctx["findings"]), ctx["findings"])
    # empty dir without solver artifacts must still be not_provided / WARNING (existing behaviour)
    with tempfile.TemporaryDirectory() as t:
        ctx = CC.collect(t)
        check("empty dir stays not_provided", ctx["preprocess"]["status"] == "not_provided")
        check("empty dir gate stays WARNING", ctx["gate_status"] == "WARNING")


def test_g2_thresholds():
    with tempfile.TemporaryDirectory() as t:
        g2 = Path(t) / "g2"
        w(g2 / "summary.json", json.dumps({
            "iteration": 9, "design_elements": 1000, "total_area_m2": 2.0,
            "layer_thickness": 0.6,
            "thresholds": [{"threshold": 0.5, "elements": 300, "area_m2": 0.6,
                            "mass_kg": 0.28, "t_equiv_mm": 0.18}],
            "history": []}))
        ctx = CC.collect(str(Path(t) / "run_none"), g2_dir=str(g2))
        check("G2 status ok", ctx["g2"]["status"] == "ok", ctx["g2"])
        check("G2 带 thresholds", len(ctx["g2"]["summary"]["thresholds"]) == 1)
        check("G2 结论句含增重", any("0.28 kg" in f for f in ctx["findings"]),
              ctx["findings"])


def test_mass_reuse():
    """壳估算质量以及来源未知的历史元数据不能顶替求解器总质量。"""
    with tempfile.TemporaryDirectory() as t:
        g1 = Path(t) / "g1"
        w(g1 / "sens_rank.csv", "pid,t,dK_Nmdeg_per_mm,dM_kg_per_mm\nP1,1.0,10.0,1.0\n")
        w(g1 / "sens_meta.json", json.dumps({"k0": 10000.0, "mass_kg": 393.9,
                                             "mass_basis": "solver_total"}))
        ctx = CC.collect(str(Path(t) / "run_none"), g1_dir=str(g1))
        card = [c for c in ctx["kpi"] if c["id"] == "mass_total"][0]
        check("质量从 sens_meta 复用", card["value"] == 393.9, card)
        check("复用来源写明 sens_meta", "sens_meta" in (card["source"] or ""), card)
        for basis in (None, "shell_geometry_estimate"):
            w(g1 / "sens_meta.json", json.dumps({"k0": 10000.0, "mass_kg": 389.62,
                                                 "mass_basis": basis}))
            ctx = CC.collect(str(Path(t) / "run_none"), g1_dir=str(g1))
            card = [c for c in ctx["kpi"] if c["id"] == "mass_total"][0]
            check("拒绝无总质量依据的 G1 元数据 %s" % basis,
                  card["status"] == "not_provided" and card["value"] is None, card)


def test_html_safety():
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t))
        ctx = CC.collect(str(d))
        ctx["project"] = '<script>alert(1)</script>'
        out = BH.render(ctx)
        check("项目名被转义", "<script>alert(1)" not in out)
        check("转义后实体存在", "&lt;script&gt;" in out)
        check("缺数据写「未提供」", "未提供" in out)
        check("空 KPI 不打印为 0", '<div class="val">0<' not in out)
        check("内联 SVG 存在（有 G1 时才画）", "svg" in out or ctx["g1"]["status"] != "ok")
        check("HTML 有 doctype", out.lstrip().lower().startswith("<!doctype html>"))


def test_html_with_all_stages():
    with tempfile.TemporaryDirectory() as t:
        d = make_run(Path(t))
        g1 = SKILL / "tests" / "fixtures" / "g1"
        g2 = SKILL / "tests" / "fixtures" / "g2"
        ctx = CC.collect(str(d), g1_dir=str(g1), g2_dir=str(g2))
        out = BH.render(ctx)
        check("G1 / G2 就绪", ctx["g1"]["status"] == "ok" and ctx["g2"]["status"] == "ok",
              (ctx["g1"]["status"], ctx["g2"]["status"]))
        check("无 plan 时 G0 老实标 not_provided",
              ctx["g0"]["status"] == "not_provided", ctx["g0"]["status"])
        check("G1 条形图渲染", "<svg" in out)
        check("G1 表格含 PID", "A0072100102" in out)
        check("G2 阈值扫描表渲染", "阈值扫描" in out)
        check("溯源表列出 plan", "trace" in out)
        check("门禁 PASS 项折叠", "<details" in out)


def main():
    for fn in (test_empty_dir, test_full_preprocess, test_missing_table,
               test_unlinked_warns, test_materials_todo_warns,
               test_verify_family_latest, test_failed_artifacts,
               test_g1_numbers, test_g1_malformed, test_g2_thresholds,
               test_mass_reuse, test_solver_only_scope, test_html_safety, test_html_with_all_stages):
        print("\n-- %s" % fn.__name__)
        try:
            fn()
        except Exception as e:
            check("%s 未抛异常" % fn.__name__, False, "%s: %s" % (type(e).__name__, e))
    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
