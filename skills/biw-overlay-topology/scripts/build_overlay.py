#!/usr/bin/env python
"""按 config 生成「叠层壳」拓扑优化 deck（Overlay Shell Topology Optimization）。

做法（在**已有工况控制段**的 deck 上）：
    把指定区域的壳单元原样复制一层：节点编号**完全复用**（不新建节点、不加 RBE2），
    单元号全新，每个底层材料对应一个独立 PSHELL（T = 加强层厚度，T0 = 0）。
    于是 K = K0 + Σρ^p·Ke，优化器只决定这层材料留在哪里。

用法：
    python build_overlay.py config.json [--out <deck>] [--dry-run] [--no-check]

配置要点（完整示例见 assets/config.example.json）：
    units           "mm-tonne"（默认）；MAT1 密度按 t/mm³ 校验，量级不对直接报错
    moment_Nm       必填。纯扭工况扭矩，用来把 compliance 折算成扭转刚度
    target_subcase  优化目标所在的 SUBCASE 号；模型只有一个时可省略
    mode            quick(=DESMAX 8) / final(=DESMAX 80)；显式 desmax 覆盖
    budget          {"mode":"volume","volume_fraction":0.10}
    selection       "region"、"pids" 或 "sheet_metal"（全车钣金清单）
    region          几何盒选域；pids 白名单直接按原 PID 选

模型预检查（选了不支持的格式就**报错**，不静默少选）：
    INCLUDE 递归展开（相对路径、环检测、深度上限）；
    GRID*/CQUAD4* 等大字段（16 列）可解析；自由格式（逗号分隔）与定列混用也可解析；
    区域内出现 CQUAD8/CTRIA6 等未支持壳单元、或引用了未解析的属性 PID 时终止。

踩过的坑（2026-12-12 OptiStruct 2020 实测）：
    * 自由格式 bulk 一条最多 9 个字段 → `ERROR #1993`；DTPL 一律 8 列定列。
    * DTPL **不接受 PID 续行**（`#1485/#1490`）；`MEMBSIZ` 必须单独一条续行；
      每卡最多 6 个 PID。
    * PSHELL 上没有 T0 字段时，DTPL 最小厚度默认 0.0，不要再写 `T,0.0`。
    * 新单元号要从**全部 C 卡**（含 CHEXA/CTETRA）取最大值，只看壳单元会撞号。
    * `.pch` 在 OptiStruct 2020 上不生成；密度用 `DENSITY(OPTI,...,TOPO)` 出 `.dens`。

2026-12-14 补的两条（都会让结果静默错，不是报错）：
    * 输入 deck 没有 SOL 卡时**必须补 SOL 200**。HyperMesh 导出的 deck 常不带它，
      OptiStruct 默认按 SOL 101 跑，DTPL/DESOBJ 全成无效卡 —— 静力算完不产 .dens。
    * 输入 deck 是自由格式（逗号分隔）时，旧版按定列切字段会**全空**，
      最后只报「选定区域为空」，看不到真因。
"""
import argparse
import csv
import hashlib
from collections import Counter
import json
import math
import os
import re
import sys

SHELL_CARDS = ("CQUAD4", "CTRIA3")
UNSUPPORTED_SHELLS = ("CQUAD8", "CTRIA6", "CQUADR", "CTRIAR", "CQUAD", "CTRIA")
CASE_ONLY = ("CEND", "CASE", "CMETHOD", "CSET", "CSIZE")
DRESP_CARDS = ("DRESP1", "DRESP2", "DRESP3")   # 响应号共用命名空间
DENSITY_RANGE = (1e-11, 1e-6)      # t/mm³：钢 7.85e-9，铝 2.7e-9


def f8(v):
    """8 列定列字段；实数逐级降精度，整数右对齐。"""
    if isinstance(v, str):
        return "%-8s" % v[:8]
    if isinstance(v, int):
        return "%8d" % v
    for p in (6, 5, 4, 3, 2, 1):
        s = "%.*g" % (p, v)
        if len(s) <= 8:
            return s.rjust(8)
    return ("%.0e" % v).rjust(8)[-8:]


def num(tok):
    tok = tok.strip().replace("D", "E").replace("d", "e")
    if not tok:
        raise ValueError("empty field")
    if "e" in tok or "E" in tok:
        return float(tok)
    m = re.search(r"(?<=[0-9])([+-][0-9]+)$", tok)
    return float(tok[:m.start()] + "e" + tok[m.start():]) if m else float(tok)


def card_of(s):
    """(card name, large-field?) — `GRID*` 是大字段（每字段 16 列）。"""
    raw = s[:8].strip()
    if not raw:
        return "", False
    if "," in raw:              # 自由格式：DRESP1,1,comp,COMP -> DRESP1
        raw = raw.split(",", 1)[0]
    large = raw.endswith("*")
    return raw.rstrip("*").upper(), large


def fields_of(s, n):
    """按卡片格式切字段，两种格式都认。

    自由格式靠「卡名区出现逗号」识别（定列的卡名后只会是空格），
    整行按逗号切；定列仍按 8 / 大字段 16 列切。
    旧版一律按定列切，自由格式 deck 会让 scan() 全空，最后只报「选定区域为空」。
    """
    if "," in s[:8]:
        toks = [t.strip() for t in s.split(",")]
        return (toks[1:] + [""] * n)[:n]
    _name, large = card_of(s)
    w = 16 if large else 8
    return [s[8 + i * w:8 + (i + 1) * w] for i in range(n)]


def load_deck(path, _depth=0, _seen=None, meta=None):
    """读 deck，递归展开 INCLUDE。缺失的 INCLUDE 记进 meta，由调用方报错。"""
    if meta is None:
        meta = dict(includes=[], large_fields=0, missing=[])
    _seen = _seen or set()
    path = os.path.abspath(path)
    if path in _seen:
        raise SystemExit("INCLUDE 循环引用：%s" % path)
    if _depth > 8:
        raise SystemExit("INCLUDE 嵌套过深（>8）：%s" % path)
    _seen.add(path)
    base = os.path.dirname(path)
    out = []
    with open(path, errors="ignore") as fh:
        for s in fh.read().splitlines():
            name, large = card_of(s)
            if name == "INCLUDE":
                rest = s[8:].strip().strip("'\"")
                target = os.path.normpath(os.path.join(base, rest))
                if not os.path.exists(target):
                    meta["missing"].append(rest)
                    out.append(s)
                    continue
                meta["includes"].append(os.path.basename(target))
                sub, _m = load_deck(target, _depth + 1, _seen, meta)
                out.extend(sub)
                continue
            if large:
                meta["large_fields"] += 1
            out.append(s)
    return out, meta


def scan(lines):
    """节点、PSHELL、MAT1、壳单元、未支持壳单元、全部 C 卡的最大编号。"""
    coords, pshell, mats = {}, {}, {}
    shells, unsup = [], []
    max_eid = 0
    for s in lines:
        k, _large = card_of(s)
        if not k:
            continue
        if k == "GRID":
            f = fields_of(s, 6)
            try:
                # fields_of 已跳过卡名：GID, CP, X1, X2, X3
                coords[int(f[0])] = (num(f[2]), num(f[3]), num(f[4]))
            except Exception:
                pass
        elif k == "PSHELL":
            f = fields_of(s, 6)
            try:
                pshell[int(f[0])] = (int(f[1]), num(f[2]))
            except Exception:
                pass
        elif k == "MAT1":
            f = fields_of(s, 6)
            try:
                # MAT1: MID,E,G,NU,RHO — G 常留空，RHO 是第 5 个字段
                mats[int(f[0])] = num(f[4])
            except Exception:
                pass
        elif k in SHELL_CARDS or k in UNSUPPORTED_SHELLS:
            f = fields_of(s, 7)
            try:
                # EID, PID, G1..G4（fields_of 已跳过卡名）
                pid = int(f[1])
                ns = [int(v) for v in f[2:6] if v.strip()]
            except Exception:
                continue
            if k in ("CTRIA3", "CTRIA6", "CTRIA"):
                ns = ns[:3]
            if len(ns) >= 3:
                (shells if k in SHELL_CARDS else unsup).append((k, ns, pid))
        if k.startswith("C") and k not in CASE_ONLY:
            try:
                max_eid = max(max_eid, int(fields_of(s, 1)[0]))
            except Exception:
                pass
    return coords, pshell, mats, shells, unsup, max_eid


def tri_area(a, b, c):
    ux = [b[i] - a[i] for i in range(3)]
    vx = [c[i] - a[i] for i in range(3)]
    nz = (ux[1] * vx[2] - ux[2] * vx[1],
          ux[2] * vx[0] - ux[0] * vx[2],
          ux[0] * vx[1] - ux[1] * vx[0])
    return 0.5 * math.sqrt(sum(v * v for v in nz))


def area_of(pts):
    a = tri_area(pts[0], pts[1], pts[2])
    if len(pts) == 4:
        a += tri_area(pts[0], pts[2], pts[3])
    return a


def normal_z_abs(pts):
    ux = [pts[1][i] - pts[0][i] for i in range(3)]
    vx = [pts[2][i] - pts[0][i] for i in range(3)]
    nz = ux[0] * vx[1] - ux[1] * vx[0]
    nx = ux[1] * vx[2] - ux[2] * vx[1]
    ny = ux[2] * vx[0] - ux[0] * vx[2]
    n = math.sqrt(nx * nx + ny * ny + nz * nz)
    return 0.0 if n == 0 else abs(nz) / n


def centroid(pts):
    n = len(pts)
    return tuple(sum(p[i] for p in pts) / n for i in range(3))


def in_region(c, box):
    x0, x1 = box.get("x", [-1e9, 1e9])
    z0, z1 = box.get("z", [-1e9, 1e9])
    ymax = box.get("abs_y_max", 1e9)
    return x0 <= c[0] <= x1 and abs(c[1]) <= ymax and z0 <= c[2] <= z1


def select_shells(shells, coords, cfg):
    """返回 ([(kind, ns, pid, area)], mode, dropped)。

    region 与 pids 都配必须显式 selection。
    dropped 按原因计数，供 --dry-run 把「滤掉了多少」摊开——
    nz_min 默认会滤掉竖直板，而竖直板往往正是扭转刚度最有效的加强位置，
    这个数不打印出来，用户看不到自己排除了什么。
    """
    pids = cfg.get("pids") or []
    box = cfg.get("region") or {}
    sel = cfg.get("selection")
    if pids and box and not sel:
        raise SystemExit("region 与 pids 同时给了：请用 selection 明确用哪个"
                         "（region / pids），不要靠隐式优先级")
    mode = sel or ("pids" if pids else "region")
    if mode not in ("region", "pids"):
        raise SystemExit("selection 只能是 region 或 pids，收到 %r" % mode)
    if mode == "region" and not box:
        raise SystemExit("selection=region 但没有 region 段")
    wanted = set(pids)

    picked = []
    drop = dict(pid=0, missing_node=0, region=0, nz=0)
    for kind, ns, pid in shells:
        if mode == "pids" and pid not in wanted:
            drop["pid"] += 1
            continue
        pts = [coords.get(n) for n in ns]
        if any(p is None for p in pts):
            drop["missing_node"] += 1
            continue
        if mode == "region":
            c = centroid(pts)
            if not in_region(c, box):
                drop["region"] += 1
                continue
            nz_min = box.get("nz_min", 0.0)
            rocker_y = box.get("rocker_y", 550.0)
            if nz_min > 0 and abs(c[1]) < rocker_y and normal_z_abs(pts) < nz_min:
                drop["nz"] += 1
                continue
        picked.append((kind, ns, pid, area_of(pts)))
    return picked, mode, drop


def material_groups(picked, pshell):
    groups = {}
    for kind, ns, pid, a in picked:
        if pid not in pshell:
            raise SystemExit(
                "选中的单元引用了未解析的属性 PID %d（PSHELL 里没有；可能是 PCOMP/MAT8 "
                "等未支持格式）。先转成 PSHELL 或换选域。" % pid)
        mid = pshell[pid][0]
        groups.setdefault(mid, []).append((kind, ns, a))
    return groups


def subcases(lines):
    """{sub id: {'has_spc','has_load','line','desobj'}}。

    `desobj` 记的是**指向的响应号**（None = 没有），不是 bool：
    光知道「有 DESOBJ」不够，还得知道它指向哪个响应，否则会把原目标当成本技能的目标。
    """
    found, cur = {}, None
    for i, s in enumerate(lines):
        u = s.strip().upper()
        if u.startswith("SUBCASE"):
            m = re.search(r"SUBCASE\s*=?\s*(\d+)", u)
            cur = int(m.group(1)) if m else len(found) + 1
            found[cur] = dict(has_spc=False, has_load=False, line=i, desobj=None)
            continue
        if cur is None:
            continue
        if u.startswith("SPC"):
            found[cur]["has_spc"] = True
        elif u.startswith("LOAD"):
            found[cur]["has_load"] = True
        elif u.startswith("DESOBJ"):
            m2 = re.search(r"DESOBJ(?:\([A-Z]+\))?\s*=?\s*(\d+)", u)
            found[cur]["desobj"] = int(m2.group(1)) if m2 else -1
        elif u.startswith("BEGIN"):
            cur = None
    return found


def response_kind(lines, rid):
    """DRESP1 的响应类型（`DRESP1,ID,LABEL,RTYPE`）；找不到返回 None。"""
    for s in lines:
        if card_of(s)[0] != "DRESP1":
            continue
        try:
            f = fields_of(s, 4)
            if int(f[0]) == int(rid):
                return f[2].strip().upper()
        except Exception:
            pass
    return None


def used_ids(lines, prefixes):
    """收集给定卡片类型已占用的 ID（自由格式与定列都认）。"""
    used = set()
    for s in lines:
        k, _ = card_of(s)
        if k not in prefixes:
            continue
        try:
            used.add(int(s.split(",")[1]) if "," in s[:8] else int(fields_of(s, 1)[0]))
        except Exception:
            pass
    return used


def first_free(used, start=1):
    i = start
    while i in used:
        i += 1
    return i


def free_ids(lines, prefix, start=1):
    return first_free(used_ids(lines, (prefix,)), start)


def inject_control(lines, rid_obj, rid_con, sub_id):
    """I/O 段 + DESGLB + 目标 SUBCASE 内的 DESOBJ。

    模型没有 SOL 卡时必须补一行 SOL 200：HyperMesh 导出的 deck 常不带它，
    OptiStruct 默认按 SOL 101 跑，那样 DTPL/DESOBJ 全成了无效卡，
    求解要么停机要么当静力白算一遍、不产 .dens。
    """
    out, notes = [], []
    subs = subcases(lines)
    if sub_id not in subs:
        raise SystemExit("target_subcase=%s 不在模型里（现有：%s）" % (sub_id, sorted(subs)))
    if not subs[sub_id]["has_spc"] or not subs[sub_id]["has_load"]:
        raise SystemExit("SUBCASE %d 缺 %s，无法作为优化目标"
                         % (sub_id, "SPC" if not subs[sub_id]["has_spc"] else "LOAD"))
    old_obj = subs[sub_id]["desobj"]
    if old_obj is not None:
        kind = response_kind(lines, old_obj)
        if kind != "COMP":
            raise SystemExit(
                "SUBCASE %d 已自带 DESOBJ = %s（%s），不是柔度目标。\n"
                "保留它只会按原目标优化：DENSITY 照样出、密度分布却是错的，"
                "而自检只看卡片数量，看不出来。\n"
                "先删掉模型里的 DESOBJ / DRESP1，或让它指向 COMP 后再生成。"
                % (sub_id, old_obj,
                   "响应类型 %s" % kind if kind else "找不到对应 DRESP1"))
        notes.append("模型已有 DESOBJ = %d 且指向 COMP，保留原值" % old_obj)

    seen_sol = False
    cur = None
    for s in lines:
        u = s.strip().upper()
        k, _ = card_of(s)
        if k == "SOL" or u in ("SOL 101", "SOL 200", "SOL 103"):
            out.append("SOL 200")
            seen_sol = True
            continue
        if u.startswith("CEND"):
            out.append("OUTPUT, H3D, LAST")
            out.append("OUTPUT, OPTI, LAST")
            out.append("DENSITY, OPTI, DES, TOPO, YES")
            out.append(s)
            out.append("DESGLB = %d" % rid_con)
            continue
        if u.startswith("SUBCASE"):
            m = re.search(r"SUBCASE\s*=?\s*(\d+)", u)
            cur = int(m.group(1)) if m else cur
            out.append(s)
            # DESOBJ 只进目标工况，别按"哪行有输出请求"来插
            if cur == sub_id and old_obj is None:
                out.append("   DESOBJ = %d" % rid_obj)
            continue
        if u.startswith("BEGIN"):
            cur = None
        out.append(s)
    if not seen_sol:
        out.insert(0, "SOL 200")
        notes.append("模型没有 SOL 卡（OptiStruct 默认 101），已在首行补 SOL 200")
    return out, notes


def desmax_for(cfg):
    if "desmax" in cfg:
        return int(cfg["desmax"])
    mode = (cfg.get("mode") or "quick").lower()
    return 80 if mode == "final" else 8


def build(cfg, lines, coords, pshell, mats, shells, max_eid, sub_id, reuse_obj=None):
    picked, mode, drop = select_shells(shells, coords, cfg)
    if not picked:
        raise SystemExit("选定区域为空：检查 region/pids")
    groups = material_groups(picked, pshell)

    pid0 = int(cfg.get("first_overlay_pid", 9001))
    pid_of_mid = {mid: pid0 + i for i, mid in enumerate(sorted(groups))}
    clash = set(pid_of_mid.values()) & set(pshell)
    if clash:
        raise SystemExit("overlay PSHELL 与原模型撞号：%s（改 first_overlay_pid）" % sorted(clash))

    t = float(cfg.get("overlay_thickness", 0.8))
    budget = cfg.get("budget") or {}
    if not budget and "volume_fraction" in cfg:
        budget = {"mode": "volume", "volume_fraction": cfg["volume_fraction"]}
    if (budget.get("mode") or "volume") != "volume":
        raise SystemExit("budget.mode 目前只支持 volume。mass 预算要用 DRESP1 MASS + PID 列表，"
                         "该卡片未在 OptiStruct 2020 上验证过，不做静默近似")
    if budget.get("mass_kg_target") is not None and "volume_fraction" not in budget:
        raise SystemExit("budget.mass_kg_target 只能由 main() 折算成体积分数后使用")
    volfrac = float(budget.get("volume_fraction", 0.1))
    mindim = float(cfg.get("mindim", 20.0))
    desmax = int(desmax_for(cfg))

    # 三个 ID 分属两个命名空间，别混：
    #   DRESP1/2/3 的**响应号**共用一套（OptiStruct 要求唯一）；
    #   DCONSTR 的 SID 是另一套（DESGLB 指向它）。
    # 旧版 rid_con 只在 DCONSTR 里找空闲、却同时拿来当 VOLFRAC 的响应号，
    # 模型里已有 `DRESP1 6 DISP` 时会生成 `DRESP1 6 VOLFRAC`，撞号。
    dresp_used = used_ids(lines, DRESP_CARDS)
    rid_obj = int(reuse_obj) if reuse_obj is not None else first_free(dresp_used, 1)
    dresp_used.add(rid_obj)
    rid_volfrac = first_free(dresp_used, rid_obj + 1)
    rid_con = free_ids(lines, "DCONSTR", 1)
    dtpl_id = free_ids(lines, "DTPL", 1)

    body, notes = inject_control(lines, rid_obj, rid_con, sub_id)
    out, eid = [], max_eid
    for s in body:
        if card_of(s)[0] == "ENDDATA":
            for mid in sorted(groups):
                out.append(f8("PSHELL") + f8(pid_of_mid[mid]) + f8(int(mid)) + f8(t))
            for mid in sorted(groups):
                for kind, ns, _a in groups[mid]:
                    eid += 1
                    out.append(f8(kind) + f8(eid) + f8(pid_of_mid[mid])
                               + "".join(f8(n) for n in ns))
            out.append("$ ---- overlay topology design domain ----")
            plist = [pid_of_mid[m] for m in sorted(groups)]
            for i in range(0, len(plist), 6):
                out.append(f8("DTPL") + f8(dtpl_id + i // 6) + f8("PSHELL")
                           + "".join(f8(p) for p in plist[i:i + 6]))
                out.append(f8("+") + f8("MEMBSIZ") + f8(mindim))
            if reuse_obj is None:
                out.append("DRESP1,%d,comp,COMP" % rid_obj)
            out.append("DRESP1,%d,volfrac,VOLFRAC" % rid_volfrac)
            out.append("DCONSTR,%d,%d,,%s" % (rid_con, rid_volfrac, volfrac))
            out.append("DOPTPRM,DESMAX,%d" % desmax)
            out.append(s)
            continue
        out.append(s)
    return out, dict(picked=picked, groups=groups, pid_of_mid=pid_of_mid,
                     max_eid_old=max_eid, max_eid_new=eid, notes=notes,
                     thickness=t, volfrac=volfrac, mindim=mindim, desmax=desmax,
                     mode=mode, dropped=drop,
                     rid_obj=rid_obj, rid_volfrac=rid_volfrac, rid_con=rid_con,
                     dtpl_id=dtpl_id)


def self_check(path, info, eid_map):
    """回读：共节点、编号唯一、DTPL 宽度/PID 数、T0、DESOBJ/DESGLB 唯一。"""
    problems = []
    lines = load_deck(path)[0]
    overlay_pids = set(info["pid_of_mid"].values())
    seen, dup = set(), set()
    n_new = 0
    dtpl = []
    desobj_hits, desglb = [], []
    for s in lines:
        k, _ = card_of(s)
        if k in SHELL_CARDS:
            f = fields_of(s, 2)
            try:
                eid, pid = int(f[0]), int(f[1])
            except Exception:
                continue
            if pid in overlay_pids:
                n_new += 1
                if eid in seen:
                    dup.add(eid)
                seen.add(eid)
                ns = tuple(int(v) for v in fields_of(s, 6)[2:] if v.strip())
                if eid_map.get(eid) and eid_map[eid] != ns:
                    problems.append("单元 %d 的节点变了（不是复用原节点）" % eid)
        elif k == "DTPL":
            dtpl.append(s)
            if len(s) > 80:
                problems.append("DTPL 超过 80 列：%r" % s)
            pids = [v for v in (s[i:i + 8].strip() for i in range(24, 80, 8)) if v]
            if len(pids) > 6:
                problems.append("DTPL 单卡 PID 超过 6 个：%d" % len(pids))
        elif k == "PSHELL":
            try:
                pid = int(fields_of(s, 1)[0])
            except Exception:
                continue
            if pid in overlay_pids and s[32:].strip():
                problems.append("PSHELL %d 第 4 字段之后还有内容：%r"
                                % (pid, s[32:].strip()))
        if s.strip().upper().startswith("DESOBJ"):
            desobj_hits.append(s.strip())
        elif s.strip().upper().startswith("DESGLB"):
            desglb.append(s.strip())

    if dup:
        problems.append("overlay 单元号重复：%s" % sorted(dup)[:5])
    if n_new != len(info["picked"]):
        problems.append("回读 overlay 单元 %d 个，预期 %d 个" % (n_new, len(info["picked"])))
    if not dtpl:
        problems.append("没有 DTPL 卡片")
    if len(desobj_hits) != 1:
        problems.append("DESOBJ 应恰好 1 处，实际 %d：%s" % (len(desobj_hits), desobj_hits))
    else:
        m = re.search(r"DESOBJ(?:\([A-Z]+\))?\s*=?\s*(\d+)", desobj_hits[0].upper())
        want = info.get("rid_obj")
        if not m:
            problems.append("DESOBJ 读不出响应号：%r" % desobj_hits[0])
        elif want is not None and int(m.group(1)) != int(want):
            # 数量对、指向错 —— 密度照出，布局却是按原目标优化的
            problems.append("DESOBJ 指向响应 %s，不是本技能的 COMP 响应 %d"
                            % (m.group(1), want))
    if len(desglb) != 1:
        problems.append("DESGLB 应恰好 1 处，实际 %d" % len(desglb))

    sol = [s.strip() for s in lines if card_of(s)[0].startswith("SOL")]
    if len(sol) != 1:
        problems.append("SOL 卡应恰好 1 处，实际 %d：%r" % (len(sol), sol[:3]))
    elif not sol[0].upper().startswith("SOL 200"):
        problems.append("求解类型是 %r，不是 SOL 200：DTPL/DESOBJ 会被忽略，"
                        "静力学跑完也不产 .dens" % sol[0])

    # DRESP1/2/3 的响应号共用一套命名空间；撞号在 OptiStruct 里是硬错，
    # 而「卡片数量都对」的自检看不出来（旧版 rid_con 就踩在这里）。
    dresp_seen, dresp_dup = {}, []
    for s in lines:
        k, _ = card_of(s)
        if k not in DRESP_CARDS:
            continue
        try:
            rid = int(fields_of(s, 1)[0])
        except Exception:
            continue
        if rid in dresp_seen:
            dresp_dup.append((rid, dresp_seen[rid], k))
        else:
            dresp_seen[rid] = k
    if dresp_dup:
        problems.append("DRESP 响应号重复：%s（DRESP1/2/3 共用命名空间）" % dresp_dup[:5])
    want_vf = info.get("rid_volfrac")
    if want_vf is not None and dresp_seen.get(int(want_vf)) != "DRESP1":
        problems.append("VOLFRAC 响应 %s 缺失" % want_vf)
    if want_vf is not None and info.get("rid_obj") == want_vf:
        problems.append("COMP 与 VOLFRAC 用了同一个响应号 %s" % want_vf)

    if len(desglb) == 1:
        m = re.search(r"DESGLB\s*=?\s*(\d+)", desglb[0].upper())
        want_c = info.get("rid_con")
        if m and want_c is not None and int(m.group(1)) != int(want_c):
            problems.append("DESGLB 指向 %s，不是本技能生成的 DCONSTR %d"
                            % (m.group(1), want_c))
    return problems, dict(n_new=n_new, dtpl=len(dtpl), desobj=desobj_hits,
                          desglb=desglb, sol=sol[0] if sol else None,
                          dresp_ids=sorted(dresp_seen))


def sheet_inventory(lines, shells, unsup, pshell):
    """Bind the review to the expanded deck, including any INCLUDE files."""
    digest = hashlib.sha256()
    for line in lines:
        digest.update(line.encode("utf-8") + b"\n")
    counts = Counter(pid for _, _, pid in shells)
    unsupported = Counter(pid for _, _, pid in unsup)
    if not counts:
        raise SystemExit("未找到可审查的壳单元")
    rows = {}
    for pid in sorted(counts.keys() | unsupported.keys()):
        mid, t = pshell.get(pid, ("", ""))
        rows[pid] = dict(pid=pid, mid=mid, thickness_mm=t, elements=counts[pid],
                         unsupported=unsupported[pid], deck_sha256=digest.hexdigest(),
                         classification="review", evidence="")
    return rows


def reviewed_pids(path, inventory):
    seen, selected = set(), []
    with open(path, encoding="utf-8-sig", newline="") as fh:
        for row in csv.DictReader(fh):
            try:
                pid = int(row["pid"])
            except (ValueError, KeyError, TypeError):
                raise SystemExit("钣金清单 PID 缺失或格式错误")
            if pid not in inventory or pid in seen:
                raise SystemExit("钣金清单 PID %d 未知或重复" % pid)
            seen.add(pid)
            for k, v in inventory[pid].items():
                if k not in ("classification", "evidence") and row.get(k) != str(v):
                    raise SystemExit("PID %d 的 %s 与当前模型不符，请重新核对" % (pid, k))
            label = row.get("classification")
            if label not in ("sheet", "exclude") or not (row.get("evidence") or "").strip():
                raise SystemExit("PID %d 分类待核实、混合或缺少证据，请核查零件归属" % pid)
            if label == "sheet":
                if inventory[pid]["unsupported"]:
                    raise SystemExit("钣金 PID %d 有未支持壳单元" % pid)
                selected.append(pid)
    if seen != set(inventory) or not selected:
        raise SystemExit("钣金清单未覆盖全车壳属性或未选中钣金")
    return sorted(selected)


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("config")
    ap.add_argument("--out", default=None)
    ap.add_argument("--sheet-inventory", help="只导出待核实的全车壳属性 CSV，不生成模型")
    ap.add_argument("--dry-run", action="store_true", help="只打印预检查与选域统计")
    ap.add_argument("--no-check", action="store_true", help="跳过写盘后的自检")
    a = ap.parse_args(argv)

    with open(a.config, encoding="utf-8-sig") as fh:
        cfg = json.load(fh)
    model = cfg["model"]
    dst = a.out or cfg.get("out")

    units = cfg.get("units", "mm-tonne")
    if units != "mm-tonne":
        raise SystemExit("只支持 units=mm-tonne（密度 t/mm³）；收到 %r" % units)
    moment = cfg.get("moment_Nm")
    if moment is None:
        raise SystemExit("缺 moment_Nm：扭转刚度要用它把 compliance 折算成 K = T²/(2C)")

    lines, meta = load_deck(model)
    if meta["missing"]:
        raise SystemExit("INCLUDE 找不到：%s（相对路径按引用它的 deck 目录解析）"
                         % meta["missing"])
    coords, pshell, mats, shells, unsup, max_eid = scan(lines)
    layout = cfg.get("selection") == "sheet_metal"
    if layout or a.sheet_inventory:
        inventory = sheet_inventory(lines, shells, unsup, pshell)
        if a.sheet_inventory:
            with open(a.sheet_inventory, "x", encoding="utf-8-sig", newline="") as fh:
                writer = csv.DictWriter(fh, fieldnames=next(iter(inventory.values())).keys())
                writer.writeheader()
                writer.writerows(inventory.values())
            print("待核实壳属性 %d 组 -> %s" % (len(inventory), a.sheet_inventory))
            return 0
        if not cfg.get("sheet_inventory") or "region" in cfg or "pids" in cfg:
            raise SystemExit("sheet_metal 必须提供 sheet_inventory，不能再用 region/pids 截断")
        budget = cfg.get("budget") or {}
        if (budget.get("mode", "volume") != "volume" or "mass_kg_target" in budget
                or "volume_fraction" in cfg or not 0 < float(budget.get("volume_fraction", 0)) < 1):
            raise SystemExit("全车钣金布局请明确给出 0 < budget.volume_fraction < 1，不换算 kg")
        path = os.path.join(os.path.dirname(a.config), cfg["sheet_inventory"])
        cfg = dict(cfg, selection="pids", pids=reviewed_pids(path, inventory))

    subs = subcases(lines)
    sub_id = cfg.get("target_subcase")
    if sub_id is None:
        if len(subs) != 1:
            raise SystemExit("模型有多个 SUBCASE %s：必须用 target_subcase 指定优化目标"
                             % sorted(subs))
        sub_id = next(iter(subs))
    sub_id = int(sub_id)

    picked, mode, drop = select_shells(shells, coords, cfg)
    if layout and (drop["missing_node"] or any(a <= 0 for _, _, _, a in picked)):
        raise SystemExit("钣金选区存在缺失节点或零面积单元")
    if not picked:
        raise SystemExit("选定区域为空：检查 region/pids")

    # 区域内的未支持单元：静默少选 = 少加强，必须在生成前拦下
    box = cfg.get("region") or {}
    region_pids = {p for _k, _n, p, _a in picked}
    bad = []
    for kind, ns, pid in unsup:
        pts = [coords.get(n) for n in ns]
        if any(p is None for p in pts):
            continue
        if mode == "pids":
            if pid not in region_pids:
                continue
        elif not in_region(centroid(pts), box):
            continue
        bad.append(kind)
    if bad:
        raise SystemExit("选域内有未支持的壳单元：%s。先转成 CQUAD4/CTRIA3 或缩小区域"
                         % dict(Counter(bad)))

    groups = material_groups(picked, pshell)
    area = sum(x[3] for x in picked)
    elem_size = math.sqrt(area / len(picked))
    t = float(cfg.get("overlay_thickness", 0.8))
    mass_kg = 0.0
    for mid, rows in groups.items():
        rho = mats.get(mid)
        if rho is None:
            raise SystemExit("MAT1 %d 没有密度（RHO 空），无法给质量预算" % mid)
        if not (DENSITY_RANGE[0] <= rho <= DENSITY_RANGE[1]):
            raise SystemExit("MAT1 %d 的 RHO=%g 不在 t/mm³ 量级（1e-11..1e-6）；"
                             "模型可能是 kg/mm³ 或 t/m³，先换算密度" % (mid, rho))
        mass_kg += sum(r[2] for r in rows) * t * rho * 1e3
    budget = cfg.get("budget") or {}
    volfrac = budget.get("volume_fraction", cfg.get("volume_fraction"))
    target_kg = budget.get("mass_kg_target")
    if volfrac is None and target_kg is not None:
        # 只在这里换算：面积与密度都是本技能自己读出来的，换算才可查
        if mass_kg <= 0:
            raise SystemExit("给的是质量预算，但全保留质量算出来是 0（检查 MAT1 密度）")
        if len(groups) > 1:
            # VOLFRAC 约束的是体积占比。密度不同时，优化器会把材料优先放到位刚度/体积高
            # 的地方，最终质量 ≠ 目标（钢 7.85 对铝 2.7，差 2.9 倍）。
            # 只有「所有单元同密度」的均匀解才等价，而优化器不会给均匀解。
            rhos = sorted({mats.get(m) or 0.0 for m in groups})
            raise SystemExit(
                "设计域含 %d 种材料（RHO %s t/mm³），%s kg 的质量预算不能折算成体积分数。\n"
                "VOLFRAC 约束的是体积占比，优化器会把材料优先放到位刚度高的地方，"
                "最终质量与目标不相等。两条出路：\n"
                "  1) 改给 budget.volume_fraction，并用 postprocess 的 mass_density_kg 复核实际质量；\n"
                "  2) 按材料拆批次（selection=pids 每次只给同一种材料的件），单材料折算才是精确的。"
                % (len(groups), rhos, float(target_kg)))
        volfrac = float(target_kg) / mass_kg
        if volfrac > 1.0:
            raise SystemExit("质量预算 %.3f kg 超过全保留质量 %.3f kg" % (target_kg, mass_kg))
        cfg.setdefault("budget", {})["volume_fraction"] = volfrac
    volfrac = 0.1 if volfrac is None else float(volfrac)
    mindim = float(cfg.get("mindim", 20.0))
    desmax = int(desmax_for(cfg))

    print("模型 %s：GRID %d，壳单元 %d，最大单元号 %d" %
          (os.path.basename(model), len(coords), len(shells), max_eid))
    if meta["includes"]:
        print("  INCLUDE 已展开 %d 个：%s" % (len(meta["includes"]),
                                            ", ".join(meta["includes"][:6])))
    if meta["large_fields"]:
        print("  大字段卡 %d 行（16 列解析）" % meta["large_fields"])
    print("选域=%s，选中 %d 单元（%.2f m^2，平均单元 %.1f mm），按材料分 %d 组"
          % ("sheet_metal" if layout else mode, len(picked), area / 1e6, elem_size, len(groups)))
    if any(drop.values()):
        nz_min = float((cfg.get("region") or {}).get("nz_min", 0.0))
        print("  滤掉：区域外 %d / 竖直板(nz<%.2f) %d / 非选域 PID %d / 节点缺失 %d"
              % (drop["region"], nz_min, drop["nz"], drop["pid"], drop["missing_node"]))
        if drop["nz"]:
            print("  !! 被 nz_min 滤掉的竖直板往往正是扭转刚度最有效的加强位置。"
                  "要保守估计增益上限，把 nz_min 设 0 再跑一次对比")
    if layout:
        print("全车钣金布局：%d 个 PID，叠层 %.2f mm，体积分数 %.5f，质量按最终密度场积分"
              % (len(cfg["pids"]), t, volfrac))
    else:
        print("加强层 t=%.2f mm，全保留 %.1f kg；体积分数 %.3f -> 约 %.1f kg%s"
              % (t, mass_kg, volfrac, mass_kg * volfrac,
                 "（按 %.2f kg 预算折算）" % float(target_kg) if target_kg is not None else ""))
    print("目标 SUBCASE %d（SPC=%s LOAD=%s），模式 %s，DESMAX=%d"
          % (sub_id, subs[sub_id]["has_spc"], subs[sub_id]["has_load"],
             (cfg.get("mode") or "quick"), desmax))
    ratio = mindim / elem_size if elem_size else 0.0
    if elem_size and not (3 <= ratio <= 12):
        print("  !! MINDIM=%.1f 是平均单元尺寸 %.1f mm 的 %.1f 倍，官方建议 3–12 倍"
              % (mindim, elem_size, ratio))
    if desmax < 40 and mindim > 0:
        print("  !! DESMAX=%d < 40：带 MINDIM 时只适合首轮筛选，正式方案用 mode=final" % desmax)

    if a.dry_run:
        print("dry-run：不写盘")
        return 0
    if not dst:
        raise SystemExit("没有输出路径：加 --out 或在 config 里写 out")

    out, info = build(cfg, lines, coords, pshell, mats, shells, max_eid, sub_id,
                      reuse_obj=(subs[sub_id]["desobj"]
                                 if response_kind(lines, subs[sub_id]["desobj"]) == "COMP"
                                 else None))
    os.makedirs(os.path.dirname(os.path.abspath(dst)), exist_ok=True)
    with open(dst, "w", encoding="ascii", errors="ignore") as fh:
        fh.write("\n".join(out) + "\n")
    for n in info["notes"]:
        print("  note: " + n)
    print("deck -> %s（%.1f MB，+%d 单元）" %
          (dst, os.path.getsize(dst) / 1e6, len(info["picked"])))

    eid_map, next_eid = {}, info["max_eid_old"]
    for mid in sorted(info["groups"]):
        for _kind, ns, _a in info["groups"][mid]:
            next_eid += 1
            eid_map[next_eid] = tuple(ns)

    problems, stats = ([], {}) if a.no_check else self_check(dst, info, eid_map)
    summary = dict(model=model, out=dst, units=units, moment_Nm=float(moment),
                   selected=len(info["picked"]), area_m2=round(area / 1e6, 4),
                   element_size_mm=round(elem_size, 2),
                   mass_full_kg=round(mass_kg, 2), thickness=t,
                   budget=dict(mode="volume", volume_fraction=volfrac,
                               mass_kg_target=budget.get("mass_kg_target")),
                   mass_budget_kg=round(mass_kg * volfrac, 2),
                   mindim=mindim, mindim_ratio=round(ratio, 1),
                   mode=(cfg.get("mode") or "quick"), desmax=info["desmax"],
                   selection=info["mode"], target_subcase=sub_id,
                   overlay_pids={str(m): p for m, p in info["pid_of_mid"].items()},
                   max_eid_old=info["max_eid_old"], max_eid_new=info["max_eid_new"],
                   includes=meta["includes"], large_field_lines=meta["large_fields"],
                   region=cfg.get("region"), pids=cfg.get("pids"),
                   dropped=info.get("dropped"),
                   self_check=stats, problems=problems)
    if layout:
        # build() numbers overlay elements by sorted MID, then original selection order.
        first = info["max_eid_old"] + 1
        by_mid = {}
        for _, ns, pid, _ in info["picked"]:
            by_mid.setdefault(pshell[pid][0], []).append((pid, ns))
        mapping = os.path.splitext(dst)[0] + "_locations.csv"
        with open(mapping, "w", encoding="utf-8", newline="") as fh:
            writer = csv.writer(fh)
            writer.writerow(["eid", "source_pid", "x_mm", "y_mm", "z_mm"])
            for mid in sorted(by_mid):
                for pid, ns in by_mid[mid]:
                    xyz = centroid([coords[n] for n in ns])
                    writer.writerow([first, pid] + [round(v, 4) for v in xyz])
                    first += 1
        summary.update(selection="sheet_metal", purpose="layout_only", sheet_pids=cfg["pids"],
                       locations=os.path.basename(mapping), mass_budget_kg=None,
                       sheet_inventory=os.path.abspath(path))
    side = os.path.splitext(dst)[0] + "_summary.json"
    with open(side, "w", encoding="utf-8") as fh:
        json.dump(summary, fh, indent=2, ensure_ascii=False)
    print("摘要 -> %s" % side)

    if problems:
        for p in problems:
            print("!! " + p, file=sys.stderr)
        return 2
    if not a.no_check:
        print("自检通过：%d 个 overlay 单元共用原节点，%d 张 DTPL，DESOBJ/DESGLB 各 1 处"
              % (stats["n_new"], stats["dtpl"]))
    return 0


if __name__ == "__main__":
    sys.exit(main())
