---
name: biw-stiffness-report
description: 把前处理四张交付表与 OptiStruct 优化产物汇总成一份可追溯的单文件 HTML 报告——前处理覆盖、质检门禁、G0 基线、G1 料厚灵敏度 Top-N、G2 叠层拓扑阈值扫描，每个数字都带来源文件与时间戳。当用户要"生成刚度优化报告""出一份 HTML 汇报""把这些结果整理成看板""上评审会要用的材料""汇总灵敏度/拓扑结果"，或跑完 biw-optimization-workflow 想把 G0/G1/G2 结果落成文档时使用。纯离线、不依赖 ANSA、不解析原始 .out/.sens/.dens、不生成 PPTX。**只在结果已经存在、要成文时用**——要建工况用 biw-stiffness-header，要跑灵敏度/拓扑用另两个技能，本技能不求解。
metadata:
  agent_created: true
---

# BIW 刚度优化报告（HTML）

## 用途

把散在五个地方的数收成一份能给人看的文档：`00_分类表.csv`、三张连接清单、`08_日志` 的自证 json、
`sens_rank.csv`、`postprocess.py` 的 json。产物是**单文件自包含 HTML**（内联 CSS + 内联 SVG），
双击就能开，不需要网络、不需要装包。

不做 PPTX：母版绑死一家模板、换项目就废，而真正被反复查看的是全量零件表和阈值扫描，
HTML 一次做好能复用五年。要上会再从 `report_context.json` 生成 PPT 即可。

## 何时用

- 跑完 `biw-optimization-workflow`，要把 G0/G1/G2 落成文档；
- 想一眼看出「哪一页现在是空的、缺哪个文件」；
- 需要一份带出处的记录，供别人复核某个刚度增量是怎么来的。

不适用：只想要灵敏度排序图（用 `biw-thickness-sensitivity/scripts/make_report.py`）；
只想要密度云图（在 HyperView / ANSA 里看）。

## 核心纪律：渲染层不做业务口径算术

```
原始产物 ──(上游技能自己的 parser)──> 归一化 CSV/JSON
                                            │
                                    collect_context.py   ← 唯一的计算层
                                            │
                                    report_context.json
                                            │
                                     build_html.py       ← 只读字段，不算指标
                                            │
                                      report.html
```

- **不解析原始文件**。`.sens` 交给 `parse_sens.py`，`.dens` 交给 `postprocess.py`，
  `.out`/`.f06` **本技能一律不碰**（见下节）。
- **任何会出现在结论里的数**（百分比、效率、ΔK、汇总、KPI）只在 `collect_context.py`
  算一次。模板里再算一遍，就会出现「报告里的数」和「json 里的数」不一致——这是最难查的一类错。
- **布局算术不在此列**：条形图宽度占比、KB 换算、FAIL/WARNING 计数这类只影响长什么样、
  不进结论的算式，`build_html.py` 里可以直接写（`v * 100.0 / total` 之流）。
  纪律卡的是指标口径，不是 CSS 几何。
- **结论句由脚本拼**。`findings` 数组是确定性字符串，不是自由撰写。要改口径回脚本改。

## 刻意不解析 `.out` / `.f06`

G0 基线指标目前**只认 `plan.json` 里已经算好、带 source 的标量**，不用解析器从 `.out` 里抠。

整车总质量优先取 `plan.json:baseline.mass_total`（kg，附 `mass_source`），由编排层读取
OptiStruct 静力 `.out` 的 Volume/Mass 行并转换。G1 `sens_meta.mass_kg` 来自壳面积×厚度×密度
时标 `mass_basis: shell_geometry_estimate`，不能用于总质量 KPI，因为它可能缺少实体、集中质量和 NSM。
仅在 G1 元数据明确为 `solver_total` 时允许复用；历史无来源或壳估算均保留为待补总质量。

原因：没有真实样本时写出来的解析器，会在三个地方静默出错——`SUBCASE` 编号漂移、
单位制（N-mm-tonne vs N-m-kg）、干模态是否含前 6 阶刚体模态。错了报告本身看不出来，
只会把第 1 阶弹性模态当刚体模态报上去。等本地积累了真实 `.out` 样本，再单独加
`parse_out.py` 并配离线测试，那时才允许接进来。

## 缺数据的行为

任一数据块缺失 → `status: "not_provided"`，页面渲染成虚线空框并写明**补哪个参数**。
**「未提供」不是 0**：0 在工程图里是一个有意义的结论，不能拿来占位。

门禁三档：`FAIL` 不能上会、`WARNING` 能看但须标注、`PASS` 通过。判定「同家族取 mtime 最新」——
`_adh_verify.json` 与 `_adh_verify_forced.json` 同时存在时只采信后者，否则历史失败会永远挂在报告上
（2026-12-13 在 `BIW_run_20261205` 上真实踩到过：旧版报 `thickness_not_collapsed=False`，
强制 0.3 mm 后新版是 `True`，误采旧版会把已修好的项报成红的）。

## 命令

```bash
# 只做前处理 + 门禁（个人研究阶段最常见）
python scripts/collect_context.py --run-dir <BIW_run_xxx> \
       --out report_context.json
python scripts/build_html.py report_context.json -o report.html

# 接上优化阶段
python scripts/collect_context.py --run-dir <BIW_run_xxx> \
       --plan plan.json \
       --g1-dir <含 sens_rank.csv + sens_meta.json 的目录> \
       --g2-dir <postprocess.py 的产出目录> \
       --out report_context.json
```

`--run-dir` 的目录约定（缺哪个就少哪块）：

| 角色 | 相对路径 |
|---|---|
| 零件分类 | `00_分类表.csv` |
| 焊点 / 焊缝 / 胶粘 | `03_焊点/焊点清单.csv`、`04_焊缝/焊缝清单.csv`、`05_胶粘/胶粘清单.csv` |
| 材料 | `materials.json`（`{_meta, by_part_code}`） |
| 回读自证 | `08_日志/**/*verify*.json`、`_runs/**` |
| 隔离件 | 任意 `_failed/` 目录 |

## 报告七节

| 节 | 消费 | 内容 |
|---|---|---|
| 01 执行摘要 | `kpi` / `findings` | 四张 KPI 卡、确定性结论、阶段就绪度 |
| 02 质检门禁 | `gates` | FAIL/WARNING 置顶，PASS 折叠；采信版本可追溯 |
| 03 前处理交付 | `preprocess` | 分类分布、三类连接条目与几何尺度、材料待核数 |
| 04 G0 基线 | `g0` | 工况参数 + 基线指标及其出处 |
| 05 G1 灵敏度 | `g1` | Top-15 横向条形图（蓝=加厚变刚，红=反变软）+ 排序表 |
| 06 G2 拓扑 | `g2` | 设计域摘要 + 阈值扫描表（面积/等效厚度/增重） |
| 07 数据溯源 | `sources` | 每个输入文件的路径、mtime、是否存在 |

## 防幻觉规则

Agent 撰写任何附加说明时，**只能引用 `report_context.json` 里已成型的字段**（如
`g1.agg.top10_pct10`、`gates[].detail`）。禁止自己去读原始 `.f06` / `.csv` 算差值，
禁止在报告里手改数字。要加新指标，改 `collect_context.py` 并补测试。

## 示例

`examples/report_demo.html` 是用 `tests/fixtures/` 的假数据生成的完整演示，可直接双击看版式。
其中的 G1 灵敏度、G2 阈值数字**不是任何真实项目的结论**，只用于验证排版。

## 测试

```bash
python tests/test_report.py      # 离线，无 ANSA、无网络
```

覆盖：空 run 目录不崩、缺表标 not_provided、sens 口径与 `make_report.py` 一致、
verify 家族取最新、材料待核计入 WARNING、HTML 转义与「未提供」不显示为 0。
