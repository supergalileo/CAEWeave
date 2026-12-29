#!/usr/bin/env python
"""把「前处理四张交付表 + OptiStruct 优化产物」汇总成 report_context.json。

设计原则（与 biw-optimization-workflow 的 plan.json 分工）：

  * 本脚本只吃**已归一化**的 CSV / JSON，绝不直接解析 .sens / .dens / .f06。
      .sens  ->  sens_rank.csv + sens_meta.json   (biw-thickness-sensitivity/parse_sens.py)
      .dens  ->  *.csv + *.json                   (biw-overlay-topology/postprocess.py)
  * 任一数据块缺失都记 status="not_provided"。**绝不猜测、绝不用默认值冒充实测。**
  * 每个数字都带 source（文件路径 + mtime），HTML 端可点开溯源。

个人研究阶段的用法：
    python collect_context.py --run-dir <BIW_run_xxx> \
        [--plan plan.json] [--g1-dir out_g1] [--g2-dir out_g2] \
        [--out report_context.json]
"""
import argparse
import csv
import datetime
import json
import os
import re

SCHEMA = "biw-stiffness-report/1"

# 四张交付表在 run 目录里的约定位置（相对路径），可用 --run-dir 之外的参数覆盖
LAYOUT = {
    "classification": "00_分类表.csv",
    "spot": "03_焊点/焊点清单.csv",
    "seam": "04_焊缝/焊缝清单.csv",
    "adhesive": "05_胶粘/胶粘清单.csv",
    "materials": "materials.json",
    "logs": "08_日志",
}


# ---------------------------------------------------------------- 基础读取

def read_csv(path):
    """读 CSV，吃掉 BOM。文件不存在 -> None（与「空表」区分）。"""
    if not os.path.isfile(path):
        return None
    with open(path, encoding="utf-8-sig", newline="") as fh:
        return list(csv.DictReader(fh))


def read_json(path):
    if not os.path.isfile(path):
        return None
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)
    except (ValueError, OSError):
        return None


def fnum(x, default=None):
    """工程表里的数字列常带空格、全角、空串。转不动就返回 default，不抛异常。"""
    if x is None:
        return default
    s = str(x).strip().replace(",", "")
    if not s:
        return default
    try:
        return float(s)
    except ValueError:
        return default


def fmt_num(v, nd=2):
    """拼结论句用：None 显示破折号，不显示 0。"""
    if v is None:
        return "—"
    try:
        return ("%%.%df" % nd) % float(v)
    except (TypeError, ValueError):
        return str(v)


def g2_source_path(g2_dir):
    """G2 溯源指向实际后处理产物（topo_post.json 等），没有时才退回 summary.json。"""
    if not g2_dir:
        return None
    for name in ("topo_post.json", "topo_summary.json", "overlay_topo_summary.json", "summary.json"):
        p = os.path.join(g2_dir, name)
        if os.path.isfile(p):
            return p
    return os.path.join(g2_dir, "summary.json")


def stat_source(role, path):
    """记录一个数据源的路径与时间戳；文件不在就 exists=False，让 HTML 显式标空。"""
    rec = {"role": role, "path": os.path.abspath(path) if path else None}
    if path and os.path.isfile(path):
        rec["exists"] = True
        rec["mtime"] = datetime.datetime.fromtimestamp(
            os.path.getmtime(path)).isoformat(timespec="seconds")
        rec["bytes"] = os.path.getsize(path)
    else:
        rec["exists"] = False
    return rec


def dist(values):
    """给一组数值出 min/p10/median/p90/max；空集返回 None，不返回 0 冒充。"""
    vs = sorted(v for v in values if v is not None)
    if not vs:
        return None

    def pick(q):
        # 线性插值：偶数个样本的中点要取两数平均，否则 [6,8] 的中位数会报成 8，
        # 与工程习惯不符（相邻两板厚的中位厚度应是 7）。
        if len(vs) == 1:
            return vs[0]
        pos = q * (len(vs) - 1)
        lo = int(pos)
        hi = min(lo + 1, len(vs) - 1)
        return vs[lo] + (vs[hi] - vs[lo]) * (pos - lo)

    return {"count": len(vs), "min": round(vs[0], 3), "p10": round(pick(0.10), 3),
            "median": round(pick(0.50), 3), "p90": round(pick(0.90), 3),
            "max": round(vs[-1], 3)}


# ---------------------------------------------------------------- 前处理

def collect_preprocess(run_dir):
    """四张交付表的计数与分布。这是唯一在个人研究阶段就 100% 有真实数据的块。"""
    out = {"status": "not_provided", "classification": {}, "connections": {},
           "materials": {}}

    rows = read_csv(os.path.join(run_dir, LAYOUT["classification"]))
    if rows is not None:
        by_class, by_folder, link_ok = {}, {}, 0
        for r in rows:
            k = (r.get("分类") or "?").strip()
            by_class[k] = by_class.get(k, 0) + 1
            f = (r.get("文件夹") or "?").strip()
            by_folder[f] = by_folder.get(f, 0) + 1
            if (r.get("链接") or "").strip() == "link":
                link_ok += 1
        out["classification"] = {
            "total": len(rows),
            "by_class": dict(sorted(by_class.items(), key=lambda kv: -kv[1])),
            "by_folder": dict(sorted(by_folder.items())),
            "linked": link_ok,
            "unlinked": len(rows) - link_ok,
        }
        out["status"] = "ok"

    # 三类连接：只统计条目与几何尺度，层数/可焊性属 ANSA 侧结论，不在此重算
    for key, tkey in (("spot", None), ("seam", "长度mm"), ("adhesive", "长度mm")):
        rs = read_csv(os.path.join(run_dir, LAYOUT[key]))
        if rs is None:
            out["connections"][key] = {"status": "not_provided"}
            continue
        blk = {"status": "ok", "total": len(rs)}
        if key == "spot":
            d = {}
            for r in rs:
                v = fnum(r.get("直径mm"))
                if v is not None:
                    k = "%.1f" % v
                    d[k] = d.get(k, 0) + 1
            blk["by_diameter"] = dict(sorted(d.items(), key=lambda kv: -kv[1]))
            blk["diameter"] = dist([fnum(r.get("直径mm")) for r in rs])
        else:
            blk["length"] = dist([fnum(r.get(tkey)) for r in rs])
            blk["min_edge"] = dist([fnum(r.get("最小边mm")) for r in rs])
        out["connections"][key] = blk

    mat = read_json(os.path.join(run_dir, LAYOUT["materials"]))
    if mat is not None:
        # 真实结构：{"_meta": {...counts...}, "by_part_code": {件号: {...}}}
        # 兼容早期把条目直接放 entries / materials 的写法。
        bp = mat.get("by_part_code") or {}
        if not bp:
            ent = mat.get("entries") or mat.get("materials") or {}
            bp = ent if isinstance(ent, dict) else {str(i): v for i, v in enumerate(ent)}
        counts = (mat.get("_meta") or {}).get("counts") or {}
        unverified, flagged = 0, []
        for code, v in bp.items():
            blob = json.dumps(v, ensure_ascii=False)
            if "TODO" in blob or "UNVERIFIED" in blob:
                unverified += 1
            if isinstance(v, dict) and v.get("review"):
                flagged.append(code)
        out["materials"] = {
            "status": "ok",
            "entries": counts.get("entries") or len(bp),
            "unverified": unverified,
            "flagged_review": len(flagged),
            "review_sample": flagged[:5],
        }
        meta = mat.get("_meta") or {}
        if meta.get("units"):
            out["units_declared"] = meta["units"]
    return out


# ---------------------------------------------------------------- 门禁

# 自证文件常有多轮：_adh_verify / _adh_verify_forced、_verify_full / _verify_full6、
# _spot_audit_r3..r8。同一"家族"只认 mtime 最新那份，否则历史失败会永远挂在报告上，
# 让已修好的项看起来还是红的 —— 2026-12-13 在 BIW_run_20261205 上真实踩到过。
FAMILY_RE = re.compile(r"_(forced|full\d*|r\d+|final|v\d+)(?=\.json$)", re.I)


def _family(name):
    return FAMILY_RE.sub("", name).lower()


def pick_latest_verify(run_dir):
    """按家族挑出最新的自证文件，返回 (采用列表, 被取代列表)。"""
    logs = os.path.join(run_dir, LAYOUT["logs"])
    chosen, superseded = {}, []
    for root in (logs, os.path.join(run_dir, "_runs"), run_dir):
        if not os.path.isdir(root):
            continue
        for name in os.listdir(root):
            if not name.endswith(".json") or "verify" not in name.lower():
                continue
            p = os.path.join(root, name)
            if not os.path.isfile(p):
                continue
            rec = (os.path.getmtime(p), p, name)
            fam = _family(name)
            if fam in chosen:
                if rec[0] > chosen[fam][0]:
                    superseded.append(chosen[fam])
                    chosen[fam] = rec
                else:
                    superseded.append(rec)
            else:
                chosen[fam] = rec
    used = [{"family": k, "path": os.path.relpath(v[1], run_dir),
             "mtime": datetime.datetime.fromtimestamp(v[0]).isoformat(timespec="seconds")}
            for k, v in sorted(chosen.items())]
    old = [{"path": os.path.relpath(v[1], run_dir),
            "mtime": datetime.datetime.fromtimestamp(v[0]).isoformat(timespec="seconds")}
           for v in superseded]
    return used, old


def collect_gates(run_dir, pre):
    """把各阶段自证结果、隔离件、材料待核状态收成统一的门禁列表。

    status 只用 PASS / WARNING / FAIL 三档；FAIL 代表不能上会，WARNING 代表能看但须标注。
    返回 (总判定, 门禁列表, 溯源信息)。
    """
    gates = []

    def add(gid, label, status, detail, source, when=None):
        gates.append({"id": gid, "label": label, "status": status,
                      "detail": detail, "source": source, "when": when})

    # 一个交付表都没读到：此时任何「没发现问题」的判定都是假的，直接给 no_data。
    if pre.get("status") != "ok":
        add("no_data", "门禁数据", "WARNING",
            "run 目录里没有找到任何交付表，门禁无法评估", LAYOUT["classification"])
        return "WARNING", gates, {"verify_used": [], "verify_superseded": [],
                                  "note": "无交付表，未执行任何检查。"}

    # 1) 回读门禁：同一家族只取最新那份
    used, old = pick_latest_verify(run_dir)
    for rec in used:
        p = os.path.join(run_dir, rec["path"])
        d = read_json(p)
        if not isinstance(d, dict):
            continue
        family = rec["family"].lstrip("_")
        for k, v in (d.get("gates") or {}).items():
            if isinstance(v, bool):
                add("verify:%s:%s" % (family, k), "回读自证 · %s" % k,
                    "PASS" if v else "FAIL",
                    "%s = %s" % (k, v),
                    rec["path"],
                    rec["mtime"][5:16].replace("T", " "))

    # 2) 隔离件：任何名为 _failed 的目录里还有文件，就是没处理完的失败件
    failed = []
    for root, dirs, files in os.walk(run_dir):
        if os.path.basename(root) == "_failed":
            for f in files:
                failed.append(os.path.relpath(os.path.join(root, f), run_dir))
    if failed:
        add("failed_artifacts", "隔离件（_failed/）", "FAIL",
            "%d 个未处理失败件，例：%s" % (len(failed), failed[0]), "_failed/")
    else:
        add("failed_artifacts", "隔离件（_failed/）", "PASS", "无隔离件", "_failed/")

    # 3) 材料待核：TODO / UNVERIFIED 条目上会等于用猜测材料冒充已证材料
    m = pre.get("materials") or {}
    if m.get("status") == "ok":
        if m.get("unverified"):
            add("materials_verified", "材料表待核条目", "WARNING",
                "%d / %d 条仍是 TODO-UNVERIFIED%s"
                % (m["unverified"], m["entries"],
                   "，其中 %d 条另有 review 待确认" % m["flagged_review"]
                   if m.get("flagged_review") else ""),
                LAYOUT["materials"])
        else:
            add("materials_verified", "材料表待核条目", "PASS",
                "%d 条均已核实" % m["entries"], LAYOUT["materials"])

    # 4) 分类表链接完整性：源文件没链上的件，后面所有计数都缺它
    c = pre.get("classification") or {}
    if c.get("unlinked"):
        add("classification_links", "分类表链接完整性", "WARNING",
            "%d / %d 件未链上源文件" % (c["unlinked"], c["total"]),
            LAYOUT["classification"])
    elif c.get("total"):
        add("classification_links", "分类表链接完整性", "PASS",
            "%d 件全部链上" % c["total"], LAYOUT["classification"])

    if not gates:
        add("no_data", "门禁数据", "WARNING", "未找到任何门禁来源文件", "—")

    worst = "PASS"
    for g in gates:
        if g["status"] == "FAIL":
            worst = "FAIL"
            break
        if g["status"] == "WARNING":
            worst = "WARNING"
    trace = {"verify_used": used,
             "verify_superseded": old,
             "note": ("同家族多版本时只采信 mtime 最新的一份；被取代的旧版本列在 "
                      "verify_superseded 里，可用 --trace 查看。")}
    return worst, gates, trace


# ---------------------------------------------------------------- G0 基线

KPI_DEFS = [
    ("k_torsion", "静态扭转刚度", "N·m/deg"),
    ("k_bending", "静态弯曲刚度", "N/mm"),
    ("f_mode1", "一阶弹性模态", "Hz"),
    ("mass_total", "白车身总质量", "kg"),
]


def collect_baseline(plan, plan_path):
    """G0 基线只认 plan.json 里已经算好、带 source 的标量。

    这里**刻意不解析 .out**：没有真实样本时写出来的 .out 解析器只能靠猜，
    SUBCASE 编号、单位制、刚体模态会被静默搞错。等有样本再由
    biw-stiffness-header 透传/或单独加一个 parse_out.py。
    """
    blk = {"status": "not_provided", "kpi": {}, "case": {}, "budget_kg": None}
    if not plan:
        return blk

    base = plan.get("baseline") or {}
    for key in ("k_torsion", "k_bending", "f_mode1", "mass_total"):
        v = fnum(base.get(key))
        if v is not None:
            source = base.get("mass_source") if key == "mass_total" else base.get("source")
            blk["kpi"][key] = {"value": v, "source": source or "plan.json:baseline." + key}
    # plan.example.json 用的是 k_t0
    if "k_torsion" not in blk["kpi"] and fnum(base.get("k_t0")) is not None:
        blk["kpi"]["k_torsion"] = {"value": fnum(base.get("k_t0")),
                                   "source": "plan.json:baseline.k_t0 (%s)" % (base.get("source") or "?")}
    case = plan.get("case") or {}
    blk["case"] = {k: case.get(k) for k in
                   ("type", "moment_Nm", "front_mid", "measure_mode", "seats", "arm_mm")
                   if case.get(k) is not None}
    blk["budget_kg"] = fnum(plan.get("budget_kg"))
    blk["units"] = plan.get("units")
    blk["dof"] = base.get("dof")
    blk["status"] = "ok" if blk["kpi"] else "partial"
    return blk


# ---------------------------------------------------------------- G1 灵敏度

def collect_g1(g1_dir):
    """吃 parse_sens.py 的产出：sens_rank.csv + sens_meta.json。

    pct10 / eff 的口径与 biw-thickness-sensitivity/make_report.py 完全一致，
    避免同一个数在两份报告里算成两个值。
    """
    blk = {"status": "not_provided", "top": [], "k0": None, "mass_kg": None,
           "agg": {}, "count": 0}
    if not g1_dir:
        return blk
    rows = read_csv(os.path.join(g1_dir, "sens_rank.csv"))
    if rows is None:
        return blk
    meta = read_json(os.path.join(g1_dir, "sens_meta.json")) or {}
    k0 = fnum(meta.get("k0"))
    mass = fnum(meta.get("mass_kg"))

    key = None
    for cand in ("dK_Nmdeg_per_mm", "dKB_N_per_mm"):
        if rows and cand in rows[0]:
            key = cand
            break
    if key is None:
        blk["status"] = "malformed"
        blk["error"] = "sens_rank.csv 缺刚度列（dK_Nmdeg_per_mm / dKB_N_per_mm）"
        return blk

    for r in rows:
        r["_v"] = fnum(r.get(key), 0.0)
        r["_t"] = fnum(r.get("t"), 0.0)
        r["_dm"] = fnum(r.get("dM_kg_per_mm"), 0.0)
        r["_eff"] = (r["_v"] / k0 * 100.0 / r["_dm"]) if (k0 and r["_dm"]) else None
        r["_pct10"] = (r["_v"] * 0.1 * r["_t"] / k0 * 100.0) if k0 else None
    rows.sort(key=lambda r: -abs(r["_v"]))

    top = []
    for i, r in enumerate(rows[:15], 1):
        top.append({"rank": i, "pid": r.get("pid"), "t": r["_t"], "sensitivity": r["_v"],
                    "pct10": r["_pct10"], "dM": r["_dm"], "eff": r["_eff"]})
    blk.update({"status": "ok", "top": top, "count": len(rows),
                "k0": k0, "mass_kg": mass, "mass_basis": meta.get("mass_basis"), "key": key,
                "source": os.path.join(g1_dir, "sens_rank.csv")})

    def sum_pct(n):
        sel = [r for r in rows[:n] if r["_pct10"] is not None]
        return round(sum(r["_pct10"] for r in sel), 3) if sel else None

    blk["agg"] = {"top5_pct10": sum_pct(5), "top10_pct10": sum_pct(10),
                  "top20_pct10": sum_pct(20),
                  "pos_count": sum(1 for r in rows if r["_v"] > 0),
                  "neg_count": sum(1 for r in rows if r["_v"] < 0),
                  "zero_count": sum(1 for r in rows if r["_v"] == 0)}
    return blk


# ---------------------------------------------------------------- G2 拓扑

def collect_g2(g2_dir):
    """吃 postprocess.py 的产出：*.json（保留面积/等效厚度/增重）+ *.csv（逐单元密度）。"""
    blk = {"status": "not_provided", "summary": {}, "hist": []}
    if not g2_dir or not os.path.isdir(g2_dir):
        return blk
    for name in sorted(os.listdir(g2_dir)):
        if not name.endswith(".json"):
            continue
        d = read_json(os.path.join(g2_dir, name))
        if isinstance(d, dict) and ("iteration" in d or "keep" in d or "design_elements" in d):
            blk["summary"] = {k: v for k, v in d.items() if k != "elements"}
            blk["status"] = "ok"
            blk["source"] = os.path.join(g2_dir, name)
            break
    return blk


# ---------------------------------------------------------------- 结论

def build_findings(ctx):
    """确定性结论：每一句都由已算好的字段拼出来，不含任何推断性新数字。

    这正是防幻觉的落点——AI 只能引用这里已经成型的句子或字段，
    不允许自己回到 .f06 / .csv 里心算一个新的百分比。
    """
    f = []
    pre = ctx["preprocess"]
    c = pre.get("classification") or {}
    conn = pre.get("connections") or {}
    if pre.get("status") == "not_applicable":
        f.append("本案为求解器侧优化案例（G0/G1/G2），未提供 CAD 前处理四表，前处理交付与回读门禁不适用。")
    if c.get("total"):
        parts = []
        for k in ("spot", "seam", "adhesive"):
            b = conn.get(k) or {}
            if b.get("status") == "ok":
                parts.append("%s %d 条" % ({"spot": "焊点", "seam": "焊缝", "adhesive": "胶粘"}[k],
                                           b["total"]))
        f.append("前处理覆盖 %d 个零件，连接清单：%s。" % (c["total"], "、".join(parts) or "无"))

    g = ctx.get("gates") or []
    bad = [x for x in g if x["status"] == "FAIL"]
    warn = [x for x in g if x["status"] == "WARNING"]
    if bad:
        f.append("门禁存在 %d 项 FAIL（%s），本报告数据不具备上评审会的条件。"
                 % (len(bad), "、".join(x["label"] for x in bad[:3])))
    elif warn:
        f.append("门禁 %d 项 PASS、%d 项 WARNING，结论可读但须带警示标注。"
                 % (len(g) - len(warn), len(warn)))

    g1 = ctx.get("g1") or {}
    if g1.get("status") == "ok" and g1.get("agg"):
        a = g1["agg"]
        if a.get("top10_pct10") is not None:
            f.append("料厚灵敏度：Top10 各 +10 %% 厚度（线性 DSA 外推，非实算）可提升刚度 %.2f %%，"
                     "参与分析的 %d 个零件中 %d 个正灵敏度、%d 个负灵敏度、%d 个零导数。"
                     % (a["top10_pct10"], g1["count"], a["pos_count"], a["neg_count"], a.get("zero_count", 0)))

    g2 = ctx.get("g2") or {}
    if g2.get("status") == "ok":
        s = g2.get("summary") or {}
        ths = s.get("thresholds") or []
        if ths:
            t = ths[0]
            f.append("叠层拓扑：设计域 %s 个单元、加强层 t=%s mm；阈值 %s 下保留 %s 单元"
                     "（%s m²），等效厚度 %s mm，等效增重 %s kg。"
                     % (s.get("design_elements", "—"), fmt_num(s.get("layer_thickness")),
                        fmt_num(t.get("threshold"), 1), t.get("elements", "—"),
                        fmt_num(t.get("area_m2")), fmt_num(t.get("t_equiv_mm")),
                        fmt_num(t.get("mass_kg"))))
        else:
            f.append("叠层拓扑：设计域 %s 个单元，未给出阈值扫描结果。"
                     % s.get("design_elements", "—"))

    if len(f) <= 2:
        f.append("优化阶段（G0/G1/G2）尚未提供产物，本报告目前只覆盖前处理与门禁部分。")
    return f


def build_kpi(ctx):
    cards = []
    for key, label, unit in KPI_DEFS:
        hit = (ctx.get("g0") or {}).get("kpi", {}).get(key)
        if hit:
            cards.append({"id": key, "label": label, "value": hit["value"], "unit": unit,
                          "status": "ok", "source": hit.get("source")})
            continue
        # 只有明确来源为求解器总质量的 G1 元数据可以补 G0 total mass。
        # PSHELL 面积 × 厚度 × 密度不包括实体、集中质量和 NSM。
        if key == "mass_total":
            g1 = ctx.get("g1") or {}
            if g1.get("mass_kg") and g1.get("mass_basis") == "solver_total":
                cards.append({"id": key, "label": label, "value": g1["mass_kg"],
                              "unit": unit, "status": "ok",
                              "source": "sens_meta.json:mass_kg（明确标注 solver_total）"})
                continue
        hint = {"k_torsion": "plan.json baseline.k_t0",
                "k_bending": "plan.json baseline.k_bending",
                "f_mode1": "plan.json baseline.f_mode1",
                "mass_total": "plan.json baseline.mass_total（求解器总质量）"}[key]
        cards.append({"id": key, "label": label, "value": None, "unit": unit,
                      "status": "not_provided", "source": "补 %s 后自动出现" % hint})
    return cards


# ---------------------------------------------------------------- 主流程

def collect(run_dir, plan_path=None, g1_dir=None, g2_dir=None):
    pre = collect_preprocess(run_dir)
    g2_src = g2_source_path(g2_dir)
    has_solver_scope = bool(plan_path or g1_dir or g2_src)
    if pre.get("status") != "ok" and has_solver_scope:
        # 求解器侧优化案例（只有 G0/G1/G2）：四张 CAD 前处理交付表本就不在范围内，
        # 不能把它们报成「缺表导致门禁 WARNING」。回读/材料/分类门禁标 N/A，单独说明。
        pre["status"] = "not_applicable"
        pre["reason"] = ("solver-only optimization case: no CAD preprocess delivery tables in run_dir; "
                         "preprocess gates do not apply")
        gate_status = "NOT_APPLICABLE"
        gates = [{"id": "scope", "label": "前处理门禁（不适用）", "status": "NOT_APPLICABLE",
                  "detail": "本案仅含 G0/G1/G2 求解器侧优化；run 目录未提供 00_分类表/焊点/焊缝/胶粘/材料四表，"
                            "前处理回读、分类链接与材料门禁不适用。",
                  "source": "", "when": None}]
        trace = {"verify_used": [], "verify_superseded": [],
                 "note": "solver-only optimization case; preprocess gates not applicable."}
    else:
        gate_status, gates, trace = collect_gates(run_dir, pre)
    plan = read_json(plan_path) if plan_path else None

    ctx = {
        "schema": SCHEMA,
        "generated": datetime.datetime.now().isoformat(timespec="seconds"),
        "project": os.path.basename(os.path.normpath(run_dir)),
        "units": (plan or {}).get("units") or pre.get("units_declared") or "未声明",
        "sources": [
            stat_source("classification", os.path.join(run_dir, LAYOUT["classification"])),
            stat_source("spot", os.path.join(run_dir, LAYOUT["spot"])),
            stat_source("seam", os.path.join(run_dir, LAYOUT["seam"])),
            stat_source("adhesive", os.path.join(run_dir, LAYOUT["adhesive"])),
            stat_source("materials", os.path.join(run_dir, LAYOUT["materials"])),
            stat_source("plan", plan_path),
            stat_source("g1", os.path.join(g1_dir, "sens_rank.csv") if g1_dir else None),
            stat_source("g2", g2_src),
        ],
        "gate_status": gate_status,
        "gates": gates,
        "preprocess": pre,
        "g0": collect_baseline(plan, plan_path),
        "g1": collect_g1(g1_dir),
        "g2": collect_g2(g2_dir),
        "grading_trace": trace,
        "extra": {},
    }
    ctx["kpi"] = build_kpi(ctx)
    ctx["findings"] = build_findings(ctx)
    return ctx


def main(argv=None):
    ap = argparse.ArgumentParser(description="汇总 BIW 刚度优化数据为 report_context.json")
    ap.add_argument("--run-dir", required=True, help="前处理工作目录（含四张交付表）")
    ap.add_argument("--plan", default=None, help="biw-optimization-workflow 的 plan.json")
    ap.add_argument("--g1-dir", default=None, help="含 sens_rank.csv + sens_meta.json 的目录")
    ap.add_argument("--g2-dir", default=None, help="含 postprocess.py 产出的目录")
    ap.add_argument("--out", default=None)
    a = ap.parse_args(argv)

    if not os.path.isdir(a.run_dir):
        raise SystemExit("run-dir 不存在: %s" % a.run_dir)
    ctx = collect(a.run_dir, a.plan, a.g1_dir, a.g2_dir)
    out = a.out or os.path.join(a.run_dir, "report_context.json")
    with open(out, "w", encoding="utf-8") as fh:
        json.dump(ctx, fh, ensure_ascii=False, indent=1)

    print("report_context -> %s" % out)
    print("  gate_status : %s（%d 项）" % (ctx["gate_status"], len(ctx["gates"])))
    pre_status = ctx["preprocess"]["status"]
    print("  前处理      : %s" % {"ok": "ok", "not_applicable": "not_applicable (solver-only case)"}.get(pre_status, pre_status))
    for stage in ("g0", "g1", "g2"):
        print("  %-11s : %s" % (stage.upper(), ctx[stage]["status"]))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
