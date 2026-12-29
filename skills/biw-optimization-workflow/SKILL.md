---
name: biw-optimization-workflow
description: 编排白车身刚度优化的 G0 基线、G1 料厚灵敏度和 G2 叠层壳拓扑；通过 plan.json 管理统一工况、基线校验、候选件、质量预算及迭代门禁。适用于 BIW 刚度优化方案、灵敏度与局部加强布局联动、交接以及工程复核。求解与模型构建由相应技能执行，真实设计增益需要独立静力复算。
metadata:
  agent_created: true
---

# BIW 刚度优化编排（G0 → G1 → G2）

## 用途

两个技能各自都能独立用，但中间的交接一直是人肉：从 `sens_rank.csv` 挑 PID、手填进叠层 config、
再把两边的 K 抄到一张表里比。三个人做会得到三份不一样的结果，而且**错了看不出来**。

本技能只做三件事：

1. **钉口径**：扭矩、四个座点、保险杠中点、测量方式、单位、基线 K，全部写进一份 `plan.json`；
2. **设门禁**：DSA 读回的 K0 与 G0 差 >1% → 停；候选件一条都不剩 → 停；G2 没收敛 → 报告里不许出现"提升"；
3. **生成下一阶段的 config**：用候选 PID 和 kg 预算写 overlays config，体积分数折算交给
   `biw-overlay-topology` 自己做（它知道面积和密度）。

## 何时用

- 已经跑过（或准备跑）料厚灵敏度，要接着定局部加强位置；
- 要做「给定增重预算，扭转刚度最大化」的方案对比；
- 需要一份能交给别人复核的流程记录（哪台机器、哪个 commit、什么基线）。

单独的灵敏度、密度图和 G3 加强板任务分别使用 `biw-thickness-sensitivity`、
`biw-overlay-topology`、`biw-reinforcement-patch`。

## 全车钣金加强位置筛选

当任务是让求解器在全车钣金中寻找加强位置，优先走 **G0 → 钣金归属核查 → G2 → 设计师交接**。
沿用已核实的 G0 模型和工况，直接使用 [叠层拓扑技能](../biw-overlay-topology/SKILL.md) 的
`selection=sheet_metal`。G1 排名只可作为解读参考。不要运行下方局部路线的
`candidates`、`overlay-config`、`gate --stage all` 或要求 G1 的报告流程。
逐项对照 G0 的模型、工况号、边界、单位和扭矩，复核全车范围、体积分数、求解可行性和密度分布。
以位置建议和设计师交接清单结束。无需生成加强板、连接模型或 R1，不能声称真实增刚效果。

## 局部候选路线的门禁

| 门 | 判据 | 不过怎么办 |
|---|---|---|
| **G0 基线** | `.out` 里读到 K（compliance 或 KTOR），>0；两种算法都在时相差 ≤1% | 口径不一致：先统一约束点/测量点/扭矩，别往下走 |
| **G1 候选件** | `sens_meta.json` 的 k0 与 G0 相差 ≤1%；`dK>0` 的件按 \|dK\|/kg 排序取 Top-N | 缺 k0 或 G0 基线 → `candidates` 默认拒绝；`--allow-unverified` 放行后 gate 仍标红。全为负 → 大概率 fl/fr 或 `response_sign` 配反，先查符号 |
| **口径核对** | `check-config`：带 `--arm-mm` 的 plan 校验 DSA 同序测点、完整 SPC、前座力偶大小/方向、力臂；overlay 核对基线 deck、工况号、单位、PID 子集及 kg 预算 | 先确认真实节点坐标和功能，再对照 G0 卡片；仅 K 一致无法证明边界相同 |
| **G2 布局** | `g2-done` 回填 postprocess 迭代史：实际末两轮 K 相对变化及体积分数绝对变化都 ≤0.5% / 0.005，且有完整数据，判为数值稳定 | 结合求解器结束语、约束可行性及密度场成熟度，再决定布局价值 |
| **结论** | 厚度方案经独立 SOL 101 复算后可给实际厚度增益；G2 加强板须经 G3（真实板 + 偏置 + 焊点）复算 | 工程结果附同工况、质量、模型差异及求解证据 |

## 命令

```bash
# G0：写 plan（口径一次写死）
python scripts/plan.py init --out plan.json --model <case>/torsion.fem \
       --project BIW --moment 2000 --seats <fl,fr,rl,rr> \
       --front-mid <node> --arm-mm <实际前座Y间距> --budget-kg 3.0

# G0：把基线 K 读进来（跑完静力/灵敏度之后）
python scripts/plan.py baseline --plan plan.json --out-file out/cases/torsion.out

# G1：选候选件（sens_rank.csv / sens_meta.json 由 biw-thickness-sensitivity 产出）
#     缺 k0 时默认拒绝，确认口径无法核对再加 --allow-unverified（gate 会标红）
python scripts/plan.py candidates --plan plan.json \
       --sens out/sens/sens_rank.csv --meta out/sens/sens_meta.json --top 6

# 跑求解前：核对手写 config 与 plan 的口径（座点顺序/扭矩/PID/预算）
python scripts/plan.py check-config --plan plan.json \
       --dsa-config <case>/sens.json --overlay-config out/overlay.json

# G2：生成叠层拓扑 config（kg 预算原样传下去）
python scripts/plan.py overlay-config --plan plan.json --out-config out/overlay.json --mode quick
# 混合材料候选中，按已确认的单一 MID 与工程区域选择 G1 子集
python scripts/plan.py overlay-config --plan plan.json --out-config out/overlay.json --mode quick --pids <pid1,pid2>

# G2：优化跑完，把 postprocess 的迭代史写回来判收敛
python scripts/plan.py g2-done --plan plan.json --post out/topo_post.json

# 复核门禁 / 出报告
python scripts/plan.py gate --plan plan.json --stage all
python scripts/plan.py report --plan plan.json --out out/opt_report.md
```

中间两条求解命令仍由各自的技能执行（本技能不包装求解器）：

```bash
python skills/biw-thickness-sensitivity/scripts/build_dsa_deck.py <case>/sens.json
python skills/biw-thickness-sensitivity/scripts/run_optistruct.py <case>/st.fem --stop-at-sens
python skills/biw-overlay-topology/scripts/build_overlay.py out/overlay.json
```

## 状态与产物

`plan.json` 是唯一状态载体，`gate` / `report` 都只读它：

| 键 | 内容 |
|---|---|
| `case` | 扭矩、四个座点、保险杠中点、实际力臂 `arm_mm`、测量方式（当前 DSA 可核对 `master_node`，`spec_100mm` 须先实现测点响应） |
| `budget_kg` | 增重预算。**只有 kg**，体积分数由 overlay 按实际面积/密度折算并记进摘要 |
| `baseline` | `k_t0`、来源（compliance/ktor）、DOF、是否冲突、求解器 Volume/Mass 行换算的 `mass_total` kg 与 `mass_source`（有数据时） |
| `stages.g1` | 候选件（pid、料厚、dK/dt、dK/dm，后者单位 (N·m/deg)/kg）、过滤掉的负灵敏度件数 |
| `stages.g2` | overlay config 路径、模式、预算；`converged` / `converged_via`（auto/yes/no）/ `why`（判据原话）/ `k_first`→`k_final` / `n_rounds`，全部由 `g2-done` 写 |
| `provenance` | 创建时间、git commit、求解器名 |

## 收敛判定：g2-done 的三种来源

`plan["stages"]["g2"]["converged"]` 只能由 `g2-done` 写入，`gate` / `report` 只读它。

| `--converged` | 行为 |
|---|---|
| `auto`（默认） | 读 `--post`（`postprocess.py --json`）的 `history`，在**同一对轮次**上算 K 与体积分数变化，都 ≤`--tol`（默认 0.5%）才算收敛。三种情况直接报错而不是猜：迭代史 <3 轮、**体积分数有效轮次 <2**、**末两轮迭代号不连续** |
| `yes` | 人工判定收敛。允许，但 `why` 里会留「未经迭代史校验」，报告也照抄这句 |
| `no` | 人工判定未收敛（例如明显还在跳） |

「体积分数有效轮次 <2」这条是 2026-12-14 补的：旧逻辑把没有 `volfrac` 的轮次过滤掉后
只剩 1 轮，就把变化量当 0.0 —— 等于把「没有数据」判成「体积分数稳定」，
和「没数据不等于收敛」是同一个坑。

`history` 来自 `postprocess.py --out <topo.out>`；漏了这个参数就永远拿不到迭代史，
只能退回人工判定。同一份 plan 可以反复改判：先跑 quick 判未收敛，跑完 final 再跑一次
`g2-done` 覆盖掉，`gate` 会随之翻面。

## G1 的基线核对

`sens_meta.json` 缺 `k0`（`parse_sens` 没从 `.out` 读到 `RETAINED RESPONSES`），
或者 plan 里还没有 G0 基线时，`candidates` **默认拒绝** —— 因为「选出了候选件」
不等于「选对了」：两次分析的口径不一样，按 `|dK|/kg` 排出来的顺序本身就不可比。

确实要跳过时用 `--allow-unverified`，但要注意两点：

1. plan 里记 `baseline_checked: false` + `unverified: [...]`（缺什么写清楚）；
2. `gate --stage g1` **会一直 FAIL** 并写出原因，报告也不给通过。

旧 plan（没有 `baseline_checked` 字段）在 `gate` 里同样标红，不被默默放过。

## 报告的硬规则

`report` 在 G2 未收敛时只写「候选件 + 布局」，并明确一句：

> 不得据此写「扭转刚度提升 X%」：叠层模型面内高估、面外缺平行轴，方向不确定，
> 增益必须做 G3 复算。

这不是免责声明，是防止把 8 轮 quick 的数字拿去汇报。

## 求解前的工程复核与实物方案

需要对外交付或追求真实刚度增益时，阅读 [工程验收指南](references/engineering-validation.md)。
先用真实坐标建立主节点口径，并对照 G0 deck 逐条核对 G1 边界；旧 plan 缺 `arm_mm` 时只做兼容性的节点集合核对。
用 G1 原始灵敏度建立一个可制造的料厚方案并静力复算，可以独立形成真实厚度优化结论。
如需声称 G2 加强板的收益，则进入 [`biw-reinforcement-patch`](../biw-reinforcement-patch/SKILL.md) 的独立 G3 结构重构及复算流程。两类设计均按原始 G0 的同一工况审计质量和刚度。

## 已知未验证

- G2 → G3 的工程链路：加强板独立网格和离散连接卡片已完成 Class 5 集成验证；整车真实接头工艺和生产加强板效果仍需项目复算。
- `g2-done` 的判据（末两轮 K 与体积分数都 ≤0.5%）是工程取值，**没有在真实收敛算例上标定过**：
  真正收敛的算例末两轮往往远小于 0.5%，这个阈值偏宽松；跑完第一个 final 算例后应回填实测值。
- `baseline` 的 compliance 与 KTOR 交叉核对只在 `.out` 同时含两张表时才生效；
  12-10 的 DSA deck 只有 `EQATN KTOR`，所以那条路径实际只用了 KTOR。
- `check-config` 比对配置字段，**不验节点是否真的存在，也不会遍历 deck 的实际 SPC/LOAD 卡**——
  节点号打错但四个都错成一样时，它和 1% 门禁都不响，只能靠 `scan_rbe2` 出图确认。
- 门槛 1%（基线一致性）是工程取值，没有在多个车型上标定过。

## 位移云图

用 `scripts/displacement_scale.py` 中的 `div_color(Uz / vmax)` 同时绘制节点和色条。
同工况的对比图共用正的 `vmax`，从负极值到零再到正极值依次为蓝、白、红。
独立运行目录应随绘图脚本一起保存此模块。发布前核对零点两侧均接近白色。

## 参考

| 文件 | 内容 |
|---|---|
| `references/workflow.md` | 为什么薄、交接契约字段、失败语义、与两个技能的分工 |
| `assets/plan.example.json` | plan.json 模板 |
| `scripts/plan.py` | init / baseline / candidates / overlay-config / gate / report |
