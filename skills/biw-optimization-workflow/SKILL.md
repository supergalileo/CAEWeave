---
name: biw-optimization-workflow
description: 把「料厚灵敏度」与「叠层壳拓扑」串成一条白车身刚度优化流程——用一份 plan.json 钉住基线口径（扭矩/座点/测量点/单位/K0），G1 筛候选件、G2 生成叠层设计域，并在两次交接处设门禁（DSA 基线与 G0 偏差 >1% 就停、config 口径与 plan 不一致就停、未收敛不许写刚度提升）。当用户要做"BIW 结构优化流程""先灵敏度再拓扑""刚度优化方案""哪件该加厚、加在哪""把两个技能串起来"，或已经跑过料厚灵敏度想继续做局部加强布局时使用。本身不建模、不解算，G3 真实加强板+焊点不在范围内。**只在要把 G0/G1/G2 串成一条可复核流程时用**；只要其中一步（单跑灵敏度、单跑拓扑、单出报告）时不要用这个。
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

不适用：只想要灵敏度排序（直接用 `biw-thickness-sensitivity`）；只想要密度图（直接用
`biw-overlay-topology`）；真实加强板 + 焊点建模（G3，不在任何技能里）。

## 四道门

| 门 | 判据 | 不过怎么办 |
|---|---|---|
| **G0 基线** | `.out` 里读到 K（compliance 或 KTOR），>0；两种算法都在时相差 ≤1% | 口径不一致：先统一约束点/测量点/扭矩，别往下走 |
| **G1 候选件** | `sens_meta.json` 的 k0 与 G0 相差 ≤1%；`dK>0` 的件按 \|dK\|/kg 排序取 Top-N | 缺 k0 或 G0 基线 → `candidates` 默认拒绝；`--allow-unverified` 放行后 gate 仍标红。全为负 → 大概率 fl/fr 或 `response_sign` 配反，先查符号 |
| **口径核对** | `check-config`：DSA 的 `measure.fl/fr/rl/rr` 与 plan 座点**同序**、load/fix 只用座点、overlay 的扭矩/预算/pid 与 plan 一致 | 1% 的 K 门禁只比结果；两边用同一组错座点时它不响，靠这一步拦 |
| **G2 布局** | `g2-done` 回填 postprocess 迭代史：末两轮 K 与体积分数变化都 ≤0.5% 才算收敛 | 未收敛就只当筛选，报告里禁止写刚度提升 |
| **结论** | 只有 G3（真实板 + 偏置 + 焊点）复算才能给增益结论 | 本技能永远不越过这条线 |

## 命令

```bash
# G0：写 plan（口径一次写死）
python scripts/plan.py init --out plan.json --model <case>/torsion.fem \
       --project Model3 --moment 2000 --seats 1461249,1461246,1461241,1461250 \
       --front-mid 1461111 --budget-kg 3.0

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
| `case` | 扭矩、四个座点、保险杠中点、测量方式（`master_node` / `spec_100mm`） |
| `budget_kg` | 增重预算。**只有 kg**，体积分数由 overlay 按实际面积/密度折算并记进摘要 |
| `baseline` | `k_t0`、来源（compliance/ktor）、DOF、是否冲突 |
| `stages.g1` | 候选件（pid、料厚、dK、ΔK%/kg）、过滤掉的负灵敏度件数 |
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

## 已知未验证

- G2 → G3 的数值链路：本技能只生成 config，**没有端到端跑过 final 收敛算例**；
  Model3 那份 quick 8 轮的算例不收敛，不能当作流程验证。
- `g2-done` 的判据（末两轮 K 与体积分数都 ≤0.5%）是工程取值，**没有在真实收敛算例上标定过**：
  真正收敛的算例末两轮往往远小于 0.5%，这个阈值偏宽松；跑完第一个 final 算例后应回填实测值。
- `baseline` 的 compliance 与 KTOR 交叉核对只在 `.out` 同时含两张表时才生效；
  12-10 的 DSA deck 只有 `EQATN KTOR`，所以那条路径实际只用了 KTOR。
- `check-config` 只比口径（座点/扭矩/PID/预算），**不验节点是否真的存在**——
  节点号打错但四个都错成一样时，它和 1% 门禁都不响，只能靠 `scan_rbe2` 出图确认。
- 门槛 1%（基线一致性）是工程取值，没有在多个车型上标定过。

## 参考

| 文件 | 内容 |
|---|---|
| `references/workflow.md` | 为什么薄、交接契约字段、失败语义、与两个技能的分工 |
| `assets/plan.example.json` | plan.json 模板 |
| `scripts/plan.py` | init / baseline / candidates / overlay-config / gate / report |
