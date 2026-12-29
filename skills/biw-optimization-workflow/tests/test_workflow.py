"""Offline tests for biw-optimization-workflow (no ANSA, no OptiStruct, no licence).

The orchestration layer owns no physics. What is pinned here is the part that can
rot silently if it is wrong:

  * G0 must read the *same* baseline the two skills will use — compliance
    (`K = T²/(2C)`) and the `KTOR` equation must agree, and a disagreement is a
    failed gate, not a warning;
  * G1 must refuse a candidate list whose DSA baseline is more than 1 % away from
    G0 (different clamps/measure points/torque), and must drop parts whose dK is
    not positive unless explicitly forced;
  * G2's config may only carry the `kg` budget — the volume-fraction conversion
    belongs to build_overlay.py, which knows the area and the density;
  * the report must never claim a stiffness gain when G2 is not converged: the
    overlay model is面内偏高 / 面外偏低, so the direction of the error is unknown.

    python skills/biw-optimization-workflow/tests/test_workflow.py
"""
from __future__ import annotations

import csv
import importlib.util
import io
import json
import sys
import tempfile
from contextlib import redirect_stdout
from pathlib import Path

ROOT = Path(__file__).resolve().parents[3]
SCRIPTS = ROOT / "skills" / "biw-optimization-workflow" / "scripts"
FAIL: list[str] = []
TOTAL = [0]


def load(name):
    spec = importlib.util.spec_from_file_location(name.replace(".py", ""), SCRIPTS / name)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check(name, cond, detail=""):
    TOTAL[0] += 1
    if cond:
        print("  ok   %s" % name)
    else:
        print("  FAIL %s%s" % (name, ("  [" + str(detail) + "]") if detail else ""))
        FAIL.append(name)


def run(fn, argv):
    buf = io.StringIO()
    try:
        with redirect_stdout(buf):
            rc = fn(argv)
        return rc, buf.getvalue(), None
    except SystemExit as e:
        return None, buf.getvalue(), str(e)


OUT_COMPLIANCE = """\
  Total # of Degrees of Freedom        :   8583608
 Volume                              =  1.23456E+07   Mass     =  3.93900E-01
 Subcase   Compliance     Epsilon
       1  3.452497E+03 -3.228330E-10
"""

OUT_KTOR = """\
      20 EQATN KTOR              1       --    --   5.792900E+08  >  5.700000E+08  0.0 A
"""


def write_sens(tmp, k0=10111.0, tag=""):
    p = Path(tmp) / ("sens%s.csv" % tag)
    with open(p, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["desvar", "pid", "t", "dK_Nmdeg_per_mm", "dK_per_kg"])
        w.writerow([1, 10, 1.2, 100.0, 10.0])
        w.writerow([2, 20, 1.5, 50.0, 40.0])
        w.writerow([3, 30, 1.0, -30.0, -5.0])
    m = Path(tmp) / ("meta%s.json" % tag)
    m.write_text(json.dumps({"k0": k0, "n_dv": 3, "comp_sign": 1.0}), encoding="utf-8")
    return p, m


def init_plan(tmp, plan=None):
    pl = load("plan.py")
    path = Path(tmp) / "plan.json"
    rc, out, err = run(pl.main, ["init", "--out", str(path),
                                 "--model", str(Path(tmp) / "BIW.nas"),
                                 "--project", "fixture",
                                 "--moment", "2000",
                                 "--seats", "11,12,13,14",
                                 "--front-mid", "15",
                                 "--arm-mm", "2000",
                                 "--budget-kg", "3.0"])
    return pl, path, rc, err


def test_init(tmp):
    pl, path, rc, err = init_plan(tmp)
    check("init 退出码 0", rc == 0, (rc, err))
    p = json.loads(path.read_text(encoding="utf-8"))
    check("plan schema=1", p["schema"] == 1, p.get("schema"))
    check("四个座点写进去了", p["case"]["seats"] == [11, 12, 13, 14], p["case"]["seats"])
    check("预算与扭矩写进去了", p["budget_kg"] == 3.0 and p["case"]["moment_Nm"] == 2000.0)
    check("provenance 记了时间与 git",
          bool(p["provenance"]["created"]) and "git" in p["provenance"], p["provenance"])
    check("两个阶段初始 pending",
          p["stages"]["g1"]["status"] == "pending" and p["stages"]["g2"]["status"] == "pending")

    rc2, _o, err2 = run(pl.main, ["init", "--out", str(Path(tmp) / "p2.json"),
                                  "--model", "x.nas", "--seats", "1,2", "--front-mid", "3",
                                  "--budget-kg", "1"])
    check("座点不足 4 个时拒绝", rc2 is None and "4 个" in (err2 or ""), err2)


def test_baseline(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "torsion.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    rc, out, err = run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    p = json.loads(path.read_text(encoding="utf-8"))
    check("compliance 基线可读", rc == 0, (rc, err))
    check("K = T²/(2C) ≈ 10111 N·m/deg", abs(p["baseline"]["k_t0"] - 10111) < 5,
          p["baseline"]["k_t0"])
    check("来源记为 compliance", p["baseline"]["source"] == "compliance")
    check("DOF 一并记下", p["baseline"]["dof"] == 8583608, p["baseline"]["dof"])
    check("完整求解器质量由 t 换成 kg", abs(p["baseline"]["mass_total"] - 393.9) < 1e-6,
          p["baseline"].get("mass_total"))

    pl2, path2, _rc2, _e2 = init_plan(tmp, None) if False else (pl, Path(tmp) / "plan2.json", 0, None)
    run(pl.main, ["init", "--out", str(path2), "--model", str(Path(tmp) / "B.nas"),
                  "--seats", "1,2,3,4", "--front-mid", "5", "--budget-kg", "2"])
    outk = Path(tmp) / "sens.out"
    outk.write_text(OUT_KTOR, encoding="utf-8")
    rc3, _o3, err3 = run(pl.main, ["baseline", "--plan", str(path2), "--out-file", str(outk)])
    p2 = json.loads(path2.read_text(encoding="utf-8"))
    check("KTOR 基线可读且换算一致", rc3 == 0 and abs(p2["baseline"]["k_t0"] - 10111) < 5,
          (rc3, err3, p2["baseline"].get("k_t0")))

    bad = Path(tmp) / "empty.out"
    bad.write_text("no results here\n", encoding="utf-8")
    rc4, _o4, err4 = run(pl.main, ["baseline", "--plan", str(path2), "--out-file", str(bad)])
    check("读不到 K 时报错", rc4 is None and "没读到" in (err4 or ""), err4)
    bad.write_text("unrelated table\n1 123.0 1.0\n", encoding="utf-8")
    rc5, _, err5 = run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(bad)])
    check("不从无表头的数值行猜 compliance", rc5 is None and "没读到" in (err5 or ""), err5)


def test_candidates(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, meta = write_sens(tmp)
    rc, out, err = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                                 "--meta", str(meta), "--top", "2"])
    p = json.loads(path.read_text(encoding="utf-8"))
    g1 = p["stages"]["g1"]
    check("候选件选择成功", rc == 0, (rc, err))
    check("按 |dK|/kg 排序且只取 2 件", [c["pid"] for c in g1["candidates"]] == [20, 10],
          g1["candidates"])
    check("dK<0 的件计入 negative_filtered", g1["negative_filtered"] == 1 and g1["zero_filtered"] == 0,
          (g1["negative_filtered"], g1.get("zero_filtered")))
    check("negative_pids 只记真正为负的件", g1.get("negative_pids") == [30], g1.get("negative_pids"))
    # dK == 0.0 must be counted as zero-filtered, not as a negative sensitivity
    sens_z = Path(tmp) / "sens_zero.csv"
    with open(sens_z, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["desvar", "pid", "t", "dK_Nmdeg_per_mm", "dK_per_kg"])
        w.writerow([1, 10, 1.2, 100.0, 10.0])
        w.writerow([2, 20, 1.5, 50.0, 40.0])
        w.writerow([3, 30, 1.0, 0.0, 0.0])
    rc_z, _oz, err_z = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens_z),
                                     "--meta", str(meta), "--top", "2"])
    g1z = json.loads(path.read_text(encoding="utf-8"))["stages"]["g1"]
    check("dK==0.0 计入 zero_filtered 而非负灵敏度",
          rc_z == 0 and g1z["zero_filtered"] == 1 and g1z["negative_filtered"] == 0 and g1z.get("zero_pids") == [30],
          (rc_z, err_z, g1z.get("zero_filtered"), g1z.get("negative_filtered"), g1z.get("zero_pids")))

    # 基线对不上（5%）→ 拒绝而不是"继续选"
    sens2, meta2 = write_sens(tmp, k0=10111 * 1.05, tag="2")
    rc2, _o2, err2 = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens2),
                                   "--meta", str(meta2), "--top", "2"])
    check("DSA 基线偏离 G0 >1% 时拒绝", rc2 is None and "相差" in (err2 or ""), err2)

    # 全部 dK<=0 → 默认拒绝（符号问题），--allow-negative 才继续
    sens3 = Path(tmp) / "neg.csv"
    with open(sens3, "w", newline="", encoding="utf-8") as fh:
        w = csv.writer(fh)
        w.writerow(["desvar", "pid", "t", "dK_Nmdeg_per_mm", "dK_per_kg"])
        w.writerow([1, 10, 1.2, -100.0, -10.0])
        w.writerow([2, 20, 1.5, -50.0, -5.0])
    rc3, _o3, err3 = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens3),
                                   "--meta", str(meta), "--top", "2"])
    check("全负 dK 默认拒绝", rc3 is None and "dK>0" in (err3 or ""), err3)


def test_overlay_config(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, meta = write_sens(tmp)
    run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                  "--meta", str(meta), "--top", "2"])
    occ = Path(tmp) / "overlay.json"
    rc, _o, err = run(pl.main, ["overlay-config", "--plan", str(path), "--out-config", str(occ),
                                "--mode", "final"])
    cfg = json.loads(occ.read_text(encoding="utf-8"))
    check("overlay config 生成", rc == 0 and occ.exists(), (rc, err))
    check("selection=pids 且只带候选件", cfg["selection"] == "pids" and cfg["pids"] == [20, 10],
          cfg.get("pids"))
    check("预算以 kg 传递（体积分数由 overlay 自己折算）",
          cfg["budget"]["mass_kg_target"] == 3.0 and "volume_fraction" not in cfg["budget"],
          cfg["budget"])
    check("模式传下去", cfg["mode"] == "final")
    p = json.loads(path.read_text(encoding="utf-8"))
    check("plan 记下 G2 config", p["stages"]["g2"]["status"] == "config_ready"
          and p["stages"]["g2"]["config"].endswith("overlay.json"), p["stages"]["g2"])
    rc2, _, err2 = run(pl.main, ["overlay-config", "--plan", str(path), "--out-config", str(occ),
                                  "--pids", "10"])
    subset = json.loads(occ.read_text(encoding="utf-8"))
    check("允许 G1 已复核的设计域子集", rc2 == 0 and subset["pids"] == [10], err2)
    rc3, _, err3 = run(pl.main, ["overlay-config", "--plan", str(path), "--out-config", str(occ),
                                  "--pids", "999"])
    check("拒绝未经 G1 选择的子集", rc3 is None and "子集" in err3, err3)


def test_gate_and_report(tmp):
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, meta = write_sens(tmp)
    run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                  "--meta", str(meta), "--top", "2"])
    occ = Path(tmp) / "overlay.json"
    run(pl.main, ["overlay-config", "--plan", str(path), "--out-config", str(occ)])

    rc, out, _e = run(pl.main, ["gate", "--plan", str(path), "--stage", "g1"])
    check("G1 门禁通过", rc == 0, (rc, out))
    rc2, out2, _e2 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g2"])
    check("G2 未收敛时门禁失败", rc2 == 1 and "不能写刚度提升" in out2, (rc2, out2))

    p = json.loads(path.read_text(encoding="utf-8"))
    p["baseline"]["conflict"] = True
    path.write_text(json.dumps(p), encoding="utf-8")
    rc3, out3, _e3 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g0"])
    check("基线冲突时 G0 失败", rc3 == 1 and "FAIL" in out3, out3)

    rep = Path(tmp) / "report.md"
    run(pl.main, ["report", "--plan", str(path), "--out", str(rep)])
    md = rep.read_text(encoding="utf-8")
    check("报告列出候选件", "| 20 |" in md and "| 10 |" in md, md[:400])
    check("未收敛时不写刚度提升", "不得" in md and "提升 X%" in md, md[-400:])
    import re as _re
    m = _re.search(r"\| 基线 K \| ([0-9]+)", md)
    check("报告记录基线 K（与 G0 一致）", m and abs(int(m.group(1)) - 10111) <= 5,
          m.group(1) if m else md[:200])


def write_post(tmp, ks, volfrac=0.05, name="post.json"):
    """postprocess.py --json 的最小等价物：history 是它的真实结构。"""
    hist = [dict(iter=i + 1, compliance=1e4 / k, volfrac=volfrac, K_Nm_per_deg=k)
            for i, k in enumerate(ks)]
    p = Path(tmp) / name
    p.write_text(json.dumps(dict(iteration=len(ks), design_elements=100,
                                 history=hist), ensure_ascii=False), encoding="utf-8")
    return p


def reach_g2(tmp):
    """init → baseline → candidates → overlay-config，停在 config_ready。"""
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, meta = write_sens(tmp)
    run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                  "--meta", str(meta), "--top", "2"])
    occ = Path(tmp) / "overlay.json"
    run(pl.main, ["overlay-config", "--plan", str(path), "--out-config", str(occ)])
    return pl, path, occ


def test_g2_done(tmp):
    pl, path, _occ = reach_g2(tmp)

    # 没有迭代史就不许 auto —— 「没数据」不等于「收敛」
    rc, _o, err = run(pl.main, ["g2-done", "--plan", str(path)])
    check("无迭代史时 auto 拒绝而不是当收敛", rc is None and "3 轮" in (err or ""), err)

    # 只有 2 轮也不行
    short = write_post(tmp, [1000.0, 1005.0], name="short.json")
    rc, _o, err = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(short)])
    check("迭代史不足 3 轮时拒绝", rc is None and "3 轮" in (err or ""), err)

    # 收敛：末两轮 K 变化 0.4% < 0.5%
    ok = write_post(tmp, [1000.0, 2000.0, 2008.0], name="ok.json")
    rc, out, err = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(ok)])
    p = json.loads(path.read_text(encoding="utf-8"))
    check("收敛时 g2-done 退出码 0", rc == 0, (rc, err))
    check("converged 写回 plan", p["stages"]["g2"]["converged"] is True, p["stages"]["g2"])
    check("K 曲线首末被记下", abs(p["stages"]["g2"]["k_first"] - 1000) < 1
          and abs(p["stages"]["g2"]["k_final"] - 2008) < 1, p["stages"]["g2"])
    check("判定依据写进 why",
          any("轮" in w and "K 变化" in w and "体积分数变化" in w
              for w in p["stages"]["g2"]["why"]), p["stages"]["g2"].get("why"))
    rc2, out2, _e2 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g2"])
    check("收敛后 G2 门禁通过", rc2 == 0 and "FAIL" not in out2, (rc2, out2))

    rep = Path(tmp) / "rep.md"
    run(pl.main, ["report", "--plan", str(path), "--out", str(rep)])
    md = rep.read_text(encoding="utf-8")
    check("报告写出 K 曲线与轮次", "1000 -> 2008" in md and "3 轮" in md, md[-500:])
    check("收敛后仍声明以 G3 为准", "G3" in md, md[-300:])

    # 发散：K 跳 3.3% → 落回未收敛，门禁重新失败（不能因为跑过一遍就变成通过）
    bad = write_post(tmp, [1000.0, 3000.0, 3100.0], name="bad.json")
    rc3, _o3, _e3 = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(bad)])
    p3 = json.loads(path.read_text(encoding="utf-8"))
    check("发散时 g2-done 返回 1", rc3 == 1, rc3)
    check("同一份 plan 可被改判为未收敛", p3["stages"]["g2"]["converged"] is False,
          p3["stages"]["g2"])
    rc4, out4, _e4 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g2"])
    check("改判后 G2 门禁重新失败", rc4 == 1 and "不能写刚度提升" in out4, (rc4, out4))

    # 放宽阈值后同一份样本判定为收敛
    rc5, _o5, _e5 = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(bad),
                                  "--tol", "0.05"])
    check("--tol 可放宽，同一份样本改判收敛", rc5 == 0, rc5)

    # 人工判定：允许，但必须留下「未经迭代史校验」的痕迹
    rc6, out6, _e6 = run(pl.main, ["g2-done", "--plan", str(path), "--converged", "yes"])
    p6 = json.loads(path.read_text(encoding="utf-8"))
    check("人工 yes 可绕过迭代史", rc6 == 0, rc6)
    check("人工判定留下未校验标记",
          any("未经迭代史校验" in w for w in p6["stages"]["g2"]["why"]),
          p6["stages"]["g2"].get("why"))


def test_check_config(tmp):
    pl, path, occ = reach_g2(tmp)
    p = json.loads(path.read_text(encoding="utf-8"))

    # 口径一致：overlay config 由 plan 生成，理应全过
    rc, out, err = run(pl.main, ["check-config", "--plan", str(path),
                                 "--overlay-config", str(occ)])
    check("plan 生成的 overlay config 口径一致", rc == 0, (rc, out, err))

    # DSA config：正确的一份
    good = dict(model=str(Path(tmp) / "BIW.nas"), cases=[dict(
        type="torsion", fix=[{"nodes": [13, 14], "dof": "123456"},
                             {"nodes": [15], "dof": "3"}], arm_mm=2000.0,
        load=[{"node": 11, "fz": -1000.0}, {"node": 12, "fz": 1000.0}],
        measure={"fl": 11, "fr": 12, "rl": 13, "rr": 14})])
    g = Path(tmp) / "dsa_good.json"
    g.write_text(json.dumps(good), encoding="utf-8")
    rc, out, err = run(pl.main, ["check-config", "--plan", str(path), "--dsa-config", str(g)])
    check("同序座点的 DSA config 通过", rc == 0, (rc, out, err))

    for label, change in (
        ("缺前中点约束", {"fix": [{"nodes": [13, 14], "dof": "123456"}]}),
        ("力臂有误", {"arm_mm": 1800.0}),
        ("实际加载扭矩有误", {"load": [{"node": 11, "fz": -950.0}, {"node": 12, "fz": 950.0}]}),
    ):
        changed = json.loads(json.dumps(good))
        changed["cases"][0].update(change)
        g.write_text(json.dumps(changed), encoding="utf-8")
        rc, out, err = run(pl.main, ["check-config", "--plan", str(path), "--dsa-config", str(g)])
        check(label + "被拒", rc == 1, (out, err))

    # 左右对调 —— 1% 的 K 门禁抓不到，这里必须抓
    flipped = json.loads(json.dumps(good))
    flipped["cases"][0]["measure"] = {"fl": 12, "fr": 11, "rl": 13, "rr": 14}
    f = Path(tmp) / "dsa_flip.json"
    f.write_text(json.dumps(flipped), encoding="utf-8")
    rc, out, _e = run(pl.main, ["check-config", "--plan", str(path), "--dsa-config", str(f)])
    check("fl/fr 对调被拒并说明会让 K 变负", rc == 1 and "变负" in out, out)

    # 模型不是同一个文件
    other = json.loads(json.dumps(good))
    other["model"] = str(Path(tmp) / "OTHER.nas")
    o = Path(tmp) / "dsa_other.json"
    o.write_text(json.dumps(other), encoding="utf-8")
    rc, out, _e = run(pl.main, ["check-config", "--plan", str(path), "--dsa-config", str(o)])
    check("不同模型文件被拒", rc == 1 and "不是同一文件" in out, out)

    # load 用了座点之外的节点
    stray = json.loads(json.dumps(good))
    stray["cases"][0]["load"].append({"node": 999, "fz": 1.0})
    s = Path(tmp) / "dsa_stray.json"
    s.write_text(json.dumps(stray), encoding="utf-8")
    rc, out, _e = run(pl.main, ["check-config", "--plan", str(path), "--dsa-config", str(s)])
    check("load 出现非座点被拒", rc == 1 and "非座点" in out, out)

    # overlay：扭矩被手改成 1500
    cfg = json.loads(occ.read_text(encoding="utf-8"))
    cfg["moment_Nm"] = 1500.0
    m = Path(tmp) / "ov_moment.json"
    m.write_text(json.dumps(cfg, ensure_ascii=False), encoding="utf-8")
    rc, out, _e = run(pl.main, ["check-config", "--plan", str(path), "--overlay-config", str(m)])
    check("overlay 扭矩与 plan 不符被拒", rc == 1 and "moment_Nm" in out, out)

    # overlay：预算被手改
    cfg2 = json.loads(occ.read_text(encoding="utf-8"))
    cfg2["budget"]["mass_kg_target"] = 9.9
    b = Path(tmp) / "ov_budget.json"
    b.write_text(json.dumps(cfg2, ensure_ascii=False), encoding="utf-8")
    rc, out, _e = run(pl.main, ["check-config", "--plan", str(path), "--overlay-config", str(b)])
    check("overlay 预算与 plan 不符被拒", rc == 1 and "预算" in out, out)

    # overlay：塞进 G1 之外的 PID
    cfg3 = json.loads(occ.read_text(encoding="utf-8"))
    cfg3["pids"] = list(cfg3["pids"]) + [777]
    d = Path(tmp) / "ov_pid.json"
    d.write_text(json.dumps(cfg3, ensure_ascii=False), encoding="utf-8")
    rc, out, _e = run(pl.main, ["check-config", "--plan", str(path), "--overlay-config", str(d)])
    check("overlay 引入非候选 PID 被拒", rc == 1 and "候选之外" in out, out)

    for label, change in (
        ("overlay 换模型", {"model": "other.fem"}),
        ("overlay 换工况", {"target_subcase": 2}),
        ("overlay 缺预算", {"budget": {}}),
        ("overlay 偷换体积约束", {"budget": {"mass_kg_target": 3.0, "volume_fraction": 0.1}}),
    ):
        changed = json.loads(occ.read_text(encoding="utf-8"))
        changed.update(change)
        d.write_text(json.dumps(changed), encoding="utf-8")
        rc, out, err = run(pl.main, ["check-config", "--plan", str(path), "--overlay-config", str(d)])
        check(label + "被拒", rc == 1, (out, err))

    # 两份都不给 → 报错，不能静默通过
    rc, _o, err = run(pl.main, ["check-config", "--plan", str(path)])
    check("两份 config 都不给时报错", rc is None and "至少要给" in (err or ""), err)

    check("plan 未被 check-config 改动", json.loads(path.read_text(encoding="utf-8")) == p)


def test_g2_done_guards(tmp):
    """收敛判据不能把「没有体积分数」当成「体积分数稳定」。"""
    pl, path, _occ = reach_g2(tmp)

    # 有 3 轮 K、但只有 1 轮 volfrac → 旧逻辑 dv 默认 0.0，会把「没数据」判成收敛
    hist = [dict(iter=1, compliance=1.0, volfrac=0.1, K_Nm_per_deg=1000.0),
            dict(iter=2, compliance=1.0, volfrac=None, K_Nm_per_deg=2000.0),
            dict(iter=3, compliance=1.0, volfrac=None, K_Nm_per_deg=2005.0)]
    p1 = Path(tmp) / "one_vf.json"
    p1.write_text(json.dumps({"iteration": 3, "history": hist}), encoding="utf-8")
    rc, _o, err = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(p1)])
    check("体积分数只有 1 轮时拒绝（不当作稳定）",
          rc is None and "体积分数历史不足两轮" in (err or ""), err)

    # 完全不给 volfrac 同样拒绝
    hist2 = [{k: v for k, v in r.items() if k != "volfrac"} for r in hist]
    p2 = Path(tmp) / "no_vf.json"
    p2.write_text(json.dumps({"iteration": 3, "history": hist2}), encoding="utf-8")
    rc2, _o2, err2 = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(p2)])
    check("完全没有体积分数时拒绝", rc2 is None and "体积分数历史不足两轮" in (err2 or ""), err2)

    # 末两轮迭代号不连续 → 拒绝（history 缺轮）
    gap = [dict(iter=1, compliance=1.0, volfrac=0.1, K_Nm_per_deg=1000.0),
           dict(iter=8, compliance=1.0, volfrac=0.1, K_Nm_per_deg=2000.0),
           dict(iter=12, compliance=1.0, volfrac=0.1, K_Nm_per_deg=2005.0)]
    p3 = Path(tmp) / "gap.json"
    p3.write_text(json.dumps({"iteration": 12, "history": gap}), encoding="utf-8")
    rc3, _o3, err3 = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(p3)])
    check("末两轮迭代号不连续时拒绝",
          rc3 is None and "迭代号不连续" in (err3 or ""), err3)

    # 同一对轮次上算两个指标：K 不变但体积分数在跳 → 判未收敛
    jump = [dict(iter=1, compliance=1.0, volfrac=0.10, K_Nm_per_deg=1000.0),
            dict(iter=2, compliance=1.0, volfrac=0.20, K_Nm_per_deg=2000.0),
            dict(iter=3, compliance=1.0, volfrac=0.15, K_Nm_per_deg=2000.0)]
    p4 = Path(tmp) / "jump.json"
    p4.write_text(json.dumps({"iteration": 3, "history": jump}), encoding="utf-8")
    rc4, _o4, _e4 = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(p4)])
    pp = json.loads(path.read_text(encoding="utf-8"))
    check("K 不变但体积分数在跳 → 未收敛", rc4 == 1 and pp["stages"]["g2"]["converged"] is False,
          pp["stages"]["g2"])

    earlier = [dict(iter=1, volfrac=0.10, K_Nm_per_deg=1000.0),
               dict(iter=2, volfrac=0.10, K_Nm_per_deg=1000.0),
               dict(iter=3, volfrac=None, K_Nm_per_deg=1200.0)]
    p4.write_text(json.dumps({"iteration": 3, "history": earlier}), encoding="utf-8")
    rc5, _, err5 = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(p4)])
    check("不能跳过最后一轮缺失的体积分数", rc5 is None and "实际末两轮" in err5, err5)
    missing_k = [dict(iter=i, volfrac=0.10, K_Nm_per_deg=1000.0) for i in range(1, 4)]
    missing_k.append(dict(iter=4, volfrac=0.10, K_Nm_per_deg=None))
    p4.write_text(json.dumps({"iteration": 4, "history": missing_k}), encoding="utf-8")
    rc6, _, err6 = run(pl.main, ["g2-done", "--plan", str(path), "--post", str(p4)])
    check("不能跳过最后一轮缺失的刚度", rc6 is None and "实际末两轮" in err6, err6)


def test_g1_requires_baseline_check(tmp):
    """缺 k0 时选出了件 ≠ 选对了：G1 不能标记为通过。"""
    pl, path, _rc, _e = init_plan(tmp)
    outc = Path(tmp) / "t.out"
    outc.write_text(OUT_COMPLIANCE, encoding="utf-8")
    run(pl.main, ["baseline", "--plan", str(path), "--out-file", str(outc)])
    sens, _meta = write_sens(tmp)

    # meta 里没有 k0 → 默认拒绝
    bare = Path(tmp) / "nok0.json"
    bare.write_text(json.dumps({"n_dv": 3}), encoding="utf-8")
    rc, _o, err = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                                "--meta", str(bare), "--top", "2"])
    check("缺 k0 时默认拒绝选件", rc is None and "基线一致性没法核对" in (err or ""), err)
    check("拒绝时指明缺的是 k0", err and "k0" in err, err)

    # 显式 --allow-unverified → 允许，但记录未核对
    rc2, out2, _e2 = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens),
                                   "--meta", str(bare), "--top", "2",
                                   "--allow-unverified"])
    p = json.loads(path.read_text(encoding="utf-8"))
    check("显式放行后能选件", rc2 == 0, (rc2, out2[-300:]))
    check("放行时记 baseline_checked=False",
          p["stages"]["g1"]["baseline_checked"] is False, p["stages"]["g1"])
    check("放行时记下未核对原因",
          any("k0" in u for u in p["stages"]["g1"]["unverified"]),
          p["stages"]["g1"].get("unverified"))
    check("终端提示门禁会标红", "标红" in out2, out2[-300:])

    # gate 必须因此 FAIL —— 放行不等于通过
    rc3, out3, _e3 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g1"])
    check("未核对基线时 G1 门禁失败", rc3 == 1 and "未核对基线一致性" in out3, (rc3, out3))

    # 补上 k0 重跑 → 通过
    sens2, meta2 = write_sens(tmp, tag="2")
    rc4, _o4, _e4 = run(pl.main, ["candidates", "--plan", str(path), "--sens", str(sens2),
                                  "--meta", str(meta2), "--top", "2"])
    p4 = json.loads(path.read_text(encoding="utf-8"))
    check("补上 k0 后 baseline_checked=True",
          rc4 == 0 and p4["stages"]["g1"]["baseline_checked"] is True, p4["stages"]["g1"])
    rc5, _o5, _e5 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g1"])
    check("补上 k0 后 G1 门禁通过", rc5 == 0, rc5)

    # 旧 plan（无此字段）也要标红，而不是默默放过
    p6 = json.loads(path.read_text(encoding="utf-8"))
    del p6["stages"]["g1"]["baseline_checked"]
    path.write_text(json.dumps(p6), encoding="utf-8")
    rc6, out6, _e6 = run(pl.main, ["gate", "--plan", str(path), "--stage", "g1"])
    check("旧 plan 缺 baseline_checked 时标红", rc6 == 1 and "未核对" in out6, (rc6, out6))


def main():
    print("== test_workflow")
    tests = (test_init, test_baseline, test_candidates, test_overlay_config,
             test_gate_and_report, test_g2_done, test_check_config,
             test_g2_done_guards, test_g1_requires_baseline_check)
    for fn in tests:
        with tempfile.TemporaryDirectory() as tmp:
            try:
                fn(tmp)
            except Exception as e:
                check("%s 未抛异常" % fn.__name__, False, "%s: %s" % (type(e).__name__, e))
    print("\n%d checks, %d failed" % (TOTAL[0], len(FAIL)))
    return 1 if FAIL else 0


if __name__ == "__main__":
    sys.exit(main())
