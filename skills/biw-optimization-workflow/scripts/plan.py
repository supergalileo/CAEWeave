#!/usr/bin/env python
"""BIW 刚度优化的编排层：G0 基线 → G1 候选件 → G2 叠层布局（G3 真实板+焊点不在本技能）。

它自己不建模、不算力学：只负责
  1. 把「同一套口径」（扭矩、座点、测量点、单位、基线 K）钉在一份 plan.json 里；
  2. 在两次交接处设卡：DSA 读回的 K0 与 G0 对不上就停；候选件不足就停；
  3. 生成下一阶段真正要跑的 config，并把每个阶段的产物路径与判据写回去。

子命令：
    init            写 plan.json（模型/扭矩/座点/预算 + 时间、git 版本）
    baseline        从 OptiStruct .out 读基线 K（compliance 或 KTOR），G0 门禁
    candidates      读 sens_rank.csv + sens_meta.json，选 Top-N（G1 门禁）
    overlay-config  按候选 PID 与 kg 预算生成叠层拓扑 config
    g2-done         把 postprocess 的迭代史写回 plan，判定 G2 是否收敛
    check-config    校验手写的 DSA / overlay config 与 plan 的口径是否一致
    gate            复核某个阶段的门禁并给出通过/失败
    report          四阶段汇总 markdown（未收敛就明确写"不能当结论"）

单位约定：K 一律 N·m/deg；扭矩 N·m；模型 mm-tonne（密度 t/mm³）。
"""
import argparse
import csv
import datetime
import json
import math
import os
import re
import subprocess
import sys

SCHEMA = 1
DEG_PER_RAD = math.pi / 180.0

COMPLIANCE_RE = re.compile(r"Subcase\s+Compliance\s+Epsilon\s*\n\s*1\s+([-+0-9.Ee]+)")
KTOR_RE = re.compile(r"EQATN\s+(?:(?:NEG)?)KTOR\s+\d+\s+--\s+--\s+([-+0-9.Ee]+)")
DOF_RE = re.compile(r"Total # of Degrees of Freedom\s*:\s*([0-9]+)")
MASS_RE = re.compile(r"^\s*Volume\s*=\s*[-+0-9.Ee]+\s+Mass\s*=\s*([-+0-9.Ee]+)", re.M)


def die(msg):
    raise SystemExit(msg)


def k_from_compliance(c_nmm, t_nmm):
    """纯扭：C = ½Fᵀu = ½Tθ → K = T²/(2C)。"""
    if c_nmm <= 0:
        die("Compliance 非正（%.6g）：载荷或约束没生效" % c_nmm)
    k_nmm_rad = (t_nmm ** 2) / (2.0 * c_nmm)
    return k_nmm_rad * 1e-3 * DEG_PER_RAD


def k_from_ktor(v_nmm_rad):
    return abs(v_nmm_rad) * 1e-3 * DEG_PER_RAD


def load_plan(path):
    if not os.path.exists(path):
        die("plan 不存在：%s（先跑 plan.py init）" % path)
    plan = json.load(open(path, encoding="utf-8"))
    if plan.get("schema") != SCHEMA:
        die("plan schema=%r，本脚本只认 %d（旧 plan 请重新 init）" % (plan.get("schema"), SCHEMA))
    return plan


def save_plan(path, plan):
    plan["updated"] = datetime.datetime.now().isoformat(timespec="seconds")
    json.dump(plan, open(path, "w", encoding="utf-8"), indent=2, ensure_ascii=False)


def repo_root():
    here = os.path.abspath(__file__)
    for up in (3, 2, 1):
        cand = os.path.dirname(here)
        for _ in range(up - 1):
            cand = os.path.dirname(cand)
        if os.path.isdir(os.path.join(cand, "skills")):
            return cand
    return os.environ.get("CAEWEAVE_ROOT", "")


def git_rev():
    root = repo_root()
    if not root:
        return None
    try:
        out = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=root,
                             capture_output=True, text=True, timeout=10)
        return out.stdout.strip() or None
    except Exception:
        return None


def cmd_init(a):
    seats = [int(x) for x in a.seats.split(",") if x.strip()]
    if len(seats) != 4 or len(set(seats)) != 4:
        die("--seats 需要 4 个不同节点号（前左,前右,后左,后右）")
    if a.front_mid in seats:
        die("前中点须独立于四个座点")
    if not all(math.isfinite(v) and v > 0 for v in (a.moment, a.budget_kg)):
        die("扭矩和质量预算必须为有限正数")
    if a.arm_mm is not None and not (math.isfinite(a.arm_mm) and a.arm_mm > 0):
        die("--arm-mm 必须为有限正数")
    plan = dict(
        schema=SCHEMA, project=a.project, model=os.path.abspath(a.model),
        units="mm-tonne",
        case=dict(type="torsion", moment_Nm=float(a.moment), seats=seats,
                  front_mid=int(a.front_mid), measure_mode=a.measure_mode),
        budget_kg=float(a.budget_kg), target_subcase=1,
        baseline=dict(k_t0=None, source=None, dof=None),
        stages=dict(g1=dict(status="pending"), g2=dict(status="pending")),
        provenance=dict(created=datetime.datetime.now().isoformat(timespec="seconds"),
                        git=git_rev(), solver=a.solver),
    )
    if a.arm_mm is not None:
        plan["case"]["arm_mm"] = a.arm_mm
    save_plan(a.out, plan)
    print("plan -> %s" % a.out)
    print("口径：扭矩 %.1f N·m，座点 %s，预算 %.2f kg" % (float(a.moment), seats, float(a.budget_kg)))
    return 0


def cmd_baseline(a):
    plan = load_plan(a.plan)
    txt = open(a.out_file, errors="replace").read()
    t_nmm = plan["case"]["moment_Nm"] * 1e3
    comp = COMPLIANCE_RE.search(txt)
    comp_v = float(comp.group(1)) if comp else None
    ktor = KTOR_RE.search(txt)
    dof = DOF_RE.search(txt)
    mass = MASS_RE.search(txt)

    k_comp = k_from_compliance(comp_v, t_nmm) if comp_v else None
    k_ktor = k_from_ktor(float(ktor.group(1))) if ktor else None

    src = a.k_source
    if src == "auto":
        src = "compliance" if k_comp else ("ktor" if k_ktor else None)
    if src is None:
        die("在 %s 里既没读到 Compliance 也没读到 KTOR——确认这是扭转静力/灵敏度的 .out" % a.out_file)
    k = {"compliance": k_comp, "ktor": k_ktor}[src]
    if k is None:
        die("要求 k_source=%s，但 .out 里没有对应数值" % src)

    plan["baseline"].update(k_t0=round(k, 2), source=src, conflict=False,
                            dof=int(dof.group(1)) if dof else None,
                            out_file=os.path.abspath(a.out_file))
    mass_kg = float(mass.group(1)) * 1000.0 if mass else None
    plan["baseline"].update(mass_total=mass_kg,
                            mass_source="OptiStruct .out: Volume / Mass (t → kg)" if mass else None)
    checks = []
    if k_comp and k_ktor:
        diff = abs(k_comp - k_ktor) / max(k_comp, k_ktor)
        checks.append("compliance 与 KTOR 相差 %.2f%%" % (100 * diff))
        if diff > 0.01:
            plan["baseline"]["conflict"] = True
            checks.append("!! 两种算法差 >1%：口径（约束点/测量点/扭矩）不一致")
    plan["baseline"]["checks"] = checks
    save_plan(a.plan, plan)

    print("基线 K = %.0f N·m/deg（来源 %s）%s"
          % (k, src, "" if not dof else "，DOF %s" % dof.group(1)))
    for c in checks:
        print("  " + c)
    if plan["baseline"].get("conflict"):
        return 1
    return 0


def cmd_candidates(a):
    plan = load_plan(a.plan)
    meta = json.load(open(a.meta, encoding="utf-8")) if a.meta else {}
    rows = list(csv.DictReader(open(a.sens, encoding="utf-8-sig")))
    if not rows:
        die("sens_rank.csv 是空的：parse_sens 没跑或模型没有 PSHELL")

    # 基线一致性是 G1 的核心门禁：DSA 的 K0 与 G0 差得远，说明两次分析的
    # 约束点/测量点/扭矩/单位里有一个不一样，后面的排序和预算都顺着错。
    # 旧版在 k0 缺失时静默跳过、照样标记 done —— 报告显示「G1 已完成」，
    # 而最重要的一步根本没执行。
    k0 = meta.get("k0")
    base = plan["baseline"].get("k_t0")
    if plan["baseline"].get("conflict"):
        die("G0 基线存在冲突：先修复并重新读入基线")
    unverified, checked = [], False
    if k0 is None:
        unverified.append("sens_meta.json 没有 k0（parse_sens 没从 .out 读到 RETAINED RESPONSES）")
    if base is None:
        unverified.append("plan 里没有 G0 基线（先跑 plan.py baseline）")
    if k0 is not None and base:
        diff = abs(k0 - base) / max(k0, base)
        if diff > 0.01:
            die("DSA 读回的 K0=%.0f 与 G0 基线 %.0f 相差 %.1f%%：两边口径不一致"
                "（约束点/测量点/扭矩/单位），先对齐再选件" % (k0, base, 100 * diff))
        checked = True
    elif not a.allow_unverified:
        die("基线一致性没法核对：\n  - " + "\n  - ".join(unverified) +
            "\nDSA 的 K0 与 G0 若不同源，G1 排序和 G2 预算都会顺着错。"
            "\n补上后重来，或 --allow-unverified 显式跳过（gate 会一直标红，不进结论）")
    col = "dK_per_kg" if "dK_per_kg" in rows[0] else None
    if col is None:
        die("sens_rank.csv 没有 dK_per_kg 列：缺质量灵敏度（--inspect 没给？）")

    scored = []
    for r in rows:
        try:
            dk = float(r.get("dK_Nmdeg_per_mm") or 0.0)
            per = float(r[col])
            t = float(r.get("t") or 0.0)
            pid = int(r["pid"])
        except Exception:
            continue
        scored.append(dict(pid=pid, t=t, dK=dk, dK_per_kg=per))
    pos = [s for s in scored if s["dK"] > 0]
    zero = [s for s in scored if s["dK"] == 0]
    neg = [s for s in scored if s["dK"] < 0]
    if not pos and not a.allow_negative:
        die("没有一件的 dK>0（加厚不变刚）。这通常是符号/载荷方向问题：先确认 response_sign，"
            "或用 --allow-negative 强制按 |dK| 排序（不建议）")
    pool = pos or [dict(s, dK=abs(s["dK"]), dK_per_kg=abs(s["dK_per_kg"])) for s in scored]
    pool.sort(key=lambda s: -abs(s["dK_per_kg"]))
    picked = pool[: a.top]

    plan["stages"]["g1"] = dict(
        status="done", sens=os.path.abspath(a.sens),
        meta=os.path.abspath(a.meta) if a.meta else None,
        k0=k0, n_dv=meta.get("n_dv"), top=a.top,
        baseline_checked=checked, unverified=unverified,
        candidates=picked, negative_filtered=len(neg), zero_filtered=len(zero),
        negative_pids=[s["pid"] for s in neg], zero_pids=[s["pid"] for s in zero])
    save_plan(a.plan, plan)

    print("候选件（按 |dK|/kg 排序，取前 %d）：" % a.top)
    for s in picked:
        print("  PID %5d t=%.2f  dK=%+9.1f N·m/deg/mm  %+8.1f per kg"
              % (s["pid"], s["t"], s["dK"], s["dK_per_kg"]))
    print("（过滤掉 dK<=0 的 %d 件：负 %d、零 %d）" % (len(neg) + len(zero), len(neg), len(zero)))
    if not checked:
        print("  !! 基线一致性未核对：" + "；".join(unverified))
        print("  !! G1 门禁会一直标红，除非补上 k0 并重跑 candidates")
    return 0


def cmd_overlay_config(a):
    plan = load_plan(a.plan)
    g1 = plan["stages"].get("g1") or {}
    if g1.get("status") != "done" or not g1.get("candidates"):
        die("G1 还没选完候选件：先跑 plan.py candidates")
    candidates = [c["pid"] for c in g1["candidates"]]
    pids = [int(x) for x in a.pids.split(",")] if a.pids else candidates
    if not pids or len(pids) != len(set(pids)) or not set(pids) <= set(candidates):
        die("--pids 必须是 G1 候选件的非空、不重复子集")
    cfg = dict(
        model=plan["model"], out=a.out_config.replace(".json", "_topo.fem"),
        units=plan["units"], moment_Nm=plan["case"]["moment_Nm"],
        target_subcase=plan.get("target_subcase", 1), mode=a.mode,
        overlay_thickness=float(a.thickness), mindim=float(a.mindim),
        first_overlay_pid=9001, selection="pids",
        pids=pids,
        budget=dict(mode="volume", mass_kg_target=float(plan["budget_kg"])),
    )
    json.dump(cfg, open(a.out_config, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
    plan["stages"]["g2"] = dict(status="config_ready", config=os.path.abspath(a.out_config),
                                mode=a.mode, pids=cfg["pids"],
                                budget_kg=float(plan["budget_kg"]))
    save_plan(a.plan, plan)
    print("overlay config -> %s" % a.out_config)
    print("  pids=%s  预算=%.2f kg  mode=%s" % (cfg["pids"], float(plan["budget_kg"]), a.mode))
    print("  下一步：build_overlay.py %s（体积分数由它按 kg 折算）" % a.out_config)
    return 0


def cmd_g2_done(a):
    """把 postprocess 的迭代史写回 plan，判定 G2 收敛。

    收敛判据（auto）：迭代史末两轮的 K 相对变化与体积分数变化都 <= --tol。
    迭代史为空时报错而不是猜 —— postprocess 没给 --out 就拿不到 history，
    这时只能由人显式 --converged yes/no，因为「没数据」不等于「收敛」。
    """
    plan = load_plan(a.plan)
    g2 = plan["stages"].get("g2") or {}
    if g2.get("status") not in ("config_ready", "done"):
        die("G2 还没生成 config：先跑 plan.py overlay-config")
    if a.tol <= 0:
        die("--tol 必须为正")

    post, raw_hist, hist = {}, [], []
    if a.post:
        if not os.path.exists(a.post):
            die("postprocess json 不存在：%s" % a.post)
        post = json.load(open(a.post, encoding="utf-8"))
        raw_hist = post.get("history") or []
        hist = [r for r in raw_hist if r.get("K_Nm_per_deg")]

    why, converged = [], None
    if a.converged == "auto":
        if len(hist) < 3:
            die("--converged auto 需要至少 3 轮迭代史（当前 %d 轮）。history 为空通常是 "
                "postprocess 没给 --out。补跑 --out 后重来，或显式 --converged yes/no"
                % len(hist))
        # 判据要同一对轮次上算 K 与体积分数：旧版把「没有 volfrac 的那几轮」过滤后
        # 只剩 1 轮就 dv=0.0，等于把「没数据」当成「体积分数稳定」——
        # 与「没数据不等于收敛」自相矛盾。
        both = [r for r in hist if r.get("volfrac") is not None]
        if len(both) < 2:
            die("体积分数历史不足两轮（有效 %d 轮 / 共 %d 轮）：无法确认体积约束是否稳定。"
                "postprocess 的 --out 没给、或 .out 里没有 VOLFRACTION 行都会这样。"
                "补跑后重来，或显式 --converged yes/no" % (len(both), len(hist)))
        prev, last = both[-2], both[-1]
        if [prev, last] != raw_hist[-2:]:
            die("实际末两轮缺刚度或体积分数：不能用更早轮次判定收敛")
        gap = (last.get("iter") or 0) - (prev.get("iter") or 0)
        if gap != 1:
            die("末两轮迭代号不连续（%s → %s）：history 缺轮，收敛判据不可信。"
                "确认 postprocess 读的是完整 .out" % (prev.get("iter"), last.get("iter")))
        kp, kl = prev["K_Nm_per_deg"], last["K_Nm_per_deg"]
        if not all(math.isfinite(k) and k > 0 for k in (kp, kl)):
            die("末两轮刚度必须为有限正数")
        if not all(math.isfinite(v) and 0 <= v <= 1 for v in (prev["volfrac"], last["volfrac"])):
            die("末两轮体积分数须在 [0,1] 范围内")
        dk = abs(kl / kp - 1.0) if kp else float("inf")
        dv = abs(last["volfrac"] - prev["volfrac"])
        converged = (dk <= a.tol and dv <= a.tol)
        why.append("第 %s→%s 轮：K 变化 %.2f%%、体积分数变化 %.4f（阈值 %.1f%%）"
                   % (prev.get("iter"), last.get("iter"), 100 * dk, dv, 100 * a.tol))
    elif a.converged == "yes":
        converged = True
        why.append("人工判定收敛（--converged yes），未经迭代史校验")
    else:
        converged = False
        why.append("人工判定未收敛（--converged no）")

    rec = dict(status="done", converged=bool(converged), converged_via=a.converged,
               why=why, iterations=(hist[-1]["iter"] if hist else post.get("iteration")),
               tol=a.tol)
    if a.post:
        rec["post"] = os.path.abspath(a.post)
    if hist:
        rec["k_first"] = round(hist[0]["K_Nm_per_deg"], 2)
        rec["k_final"] = round(hist[-1]["K_Nm_per_deg"], 2)
        rec["n_rounds"] = len(hist)
    plan["stages"]["g2"].update(rec)
    save_plan(a.plan, plan)

    print("G2 -> %s（converged=%s，via %s）" % (g2.get("config") or "-", converged, a.converged))
    for w in why:
        print("  " + w)
    if hist:
        print("  K %.0f -> %.0f N·m/deg，%d 轮"
              % (hist[0]["K_Nm_per_deg"], hist[-1]["K_Nm_per_deg"], len(hist)))
    if not converged:
        print("  未收敛：只能用于筛选布局，报告里禁止写刚度提升（需 G3 复算）")
        return 1
    return 0


def _same_path(p, base):
    """两条路径是否指向同一文件：允许一方是相对路径、一方是绝对路径。"""
    if not p:
        return False
    a_ = os.path.normcase(os.path.abspath(p))
    b_ = os.path.normcase(os.path.abspath(base))
    return a_ == b_


def cmd_check_config(a):
    """把手写的 DSA / overlay config 与 plan.json 的口径对着核。

    1% 的 K 门禁只能抓「算出来的结果不一样」；两边用同一组错座点时它不响。
    这里比的是口径本身：座点顺序、加载节点、扭矩、候选 PID、预算。
    纯文本比对，不解析 FE 模型。
    """
    plan = load_plan(a.plan)
    case = plan["case"]
    seats = list(case["seats"])
    problems = []
    checked = 0

    if a.dsa_config:
        cfg = json.load(open(a.dsa_config, encoding="utf-8"))
        checked += 1
        if not _same_path(cfg.get("model"), plan["model"]):
            problems.append("DSA config 的 model=%r 与 plan 的 %r 不是同一文件"
                            % (cfg.get("model"), plan["model"]))
        tors = [c for c in (cfg.get("cases") or []) if c.get("type") == "torsion"]
        if len(tors) != 1:
            problems.append("DSA config 必须有且只有一个 type=torsion 工况")
        for c in tors:
            m = c.get("measure") or {}
            got = [m.get("fl"), m.get("fr"), m.get("rl"), m.get("rr")]
            if got != seats:
                problems.append("扭转 measure 顺序 %r != plan 座点 %r（fl,fr,rl,rr 必须与"
                                " 前左,前右,后左,后右 同序；对调会让 K 变负）" % (got, seats))
            allow = set(seats) | {case.get("front_mid")}
            fixes = c.get("fix")
            fix_nodes = []
            for blk in (fixes if isinstance(fixes, list) else [fixes or {}]):
                fix_nodes += list(blk.get("nodes") or [])
            extra = [n for n in fix_nodes if n not in allow]
            if extra:
                problems.append("扭转 fix 里出现不属于座点/前中点的节点 %r" % extra)
            extra = [d.get("node") for d in (c.get("load") or []) if d.get("node") not in seats]
            if extra:
                problems.append("扭转 load 用了非座点 %r（plan 只钉了四个座点）" % extra)
            if case.get("measure_mode") != "master_node":
                problems.append("现有 DSA 仓库脚本未实现 spec_100mm 响应，需先验证响应实现")
            arm = case.get("arm_mm")
            if arm is not None:
                expected_fix = {seats[2]: set("123456"), seats[3]: set("123456"),
                                case["front_mid"]: {"3"}}
                actual_fix = {}
                for blk in (fixes if isinstance(fixes, list) else [fixes or {}]):
                    for node in blk.get("nodes") or []:
                        actual_fix.setdefault(node, set()).update(str(blk.get("dof", "123456")))
                if actual_fix != expected_fix:
                    problems.append("DSA fix 必须为后两座 123456 + 前中点 3，与 G0 一致")
                if c.get("arm_mm") is None or not math.isclose(float(c["arm_mm"]), arm, rel_tol=1e-5):
                    problems.append("DSA arm_mm 与 plan 力臂不一致")
                force = case["moment_Nm"] * 1000.0 / arm
                expected_loads = {seats[0]: -force, seats[1]: force}
                loads = c.get("load") or []
                if len(loads) != 2 or {ld.get("node") for ld in loads} != set(expected_loads):
                    problems.append("DSA load 必须是两前座上的一对垂向力")
                elif any(not math.isclose(float(ld.get("fz", 0)), expected_loads[ld["node"]], rel_tol=1e-5)
                         or float(ld.get("fx", 0)) != 0 or float(ld.get("fy", 0)) != 0
                         or int(ld.get("cid", 0)) != 0 for ld in loads):
                    problems.append("DSA load 大小/方向与 plan 扭矩和力臂不一致")
            else:
                print("WARNING 旧 plan 缺 arm_mm：仅检查节点集合，须独立核对约束、力臂和扭矩")

    if a.overlay_config:
        cfg = json.load(open(a.overlay_config, encoding="utf-8"))
        checked += 1
        if not _same_path(cfg.get("model"), plan["model"]):
            problems.append("overlay model 与 plan 不是同一文件")
        if cfg.get("units") != plan["units"] or cfg.get("target_subcase") != plan.get("target_subcase", 1):
            problems.append("overlay units 或 target_subcase 与 plan 不一致")
        mom = cfg.get("moment_Nm")
        if mom is None or abs(float(mom) - float(case["moment_Nm"])) > 1e-6 * max(
                1.0, float(case["moment_Nm"])):
            problems.append("overlay moment_Nm=%r != plan 扭矩 %r"
                            % (mom, case["moment_Nm"]))
        cand = {c["pid"] for c in (plan["stages"].get("g1") or {}).get("candidates") or []}
        if cand:
            extra = [p for p in (cfg.get("pids") or []) if int(p) not in cand]
            if extra:
                problems.append("overlay pids %r 里有 G1 候选之外的件" % extra)
        planned_pids = (plan["stages"].get("g2") or {}).get("pids")
        if cfg.get("selection") != "pids" or not cfg.get("pids") or (
            planned_pids and set(cfg["pids"]) != set(planned_pids)
        ):
            problems.append("overlay 设计域与 plan 记录的 PID 子集不一致")
        budget = cfg.get("budget") or {}
        kg = budget.get("mass_kg_target")
        if kg is None or "volume_fraction" in budget or "volume_fraction" in cfg:
            problems.append("overlay 必须只传 plan 的 kg 预算，由 build_overlay 折算体积分数")
        elif abs(float(kg) - float(plan["budget_kg"])) > 1e-6:
            problems.append("overlay 预算 %.3f kg != plan %.3f kg"
                            % (float(kg), float(plan["budget_kg"])))

    if not checked:
        die("至少要给 --dsa-config 或 --overlay-config 之一")

    if problems:
        for p in problems:
            print("FAIL " + p)
        print("\n口径不一致：先对齐再跑求解，否则结果看着合理却已偏。")
        return 1
    print("口径一致（%d 份 config 与 plan.json 比对通过）" % checked)
    return 0


def cmd_gate(a):
    plan = load_plan(a.plan)
    rows, bad = [], 0
    b = plan["baseline"]
    if a.stage in ("g0", "all"):
        ok = bool(b.get("k_t0")) and not b.get("conflict")
        rows.append(("G0 基线", ok, "K=%.0f %s%s" % (b.get("k_t0") or 0, b.get("source") or "-",
                                                  "（compliance/KTOR 冲突）" if b.get("conflict") else "")))
        bad += 0 if ok else 1
    if a.stage in ("g1", "all"):
        g1 = plan["stages"].get("g1") or {}
        ok = g1.get("status") == "done" and len(g1.get("candidates") or []) > 0
        note = "%d 件，k0=%s" % (len(g1.get("candidates") or []), g1.get("k0"))
        if ok and not g1.get("baseline_checked"):
            # 「选出了件」不等于「选对了」：K0 与 G0 没核对过，排序本身就不可比
            ok = False
            note += "（未核对基线一致性：%s）" % "；".join(
                g1.get("unverified") or ["旧 plan 无此记录，重跑 candidates"])
        rows.append(("G1 候选件", ok, note))
        bad += 0 if ok else 1
    if a.stage in ("g2", "all"):
        g2 = plan["stages"].get("g2") or {}
        ok = g2.get("status") in ("config_ready", "done")
        converged = bool(g2.get("converged"))
        rows.append(("G2 叠层布局", ok,
                     "config=%s mode=%s 收敛=%s" % (g2.get("config"), g2.get("mode"), converged)))
        if ok and not converged:
            rows.append(("G2 结论可用性", False,
                         "未收敛/未复算：只能用于筛选，不能写刚度提升"))
            bad += 1
        bad += 0 if ok else 1

    print("%-14s %-4s %s" % ("阶段", "", "说明"))
    for name, ok, note in rows:
        print("%-14s %-4s %s" % (name, "PASS" if ok else "FAIL", note))
    return 1 if any(not ok for _n, ok, _x in rows) else 0


def cmd_report(a):
    plan = load_plan(a.plan)
    b, g1, g2 = plan["baseline"], plan["stages"].get("g1") or {}, plan["stages"].get("g2") or {}
    L = ["# BIW 刚度优化流程报告", "",
         "| 项 | 值 |", "|---|---|",
         "| 项目 | %s |" % plan.get("project"),
         "| 模型 | `%s` |" % os.path.basename(plan["model"]),
         "| 扭矩 | %.0f N·m |" % plan["case"]["moment_Nm"],
         "| 座点 | %s |" % ", ".join(str(s) for s in plan["case"]["seats"]),
         "| 质量预算 | %.2f kg |" % plan["budget_kg"],
         "| 基线 K | %s |" % ("%.0f N·m/deg（%s）" % (b["k_t0"], b.get("source"))
                              if b.get("k_t0") is not None else "未测"),
         "| 版本 | %s |" % (plan.get("provenance", {}).get("git") or "未记录"),
         "", "## G1 候选件", ""]
    cands = g1.get("candidates") or []
    if cands:
        L += ["| PID | 料厚 mm | dK/dt (N·m/deg/mm) | dK/dm (N·m/deg/kg) |", "|---|---|---|---|"]
        L += ["| %d | %.2f | %+.1f | %+.1f |" % (c["pid"], c["t"], c["dK"], c["dK_per_kg"])
              for c in cands]
    else:
        L.append("_未完成_")

    L += ["", "## G2 叠层布局", ""]
    if g2.get("status") in (None, "pending"):
        L.append("_未开始_")
    else:
        L += ["- config：`%s`" % os.path.basename(g2.get("config") or "-"),
              "- 模式：%s，预算 %.2f kg" % (g2.get("mode"), g2.get("budget_kg") or plan["budget_kg"]),
              "- 收敛：%s" % ("是" if g2.get("converged") else "**否**")]
        if g2.get("k_final") is not None:
            L.append("- K：%.0f -> %.0f N·m/deg（%s 轮，判定方式 %s）"
                     % (g2.get("k_first") or 0, g2["k_final"],
                        g2.get("n_rounds") or g2.get("iterations") or "-",
                        g2.get("converged_via") or "-"))
        for w in (g2.get("why") or []):
            L.append("- 判据：%s" % w)

    L += ["", "## 结论可用性", ""]
    if not cands:
        L.append("候选件都没选出来，不构成任何结论。")
    elif not g2.get("converged"):
        L.append("本流程只完成到「候选件 + 布局（未收敛/未复算）」。"
                 "**不得**据此写「扭转刚度提升 X%」：叠层模型面内高估、面外缺平行轴，"
                 "方向不确定，增益必须做 G3（真实加强板 + 厚度偏置 + 焊点）复算。")
    else:
        L.append("G2 已收敛；K 仍为叠层模型估计值，正式结论以 G3 复算为准。")
    L += ["", "G3（真实加强板 + 焊点建模）不在本技能范围内。", ""]
    open(a.out, "w", encoding="utf-8").write("\n".join(L))
    print("report -> %s" % a.out)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)

    p = sub.add_parser("init", help="写 plan.json（G0 口径）")
    p.add_argument("--out", required=True)
    p.add_argument("--model", required=True)
    p.add_argument("--project", default="BIW")
    p.add_argument("--moment", type=float, default=2000.0)
    p.add_argument("--seats", required=True, help="前左,前右,后左,后右")
    p.add_argument("--front-mid", type=int, required=True)
    p.add_argument("--arm-mm", type=float, default=None, help="G0 前两座 Y 间距，启用完整 071 主节点口径校验")
    p.add_argument("--budget-kg", type=float, required=True)
    p.add_argument("--measure-mode", default="master_node", choices=("master_node", "spec_100mm"))
    p.add_argument("--solver", default="optistruct")
    p.set_defaults(func=cmd_init)

    p = sub.add_parser("baseline", help="从 .out 读基线 K（G0 门禁）")
    p.add_argument("--plan", required=True)
    p.add_argument("--out-file", required=True)
    p.add_argument("--k-source", default="auto", choices=("auto", "compliance", "ktor"))
    p.set_defaults(func=cmd_baseline)

    p = sub.add_parser("candidates", help="从 sens_rank.csv 选候选件（G1 门禁）")
    p.add_argument("--plan", required=True)
    p.add_argument("--sens", required=True)
    p.add_argument("--meta", default=None)
    p.add_argument("--top", type=int, default=6)
    p.add_argument("--allow-negative", action="store_true")
    p.add_argument("--allow-unverified", action="store_true",
                   help="缺 k0/基线时仍选件（gate 会一直标红）")
    p.set_defaults(func=cmd_candidates)

    p = sub.add_parser("overlay-config", help="按候选 PID + kg 预算生成叠层 config")
    p.add_argument("--plan", required=True)
    p.add_argument("--out-config", required=True)
    p.add_argument("--mode", default="quick", choices=("quick", "final"))
    p.add_argument("--thickness", type=float, default=0.8)
    p.add_argument("--mindim", type=float, default=20.0)
    p.add_argument("--pids", default=None, help="G1 候选中已复核的 PID 子集（逗号分隔）")
    p.set_defaults(func=cmd_overlay_config)

    p = sub.add_parser("g2-done", help="把 postprocess 迭代史写回 plan，判定 G2 收敛")
    p.add_argument("--plan", required=True)
    p.add_argument("--post", default=None,
                   help="postprocess.py 的 --json 输出（含 history）；拿不到就不许 auto")
    p.add_argument("--converged", default="auto", choices=("auto", "yes", "no"))
    p.add_argument("--tol", type=float, default=0.005,
                   help="末两轮 K 与体积分数的相对变化上限（默认 0.5%%）")
    p.set_defaults(func=cmd_g2_done)

    p = sub.add_parser("check-config", help="校验配置文件与 plan 的口径是否一致")
    p.add_argument("--plan", required=True)
    p.add_argument("--dsa-config", default=None)
    p.add_argument("--overlay-config", default=None)
    p.set_defaults(func=cmd_check_config)

    p = sub.add_parser("gate", help="复核阶段门禁")
    p.add_argument("--plan", required=True)
    p.add_argument("--stage", default="all", choices=("g0", "g1", "g2", "all"))
    p.set_defaults(func=cmd_gate)

    p = sub.add_parser("report", help="汇总 markdown")
    p.add_argument("--plan", required=True)
    p.add_argument("--out", required=True)
    p.set_defaults(func=cmd_report)

    a = ap.parse_args(argv)
    return a.func(a)


if __name__ == "__main__":
    sys.exit(main())
