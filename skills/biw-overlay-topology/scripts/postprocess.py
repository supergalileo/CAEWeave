#!/usr/bin/env python
"""叠层拓扑优化的结果后处理：`.dens` 密度 + `.out` 迭代史 → 布局与刚度。

输入
    --dens   OptiStruct `DENSITY(OPTI,DES,TOPO)` 生成的 ASCII `.dens`
    --out    同一次求解的 `.out`（取每轮 Objective Function / 体积分数）
    --deck   生成的拓扑 deck（用来算每个设计单元的面积、材料密度）
    --summary build_overlay.py 产出的 `*_summary.json`（知道 overlay 单元号区间）

输出
    CSV（eid,density,area_mm2,rho_t_mm3）、按阈值的保留面积/等效厚度/增重、
    每轮 compliance 折算的 K = T² / (2C)。

为什么是 K = T²/(2C)：纯扭工况下 OptiStruct 的 Compliance = ½F·u = ½Tθ，
所以 θ = 2C/T，K = T/θ = T²/(2C)。T 用 N·mm、结果换到 N·m/deg。
"""
import argparse
import csv
import json
import math
import os
import re
import sys

DEG_PER_RAD = math.pi / 180.0
ITER_RE = re.compile(r"^\s*ITERATION\s+(\d+)")
OBJ_RE = re.compile(r"Objective Function\s*\([^)]*\)\s*=\s*([-+0-9.Ee]+)")
VF_RE = re.compile(r"Design Volume Fraction\s*=\s*([-+0-9.Ee]+)\s+Mass\s*=\s*([-+0-9.Ee]+)")


def f8fields(s, n):
    return [s[i:i + 8] for i in range(0, 8 * n, 8)]


def num(tok):
    tok = tok.strip().replace("D", "E").replace("d", "e")
    if not tok:
        raise ValueError
    if "e" in tok or "E" in tok:
        return float(tok)
    m = re.search(r"(?<=[0-9])([+-][0-9]+)$", tok)
    return float(tok[:m.start()] + "e" + tok[m.start():]) if m else float(tok)


def tri_area(a, b, c):
    ux = [b[i] - a[i] for i in range(3)]
    vx = [c[i] - a[i] for i in range(3)]
    nz = (ux[1] * vx[2] - ux[2] * vx[1],
          ux[2] * vx[0] - ux[0] * vx[2],
          ux[0] * vx[1] - ux[1] * vx[0])
    return 0.5 * math.sqrt(sum(v * v for v in nz))


def scan_deck(path):
    """overlay 设计单元的 (eid -> (area_mm2, rho_t_mm3))。"""
    coords, pshell, mats = {}, {}, {}
    elems = {}
    for s in open(path, errors="ignore"):
        k = s[:8].strip().upper()
        if k == "GRID":
            f = f8fields(s, 6)
            try:
                coords[int(f[1])] = (num(f[3]), num(f[4]), num(f[5]))
            except Exception:
                pass
        elif k == "PSHELL":
            f = f8fields(s, 6)
            try:
                pshell[int(f[1])] = (int(f[2]), num(f[3]))
            except Exception:
                pass
        elif k == "MAT1":
            f = f8fields(s, 6)
            try:
                # MAT1: MID,E,G,NU,RHO — G 常留空，RHO 在第 6 字段
                mats[int(f[1])] = num(f[5])
            except Exception:
                pass
        elif k in ("CQUAD4", "CTRIA3"):
            f = f8fields(s, 7)
            try:
                eid, pid = int(f[1]), int(f[2])
                ns = [int(v) for v in f[3:7] if v.strip()]
            except Exception:
                continue
            if k == "CTRIA3":
                ns = ns[:3]
            pts = [coords.get(n) for n in ns]
            if any(p is None for p in pts):
                continue
            a = tri_area(pts[0], pts[1], pts[2])
            if len(pts) == 4:
                a += tri_area(pts[0], pts[2], pts[3])
            t = pshell.get(pid, (0, 0.0))[1]
            mid = pshell.get(pid, (0, 0.0))[0]
            elems[eid] = (a, mats.get(mid, 0.0), t, pid)
    return elems


def read_dens(path):
    """返回 {iteration: {eid: density}}，只留出现过的轮次。"""
    iters, cur = {}, None
    with open(path, errors="ignore") as fh:
        for s in fh:
            t = s.strip()
            if not t:
                continue
            if t.lower().startswith("iter"):
                parts = t.split()
                try:
                    cur = int(parts[1])
                except Exception:
                    cur = len(iters)
                iters.setdefault(cur, {})
                continue
            p = t.split()
            if len(p) < 2:
                continue
            try:
                eid = int(p[0])
                d = float(p[1])
            except Exception:
                continue
            iters.setdefault(cur if cur is not None else 0, {})[eid] = d
    return iters


def read_history(path):
    """每轮的 (iteration, compliance, volume_fraction, mass_tonne)。"""
    rows, cur = [], None
    with open(path, errors="ignore") as fh:
        for s in fh:
            m = ITER_RE.match(s)
            if m:
                cur = dict(iter=int(m.group(1)), compliance=None, volfrac=None, mass=None)
                rows.append(cur)
                continue
            if cur is None:
                continue
            m = OBJ_RE.search(s)
            if m:
                cur["compliance"] = float(m.group(1))
                continue
            m = VF_RE.search(s)
            if m:
                cur["volfrac"] = float(m.group(1))
                cur["mass"] = float(m.group(2))
    return [r for r in rows if r["compliance"] is not None]


def k_from_compliance(c_nmm, moment_nmm):
    return (moment_nmm ** 2) / (2.0 * c_nmm) * 1e-3 * DEG_PER_RAD  # N·mm/rad -> N·m/deg


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--dens", required=True)
    ap.add_argument("--deck", required=True)
    ap.add_argument("--summary", default=None)
    ap.add_argument("--out", default=None, help="OptiStruct .out，取迭代史")
    ap.add_argument("--moment-nm", type=float, default=None,
                    help="纯扭扭矩（N·m）；不给则从 --summary 的 moment_Nm 取，仍没有就报错")
    ap.add_argument("--thresholds", default="0.3,0.5,0.7")
    ap.add_argument("--csv", default=None)
    ap.add_argument("--json", default=None)
    a = ap.parse_args(argv)

    iters = read_dens(a.dens)
    if not iters:
        raise SystemExit("没读到 .dens（确认 DENSITY(OPTI,...,TOPO) 已开）")
    last = max(iters)
    dens = iters[last]

    summary = {}
    if a.summary:
        with open(a.summary, encoding="utf-8") as fh:
            summary = json.load(fh)
    layout = summary.get("purpose") == "layout_only"
    moment_nm = a.moment_nm if a.moment_nm is not None else summary.get("moment_Nm")
    if moment_nm is None:
        raise SystemExit("缺扭矩：加 --moment-nm，或让 --summary 来自 build_overlay.py"
                         "（它会记录 moment_Nm）。扭转刚度不能靠隐式默认值算")
    pid_of_mid = {int(k): v for k, v in (summary.get("overlay_pids") or {}).items()}
    overlay_pids = set(pid_of_mid.values())
    if summary and summary.get("max_eid_old") is None:
        # 缺这个键时 eid_from 会退回 1，全部壳单元都被当设计域，
        # 面积/增重/阈值统计一起错，而且每一行看着都合理
        raise SystemExit("summary 里没有 max_eid_old：不是 build_overlay.py 生成的，"
                         "或来自旧版本。重新生成 summary 再来后处理")
    eid_from = int(summary.get("max_eid_old", 0)) + 1

    elems = scan_deck(a.deck)
    design = {e: v for e, v in elems.items() if (e >= eid_from) or (v[3] in overlay_pids)}
    if not design:
        raise SystemExit("deck 里找不到 overlay 单元（--deck 与 --summary 是否同一次生成）")
    extra = {}
    if layout:
        if len(design) != summary["selected"] or any(
                e not in dens or not 0 <= dens[e] <= 1 or not (v[0] > 0 and v[1] > 0 and v[2] > 0)
                for e, v in design.items()):
            raise SystemExit("选址密度或单元属性不完整，不能生成设计师交接数据")
        extra = dict(purpose="layout_only", virtual_mass_kg=sum(
            dens[e] * area * rho * t * 1e3 for e, (area, rho, t, _) in design.items()))
        print("仅用于加强选址，全域虚拟叠层质量 %.5f kg" % extra["virtual_mass_kg"])

    total_area = sum(v[0] for v in design.values())
    t_layer = next(iter(design.values()))[2]
    print("设计单元 %d 个，面积 %.2f m2，加强层 t=%.2f mm，读到第 %d 轮密度"
          % (len(design), total_area / 1e6, t_layer, last))

    thr = [float(x) for x in a.thresholds.split(",") if x.strip()]
    rows = []
    for th in thr:
        keep = [e for e in design if dens.get(e, 0.0) >= th]
        area = sum(design[e][0] for e in keep)
        # 两个口径必须都出，否则极易被误读（2026-12-13 就踩过）：
        #   mass_kg      阈值化后整层贴板：ρ>=th 的位置一律按 t_layer 满厚计。
        #                这是"拿去出图/出工艺"的量，也是 t_equiv_mm 的同源口径。
        #   mass_density_kg  优化器实际材料量：按 ρ 连续加权，ρ 略高于阈值的单元更薄。
        #                两者比例 = keep 内的平均密度（通常 0.95 上下），不是误差。
        mass_layer = sum(design[e][0] * t_layer * design[e][1] * 1e3 for e in keep)
        mass_wg = sum(design[e][0] * dens.get(e, 0.0) * t_layer * design[e][1] * 1e3
                      for e in keep)
        rows.append(dict(threshold=th, elements=len(keep), area_m2=area / 1e6,
                         mass_kg=mass_layer, mass_density_kg=mass_wg,
                         mean_density=(mass_wg / mass_layer) if mass_layer else 0.0,
                         t_equiv_mm=area * t_layer / total_area))
    print("\n%-8s %9s %10s %10s %10s %10s" %
          ("阈值", "单元数", "面积 m2", "整层 kg", "密度加权 kg", "平均 ρ"))
    for r in rows:
        print("%-8.1f %9d %10.2f %10.3f %10.3f %10.3f" %
              (r["threshold"], r["elements"], r["area_m2"], r["mass_kg"],
               r["mass_density_kg"], r["mean_density"]))
    print("  整层 kg = ρ>=阈值处一律按 t_layer=%.2f mm 贴板（出图/出工艺口径）" % t_layer)
    print("  密度加权 kg = 按 ρ 连续计（优化器实际材料量），两者之比即 keep 内平均 ρ" )

    hist = read_history(a.out) if a.out else []
    if hist:
        moment = moment_nm * 1e3
        for r in hist:
            r["K_Nm_per_deg"] = k_from_compliance(r["compliance"], moment)
        print("\n%-6s %12s %8s %14s" % ("轮次", "Compliance", "体积分数", "K [N·m/deg]"))
        for r in hist:
            print("%-6d %12.4E %8.3f %14.0f" %
                  (r["iter"], r["compliance"], r["volfrac"] or 0.0, r["K_Nm_per_deg"]))
        if not layout:
            k0, kn = hist[0]["K_Nm_per_deg"], hist[-1]["K_Nm_per_deg"]
            print("\nK 变化：%.0f -> %.0f N·m/deg（%+.1f%%）" % (k0, kn, 100 * (kn / k0 - 1)))

    if a.csv and layout:
        mapping = os.path.join(os.path.dirname(a.summary), summary["locations"])
        if os.path.abspath(mapping) == os.path.abspath(a.csv):
            raise SystemExit("输出 CSV 不能覆盖原始位置映射")
        with open(mapping, encoding="utf-8", newline="") as src, open(
                a.csv + ".tmp", "w", encoding="utf-8", newline="") as dst:
            reader = csv.DictReader(src)
            writer = csv.writer(dst)
            writer.writerow(["eid", "density", "area_mm2", "rho_t_mm3",
                             "source_pid", "x_mm", "y_mm", "z_mm"])
            for e in sorted(design):
                loc = next(reader, None)
                if not loc or int(loc["eid"]) != e:
                    raise SystemExit("叠层位置映射与单元编号不一致")
                writer.writerow([e, dens[e], design[e][0], design[e][1],
                                 loc["source_pid"], loc["x_mm"], loc["y_mm"], loc["z_mm"]])
            if next(reader, None) is not None:
                raise SystemExit("叠层位置映射包含多余单元")
        os.replace(a.csv + ".tmp", a.csv)
        print("设计师选址 CSV -> %s" % a.csv)
    elif a.csv:
        with open(a.csv, "w", encoding="utf-8") as fh:
            fh.write("eid,density,area_mm2,rho_t_mm3\n")
            for e in sorted(design):
                fh.write("%d,%.4f,%.3f,%.3e\n" % (e, dens.get(e, 0.0), design[e][0], design[e][1]))
        print("CSV -> %s" % a.csv)
    if a.json:
        json.dump(dict(iteration=last, design_elements=len(design),
                       total_area_m2=total_area / 1e6, layer_thickness=t_layer,
                       mass_basis=("thresholds[].mass_kg = ρ>=阈值处按 t_layer 满厚贴板；"
                                   "thresholds[].mass_density_kg = 按 ρ 连续加权。"
                                   "两者之比即 keep 内平均密度，不是误差。"),
                       thresholds=rows, history=hist, **extra),
                  open(a.json, "w", encoding="utf-8"), indent=2, ensure_ascii=False)
        print("JSON -> %s" % a.json)
    return 0


if __name__ == "__main__":
    sys.exit(main())
