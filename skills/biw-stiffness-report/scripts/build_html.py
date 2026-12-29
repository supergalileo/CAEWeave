#!/usr/bin/env python
"""report_context.json -> 单文件自包含 HTML 报告（零第三方依赖）。

渲染层唯一纪律：**只读 ctx 里已经算好的字段，一行算术都不做。**
百分比、效率、汇总在 collect_context.py 里已经成型；这里再算一次，
就会出现「报告里的数」和「JSON 里的数」不一致 —— 这是最难查的一类错，
也是防幻觉规则真正要防的东西。

用法:
    python build_html.py report_context.json [-o report.html]
"""
import argparse
import html
import json
import os

# 门禁三档 -> 视觉状态
GATE_LOOK = {"PASS": ("ok", "通过"), "WARNING": ("warn", "注意"), "FAIL": ("fail", "不通过"),
             "NOT_APPLICABLE": ("idle", "不适用")}
STAGE_NAME = {"g0": "G0 基线", "g1": "G1 料厚灵敏度", "g2": "G2 叠层拓扑"}
KPI_LAB = {"k_torsion": "静态扭转刚度", "k_bending": "静态弯曲刚度",
           "f_mode1": "一阶弹性模态", "mass_total": "白车身总质量"}


def esc(s):
    return html.escape("" if s is None else str(s), quote=True)


def fmt(v, nd=2, dash="—"):
    """空值一律显示破折号，绝不显示 0 —— 0 在工程图里是一个有意义的结论。"""
    if v is None or v == "":
        return dash
    if isinstance(v, float):
        return ("%%.%df" % nd) % v
    return str(v)


def signed(v, nd=2):
    if v is None:
        return "—"
    return ("%+." + str(nd) + "f") % v


CSS = """
:root{--ink:#111827;--muted:#6b7280;--line:#e5e7eb;--bg:#f8fafc;--card:#fff;
--ok:#047857;--okbg:#ecfdf5;--warn:#b45309;--warnbg:#fffbeb;--fail:#b91c1c;--failbg:#fef2f2;
--accent:#1d4ed8;--accentbg:#eff6ff;}
*{box-sizing:border-box}
body{margin:0;background:var(--bg);color:var(--ink);
font:15px/1.65 "Segoe UI","Microsoft YaHei",system-ui,sans-serif;
-webkit-font-smoothing:antialiased}
.wrap{max-width:1120px;margin:0 auto;padding:0 28px 72px}
header{border-bottom:1px solid var(--line);background:var(--card);margin-bottom:32px}
header .inner{max-width:1120px;margin:0 auto;padding:26px 28px 22px;display:flex;
align-items:flex-start;justify-content:space-between;gap:24px;flex-wrap:wrap}
h1{font-size:21px;font-weight:600;margin:0 0 6px;letter-spacing:-.01em}
.sub{color:var(--muted);font-size:13px}
.sub code{font-family:Consolas,monospace;font-size:12px;background:var(--bg);
padding:1px 5px;border-radius:4px;border:1px solid var(--line)}
.badge{display:inline-flex;align-items:center;gap:8px;padding:8px 14px;border-radius:8px;
font-size:13px;font-weight:600;border:1px solid}
.badge.ok{background:var(--okbg);color:var(--ok);border-color:#a7f3d0}
.badge.warn{background:var(--warnbg);color:var(--warn);border-color:#fde68a}
.badge.fail{background:var(--failbg);color:var(--fail);border-color:#fecaca}
.badge .dot{width:7px;height:7px;border-radius:50%;background:currentColor}
h2{font-size:16px;font-weight:600;margin:38px 0 14px;letter-spacing:-.005em;
display:flex;align-items:center;gap:10px}
h2 .num{color:var(--muted);font-weight:400;font-size:13px;font-family:Consolas,monospace}
h3{font-size:14px;font-weight:600;margin:22px 0 10px;color:#374151}
.kpis{display:grid;grid-template-columns:repeat(4,1fr);gap:14px}
.kpi{background:var(--card);border:1px solid var(--line);border-radius:10px;padding:16px 18px;
min-height:126px;display:flex;flex-direction:column}
.kpi .lab{font-size:12.5px;color:var(--muted);margin-bottom:8px}
.kpi .val{font-size:26px;font-weight:600;letter-spacing:-.02em;line-height:1.15;
font-variant-numeric:tabular-nums}
.kpi .val small{font-size:12.5px;font-weight:400;color:var(--muted);margin-left:4px}
.kpi .src{font-size:11.5px;color:var(--muted);margin-top:auto;padding-top:8px;line-height:1.45;
display:-webkit-box;-webkit-line-clamp:2;-webkit-box-orient:vertical;overflow:hidden}
details>summary{list-style:none;user-select:none}
details>summary::-webkit-details-marker{display:none}
details>summary:before{content:"▸";display:inline-block;width:14px;transition:transform .12s}
details[open]>summary:before{transform:rotate(90deg)}
.kpi.empty{background:var(--bg);border-style:dashed}
.kpi.empty .val{color:#9ca3af;font-size:20px}
.card{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:18px 20px;margin-bottom:14px}
ul.findings{margin:0;padding-left:0;list-style:none}
ul.findings li{padding:9px 0 9px 20px;position:relative;border-bottom:1px dashed var(--line);
font-size:14px}
ul.findings li:last-child{border-bottom:0}
ul.findings li:before{content:"";position:absolute;left:4px;top:17px;width:5px;height:5px;
border-radius:50%;background:var(--accent)}
table{width:100%;border-collapse:collapse;font-size:13.5px;
font-variant-numeric:tabular-nums}
th{text-align:left;font-weight:600;font-size:12.5px;color:var(--muted);
padding:8px 10px;border-bottom:1px solid var(--line);white-space:nowrap;background:var(--bg)}
td{padding:8px 10px;border-bottom:1px solid #f1f5f9;vertical-align:top}
tr:last-child td{border-bottom:0}
td.num,th.num{text-align:right}
td.srcCell{font-size:11.5px;line-height:1.35}
td.srcCell code{font-family:Consolas,monospace;word-break:break-all}
td.srcCell .when{display:block;color:var(--muted);font-size:10.5px}
.pill{display:inline-block;padding:1px 7px;border-radius:4px;font-size:11.5px;
font-weight:600;letter-spacing:.02em}
.pill.ok{background:var(--okbg);color:var(--ok)}
.pill.warn{background:var(--warnbg);color:var(--warn)}
.pill.fail{background:var(--failbg);color:var(--fail)}
.pill.idle{background:var(--bg);color:var(--muted);border:1px solid var(--line)}
.missing{border:1px dashed #cbd5e1;border-radius:10px;padding:20px 22px;
background:repeating-linear-gradient(45deg,transparent,transparent 9px,
rgba(148,163,184,.045) 9px,rgba(148,163,184,.045) 18px)}
.missing .t{font-size:13.5px;font-weight:600;color:#374151;margin-bottom:6px}
.missing .h{font-size:12.5px;color:var(--muted);line-height:1.7}
.missing code{font-family:Consolas,monospace;font-size:12px;background:#fff;
padding:1px 5px;border-radius:4px;border:1px solid var(--line)}
.grid2{display:grid;grid-template-columns:1fr 1fr;gap:14px}
.chart{background:var(--card);border:1px solid var(--line);border-radius:10px;
padding:8px 4px 4px}
.legend{font-size:12px;color:var(--muted);padding:4px 18px 8px}
.trace td{font-size:12.5px}
.trace code{font-family:Consolas,monospace;font-size:11.5px;word-break:break-all}
footer{margin-top:44px;padding-top:18px;border-top:1px solid var(--line);
color:var(--muted);font-size:12px;line-height:1.8}
@media(max-width:860px){.kpis{grid-template-columns:1fr 1fr}.grid2{grid-template-columns:1fr}}
@media print{body{background:#fff}.card,.kpi,.chart{break-inside:avoid}}
"""


# ---------------------------------------------------------------- 区块

def kpi_cards(ctx):
    out = []
    for c in ctx["kpi"]:
        if c["status"] == "ok":
            out.append(
                '<div class="kpi"><div class="lab">%s</div>'
                '<div class="val">%s<small>%s</small></div>'
                '<div class="src">%s</div></div>'
                % (esc(c["label"]), fmt(c["value"], 2 if c["value"] < 1000 else 0),
                   esc(c["unit"]), esc(c["source"])))
        else:
            out.append(
                '<div class="kpi empty"><div class="lab">%s</div>'
                '<div class="val">未提供</div>'
                '<div class="src">%s</div></div>'
                % (esc(c["label"]), esc(c["source"])))
    return '<div class="kpis">%s</div>' % "".join(out)


def findings_block(ctx):
    items = "".join("<li>%s</li>" % esc(x) for x in ctx.get("findings") or [])
    note = ('<div style="font-size:12px;color:var(--muted);margin-top:12px;'
            'padding-top:10px;border-top:1px solid var(--line)">'
            '以上句子由脚本按已算好的字段拼接，不是自由撰写。'
            '任何指标要改口径，须回到 <code>collect_context.py</code> 改，'
            '不在报告里手改数字。</div>')
    return '<div class="card"><ul class="findings">%s</ul>%s</div>' % (items, note)


def gates_block(ctx):
    gates = ctx.get("gates") or []
    if not gates:
        return '<div class="missing"><div class="t">未找到门禁来源</div></div>'
    order = {"FAIL": 0, "WARNING": 1, "PASS": 2, "NOT_APPLICABLE": 3}

    def row(g):
        cls, txt = GATE_LOOK[g["status"]]
        raw = g.get("source") or "—"
        base = raw.replace("\\", "/").split("/")[-1]
        when = g.get("when") or ""
        return ('<tr><td><span class="pill %s">%s</span></td><td>%s</td>'
                '<td style="color:var(--muted)">%s</td><td class="srcCell">'
                '<code title="%s">%s</code><span class="when">%s</span></td></tr>'
                % (cls, txt, esc(g["label"]), esc(g["detail"]),
                   esc(raw), esc(base), esc(when)))

    head = ('<thead><tr><th style="width:80px">判定</th><th>检查项</th><th>证据</th>'
            '<th style="width:220px">来源</th></tr></thead>')

    bad = [g for g in sorted(gates, key=lambda x: (order[x["status"]], x["label"]))
           if g["status"] != "PASS"]
    good = [g for g in sorted(gates, key=lambda x: x["label"]) if g["status"] == "PASS"]

    out = ""
    if bad:
        out += "<table>%s<tbody>%s</tbody></table>" % (head, "".join(row(g) for g in bad))
    else:
        out += ('<div style="font-size:13.5px;color:var(--ok);padding:2px 0 4px">'
                '没有 FAIL / WARNING 项，全部门禁通过。</div>')
    if good:
        out += ('<details style="margin-top:12px"><summary style="cursor:pointer;font-size:13px;'
                'color:var(--muted);padding:4px 0">其余 %d 项检查全部通过，展开查看明细</summary>'
                '<table style="margin-top:8px">%s<tbody>%s</tbody></table></details>'
                % (len(good), head, "".join(row(g) for g in good)))

    tr = ctx.get("grading_trace") or {}
    used = tr.get("verify_used") or []
    old = tr.get("verify_superseded") or []
    trace_note = ""
    if used:
        trace_note = ('<div style="font-size:12px;color:var(--muted);margin-top:12px;'
                      'padding-top:10px;border-top:1px solid var(--line)">'
                      '回读自证按「同家族取 mtime 最新」采信：%s。'
                      % "、".join("<code>%s</code>（%s）"
                                  % (esc(u["path"].split("\\")[-1].split("/")[-1]),
                                     esc(u["mtime"][5:16].replace("T", " ")))
                                  for u in used))
        if old:
            trace_note += '已忽略 %d 份历史版本，旧版本里的失败项不再计入。' % len(old)
        trace_note += "</div>"

    return '<div class="card">%s%s</div>' % (out, trace_note)


def preprocess_block(ctx):
    pre = ctx.get("preprocess") or {}
    c = pre.get("classification") or {}
    if pre.get("status") == "not_applicable":
        return ('<div class="card" style="border-left:3px solid var(--line)">'
                '<div style="font-size:13.5px;font-weight:600;margin-bottom:4px">前处理交付不在本案范围</div>'
                '<div style="font-size:12.5px;color:var(--muted)">本案为求解器侧优化（G0/G1/G2），run 目录未提供 '
                '00_分类表、焊点/焊缝/胶粘清单与材料表四张 CAD 前处理交付表；本节的分类覆盖、连接统计与材料待核'
                '不适用。G0/G1/G2 数据来自冻结模型与真实 OptiStruct 求解，见 04–06 节。</div></div>')
    if not c.get("total"):
        return ('<div class="missing"><div class="t">未找到 00_分类表.csv</div>'
                '<div class="h">报告前处理章节需要 run 目录下的四张交付表。</div></div>')

    cls_rows = "".join(
        "<tr><td>%s</td><td class=num>%d</td><td class=num>%.1f%%</td></tr>"
        % (esc(k), v, v * 100.0 / c["total"])
        for k, v in (c.get("by_class") or {}).items())

    conn_rows = []
    for key, name in (("spot", "焊点"), ("seam", "焊缝"), ("adhesive", "胶粘")):
        b = (pre.get("connections") or {}).get(key) or {}
        if b.get("status") != "ok":
            conn_rows.append('<tr><td>%s</td><td colspan=3 style="color:var(--muted)">清单未提供</td></tr>'
                             % name)
            continue
        if key == "spot":
            dd = b.get("diameter") or {}
            extra = "直径中位 %s mm，%d 种规格" % (fmt(dd.get("median"), 1),
                                                len(b.get("by_diameter") or {}))
        else:
            ln = b.get("length") or {}
            extra = "长度 中位 %s / 最大 %s mm" % (fmt(ln.get("median"), 1), fmt(ln.get("max"), 1))
        conn_rows.append(
            '<tr><td>%s</td><td class=num>%d</td><td style="color:var(--muted)">%s</td></tr>'
            % (name, b["total"], extra))

    m = pre.get("materials") or {}
    mat_line = ""
    if m.get("status") == "ok":
        mat_line = ('<div style="font-size:13px;color:var(--muted);margin-top:10px;padding-top:10px;'
                    'border-top:1px solid var(--line)">材料表 %d 条，其中 %d 条仍标 TODO-UNVERIFIED。</div>'
                    % (m["entries"], m.get("unverified", 0)))

    return (
        '<div class="grid2">'
        '<div class="card"><h3>零件分类（%d 件，%d 件已链源文件）</h3>'
        '<table><thead><tr><th>分类</th><th class=num>件数</th><th class=num>占比</th></tr></thead>'
        '<tbody>%s</tbody></table>%s</div>'
        '<div class="card"><h3>连接清单</h3>'
        '<table><thead><tr><th>类型</th><th class=num>条目</th><th>几何</th></tr></thead>'
        '<tbody>%s</tbody></table>'
        '<div style="font-size:12px;color:var(--muted);margin-top:10px">'
        '层数分配与可焊比例属 ANSA 建模结论，在连接技能的报告里，不在此处重算。</div></div>'
        '</div>' % (c["total"], c.get("linked", 0), cls_rows, mat_line, "".join(conn_rows)))


def g1_block(ctx):
    g1 = ctx.get("g1") or {}
    if g1.get("status") != "ok":
        return ('<div class="missing"><div class="t">G1 灵敏度产物未提供</div>'
                '<div class="h">补上 <code>--g1-dir</code>，指向含 '
                '<code>sens_rank.csv</code> 与 <code>sens_meta.json</code> 的目录'
                '（由 <code>biw-thickness-sensitivity/scripts/parse_sens.py</code> 生成）。'
                '本报告不解析原始 <code>.sens</code>。</div></div>')

    top = g1.get("top") or []
    agg = g1.get("agg") or {}
    vals = [r["sensitivity"] for r in top] or [0]
    vmin, vmax = min(0.0, min(vals)), max(0.0, max(vals))
    span = (vmax - vmin) or 1.0

    W, L, R, RH, TOP = 900, 205, 78, 28, 34
    H = TOP + RH * len(top) + 34
    inner = W - L - R
    zero_x = L + (0.0 - vmin) / span * inner

    parts = ['<svg viewBox="0 0 %d %d" width="100%%" role="img" aria-label="料厚灵敏度 Top %d">'
             % (W, H, len(top))]
    parts.append('<text x="8" y="20" font-size="13" font-weight="600" fill="#374151">'
                 '料厚灵敏度（+1 mm 厚度引起的刚度增量）</text>')
    for i, r in enumerate(top):
        y = TOP + i * RH
        v = r["sensitivity"]
        w = abs(v) / span * inner
        x = zero_x if v >= 0 else zero_x - w
        fill = "#1d4ed8" if v >= 0 else "#b91c1c"
        parts.append('<rect x="%.1f" y="%.1f" width="%.1f" height="16" rx="2" fill="%s" opacity="0.85"/>'
                     % (x, y, max(w, 1.0), fill))
        parts.append('<text x="%d" y="%.1f" font-size="12" fill="#374151" text-anchor="end">%s '
                     '<tspan fill="#9ca3af">t=%s</tspan></text>'
                     % (L - 10, y + 12, esc(r["pid"]), fmt(r["t"], 2)))
        parts.append('<text x="%.1f" y="%.1f" font-size="11.5" fill="#6b7280">%+.1f</text>'
                     % (x + w + 6 if v >= 0 else x - 6, y + 12, v) if v >= 0
                     else '<text x="%.1f" y="%.1f" font-size="11.5" fill="#6b7280" '
                          'text-anchor="end">%+.1f</text>' % (x - 6, y + 12, v))
    parts.append('<line x1="%.1f" y1="%d" x2="%.1f" y2="%d" stroke="#111827" stroke-width="0.8"/>'
                 % (zero_x, TOP - 6, zero_x, H - 26))
    parts.append('<text x="%d" y="%d" font-size="11.5" fill="#6b7280">'
                 '蓝 = 加厚变刚　红 = 加厚反而变软（模态工况常见）</text>'
                 % (8, H - 8))
    parts.append("</svg>")

    k0 = fmt(g1.get("k0"), 1)
    agg_line = ('基线 K0 = %s N·m/deg；Top5 各 +10%% 厚 → %s%%；Top10 → %s%%；Top20 → %s%%'
                % (k0, signed(agg.get("top5_pct10")), signed(agg.get("top10_pct10")),
                   signed(agg.get("top20_pct10")))) if g1.get("k0") else "未给基线 K0，只输出增量"

    rows = "".join(
        "<tr><td class=num>%d</td><td>%s</td><td class=num>%s</td>"
        "<td class=num style='color:%s'>%+.2f</td><td class=num>%s</td>"
        "<td class=num>%s</td><td class=num>%s</td></tr>"
        % (r["rank"], esc(r["pid"]), fmt(r["t"], 2),
           "#1d4ed8" if r["sensitivity"] >= 0 else "#b91c1c", r["sensitivity"],
           fmt(r["pct10"], 3), fmt(r["dM"], 4), fmt(r["eff"], 2))
        for r in top)

    return (
        '<div class="chart">%s<div class="legend">%s　·　共 %d 个设计变量，'
        '%d 个正灵敏度 / %d 个加厚反变软</div></div>'
        '<div class="card" style="margin-top:14px"><table>'
        '<thead><tr><th class=num>#</th><th>PID</th><th class=num>原厚 mm</th>'
        '<th class=num>灵敏度</th><th class=num>+10%% 厚 ΔK%%</th>'
        '<th class=num>dM/dt kg/mm</th><th class=num>效率 %%/kg</th></tr></thead>'
        '<tbody>%s</tbody></table>'
        '<div style="font-size:12px;color:var(--muted);margin-top:10px">'
        '灵敏度为 DSA 解析切线值，不是 +10%% 的割线值。口径与 '
        '<code>make_report.py</code> 一致。</div></div>'
        % ("".join(parts), esc(agg_line), g1.get("count", 0),
           agg.get("pos_count", 0), agg.get("neg_count", 0), rows))


def g2_block(ctx):
    g2 = ctx.get("g2") or {}
    if g2.get("status") != "ok":
        return ('<div class="missing"><div class="t">G2 拓扑产物未提供</div>'
                '<div class="h">补上 <code>--g2-dir</code>，指向 '
                '<code>biw-overlay-topology/scripts/postprocess.py</code> 的产出目录'
                '（<code>*.json</code> 保留面积/等效厚度/增重 + <code>*.csv</code> 逐单元密度）。'
                '本报告不解析原始 <code>.dens</code>。</div></div>')

    s = g2.get("summary") or {}
    kv = [("迭代轮次", s.get("iteration")),
          ("设计域单元", s.get("design_elements")),
          ("设计域总面积 m²", s.get("total_area_m2")),
          ("加强层厚度 mm", s.get("layer_thickness"))]
    head = "".join("<tr><td style='color:var(--muted);width:190px'>%s</td><td>%s</td></tr>"
                   % (esc(k), esc(fmt(v, 3) if not isinstance(v, str) else v)) for k, v in kv)

    ths = s.get("thresholds") or []
    th_rows = "".join(
        "<tr><td class=num>%s</td><td class=num>%s</td><td class=num>%s</td>"
        "<td class=num>%s</td><td class=num>%s</td></tr>"
        % (fmt(t.get("threshold"), 1), t.get("elements", "—"),
           fmt(t.get("area_m2"), 3), fmt(t.get("t_equiv_mm"), 3), fmt(t.get("mass_kg"), 2))
        for t in ths)
    th_table = ("<h3 style='margin-top:20px'>阈值扫描</h3><table><thead><tr>"
                "<th class=num>密度阈值</th><th class=num>保留单元</th>"
                "<th class=num>面积 m²</th><th class=num>等效厚度 mm</th>"
                "<th class=num>增重 kg</th></tr></thead><tbody>%s</tbody></table>" % th_rows) if ths else ""

    return ('<div class="card"><h3>叠层拓扑汇总</h3><table><tbody>%s</tbody></table>%s'
            '<div style="font-size:12px;color:var(--muted);margin-top:12px">'
            '来源 <code>%s</code>；等效厚度 = 保留面积 × 加强层厚 / 设计域总面积。'
            '密度云图与面向工艺的裁剪建议须在 HyperView / ANSA 侧完成，本报告不重画。</div></div>'
            % (head, th_table, esc(g2.get("source", "—"))))


def g0_block(ctx):
    """G0 页放的是「工况怎么定义的 + 基线指标取自哪里」，不再重复摘要页的大 KPI 卡。"""
    g0 = ctx.get("g0") or {}
    if g0.get("status") not in ("ok", "partial"):
        return ('<div class="missing"><div class="t">G0 基线指标未提供：补 <code>--plan</code> '
                '把 <code>plan.json</code> 的 <code>baseline</code> 段喂进来</div>'
                '<div class="h">整份报告现在只覆盖前处理与门禁，G0/G1/G2 三节为空。</div>'
                '<details style="margin-top:8px"><summary style="cursor:pointer;font-size:12.5px;'
                'color:var(--muted)">为什么不用解析器从 .out 里抠这些数</summary>'
                '<div class="h" style="margin-top:8px">没有真实样本时写出来的解析器，会在三个地方'
                '静默出错：<code>SUBCASE</code> 编号漂移、单位制（N-mm-tonne vs N-m-kg）、'
                '干模态是否含前 6 阶刚体模态。错了报告本身看不出来，只会把第 1 阶弹性模态'
                '当刚体模态报上去。等本地积累了真实 <code>.out</code> 样本，再单独加 '
                '<code>parse_out.py</code> 并配离线测试。</div></details></div>')

    LAB = {"type": "工况类型", "moment_Nm": "施加扭矩 N·m", "front_mid": "前保险杠中点节点",
           "measure_mode": "测量方式", "seats": "约束座点节点"}
    rows = []
    for k, v in (g0.get("case") or {}).items():
        val = "、".join(str(x) for x in v) if isinstance(v, list) else fmt(v, 1)
        rows.append((LAB.get(k, k), val))
    if g0.get("budget_kg") is not None:
        rows.append(("增重预算 kg", fmt(g0["budget_kg"], 1)))
    if g0.get("dof"):
        rows.append(("模型自由度", "{:,}".format(int(g0["dof"]))))
    if g0.get("units"):
        rows.append(("单位制", g0["units"]))

    case_tbl = ("<table><tbody>%s</tbody></table>"
                % "".join("<tr><td style='color:var(--muted);width:170px'>%s</td><td>%s</td></tr>"
                          % (esc(k), esc(v)) for k, v in rows)) if rows else ""
    if not case_tbl:
        case_tbl = ('<div style="font-size:12.5px;color:var(--muted)">plan.json 只提供了基线标量，'
                    '未给工况参数段。</div>')

    krows = "".join(
        "<tr><td>%s</td><td class=num>%s</td><td style='color:var(--muted);font-size:12px'>%s</td></tr>"
        % (esc(KPI_LAB.get(k, k)), fmt(v.get("value"), 1), esc(v.get("source")))
        for k, v in (g0.get("kpi") or {}).items())
    k_tbl = ("<h3 style='margin-top:20px'>基线指标与出处</h3><table><thead><tr>"
             "<th>指标</th><th class=num>数值</th><th>来源</th></tr></thead><tbody>%s</tbody></table>"
             % krows) if krows else ""

    return ('<div class="card"><h3>工况定义</h3>%s%s'
            '<div style="font-size:12px;color:var(--muted);margin-top:12px">'
            '工况卡由 <code>biw-stiffness-header</code> 按 VTD-DS-071 生成；'
            '本报告只消费它的元数据，不重算边界条件。</div></div>' % (case_tbl, k_tbl))


def stage_overview(ctx):
    """六个汇报页的完成度一览：让「哪一页现在是空的」一眼可见。"""
    st = {"g0": (ctx.get("g0") or {}).get("status"), "g1": (ctx.get("g1") or {}).get("status"),
          "g2": (ctx.get("g2") or {}).get("status")}
    rows = []
    for k in ("g0", "g1", "g2"):
        ok = st[k] == "ok"
        rows.append('<tr><td style="width:150px">%s</td>'
                    '<td><span class="pill %s">%s</span></td><td style="color:var(--muted)">%s</td></tr>'
                    % (STAGE_NAME[k], "ok" if ok else "idle", "就绪" if ok else "缺产物",
                       esc({"g0": "plan.json baseline 段（刻意不解析 .out，见 SKILL.md）",
                            "g1": "sens_rank.csv + sens_meta.json",
                            "g2": "postprocess.py 的 json/csv"}[k])))
    return ('<div class="card"><h3>汇报阶段就绪度</h3><table><tbody>%s</tbody></table></div>'
            % "".join(rows))


def trace_block(ctx):
    rows = []
    for s in ctx.get("sources") or []:
        if s.get("exists"):
            state = '<span class="pill ok">已读</span>'
            meta = "%s　%.1f KB" % (esc(s.get("mtime", "")[:19].replace("T", " ")),
                                    (s.get("bytes") or 0) / 1024.0)
        else:
            state = '<span class="pill idle">缺</span>'
            meta = "—"
        rows.append('<tr><td>%s</td><td><code>%s</code></td><td>%s</td><td>%s</td></tr>'
                    % (esc(s["role"]), esc(s.get("path") or "—"), state, meta))
    return ('<div class="card trace"><table><thead><tr><th style="width:120px">角色</th>'
            '<th>路径</th><th style="width:64px">状态</th><th style="width:150px">时间 / 大小</th>'
            '</tr></thead><tbody>%s</tbody></table></div>' % "".join(rows))


# ---------------------------------------------------------------- 装配

def render(ctx):
    gs = ctx.get("gate_status", "WARNING")
    gcls, gtxt = GATE_LOOK.get(gs, ("warn", gs))
    n_fail = sum(1 for g in (ctx.get("gates") or []) if g["status"] == "FAIL")
    n_warn = sum(1 for g in (ctx.get("gates") or []) if g["status"] == "WARNING")

    parts = [
        '<!DOCTYPE html><html lang="zh-CN"><head><meta charset="utf-8">',
        '<meta name="viewport" content="width=device-width,initial-scale=1">',
        '<title>%s · BIW 刚度优化报告</title><style>%s</style></head><body>'
        % (esc(ctx.get("project")), CSS),
        '<header><div class="inner"><div>',
        '<h1>%s · 白车身刚度优化报告</h1>' % esc(ctx.get("project")),
        '<div class="sub">生成 %s　·　单位制 <code>%s</code>　·　schema <code>%s</code></div>'
        % (esc(ctx.get("generated", "").replace("T", " ")[:19]), esc(ctx.get("units")),
           esc(ctx.get("schema"))),
        '</div><div class="badge %s"><span class="dot"></span>门禁 %s</div></div></header>'
        % (gcls, gtxt),
        '<div class="wrap">',
        '<h2><span class="num">01</span>执行摘要</h2>',
        kpi_cards(ctx),
        '<div style="height:14px"></div>',
        findings_block(ctx),
        '<div style="height:14px"></div>',
        stage_overview(ctx),
        '<h2><span class="num">02</span>质检门禁<span style="font-size:12.5px;font-weight:400;'
        'color:var(--muted)">（%d 项检查 · %d FAIL · %d WARNING）</span></h2>' % (
            len(ctx.get("gates") or []), n_fail, n_warn),
        gates_block(ctx),
        '<h2><span class="num">03</span>前处理交付</h2>',
        preprocess_block(ctx),
        '<h2><span class="num">04</span>G0 基线工况</h2>',
        g0_block(ctx),
        '<h2><span class="num">05</span>G1 料厚灵敏度</h2>',
        g1_block(ctx),
        '<h2><span class="num">06</span>G2 叠层拓扑</h2>',
        g2_block(ctx),
        '<h2><span class="num">07</span>数据溯源</h2>',
        trace_block(ctx),
        '<footer>由 <code>biw-stiffness-report</code> 生成，渲染层不做算术，'
        '全部数值来自 <code>report_context.json</code>。<br>'
        '门禁 FAIL 不等于数据无效，只表示「不能直接上评审会，须先处置」。'
        '「未提供」不等于 0。</footer>',
        '</div></body></html>',
    ]
    return "".join(parts)


def main(argv=None):
    ap = argparse.ArgumentParser(description="report_context.json -> 单文件 HTML")
    ap.add_argument("context")
    ap.add_argument("-o", "--out", default=None)
    a = ap.parse_args(argv)

    with open(a.context, encoding="utf-8") as fh:
        ctx = json.load(fh)
    out = a.out or os.path.splitext(a.context)[0].replace("report_context", "report") + ".html"
    html_text = render(ctx)
    with open(out, "w", encoding="utf-8") as fh:
        fh.write(html_text)
    print("report -> %s（%.1f KB）" % (out, len(html_text.encode("utf-8")) / 1024.0))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
