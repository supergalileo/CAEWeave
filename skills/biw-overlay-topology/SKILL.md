---
name: biw-overlay-topology
description: 用「叠层壳」设计域做白车身刚度拓扑优化——把候选钣金件复制一层（共用原节点、新单元号、独立 PSHELL，T0=0），在 OptiStruct SOL 200 下按体积分数约束最小化柔度，找出最值得增加加强板的区域。当用户要做"附加材料拓扑优化""叠层拓扑""加强板位置优化""Overlay Shell Topology""Reinforcement Layout Optimization""哪块地板该加强""扭转刚度提升该加在哪"，或给出 BIW deck 要求做拓扑/加强板布局优化时使用。纯求解器侧，不依赖 ANSA。**前置条件：deck 里已有 SUBCASE/SPC/LOAD**——裸模型先走 biw-stiffness-header；只比较各件料厚收益走 biw-thickness-sensitivity。
metadata:
  agent_created: true
---

# 叠层壳拓扑优化（Overlay Shell Topology，OptiStruct）

## 用途

不改变原有钣金件结构与料厚，在其上**叠加一层可移除的候选材料**，由拓扑优化决定
这层材料保留在哪些位置。用来回答「扭转刚度不足时，加强板该放哪」。

| 项 | 说明 |
|---|---|
| 设计域 | 复制出来的壳单元层（与底层**共用节点**） |
| 设计变量 | 每个复制单元的密度 ρ（0–1），最小厚度 T0 = 0 |
| 目标 | 最小化柔度（= 最大化刚度，纯扭下与扭转刚度一一对应） |
| 约束 | 设计域体积分数（相当于加强板质量预算） |
| 产出 | 密度图、建议加强区域和设计师交接清单。选址任务到 G2 结束 |

**这不是一个新算法**：用的就是 OptiStruct 标准壳单元拓扑优化，只是设计域由「新增的一层」构成。

## 何时用

- 白车身/副车架刚度不足，需要定位加强板/加强筋；
- 已有 bulk deck（`.nas/.bdf/.fem`）+ 工况（典型：VTD-DS-071 扭转，见 `biw-stiffness-header`）；
- 全车钣金选址直接从 G0 进入 G2。只有用户指定局部范围或灵敏度候选件时才缩小设计域。

不适用：需要改形貌起筋（用 Topography）、需要改外形（用 Shape）、需要取消零件。

## 开始前必须确认

| 项 | 说明 | 缺了怎么办 |
|---|---|---|
| 带工况的 deck | 必须已有 `SUBCASE / SPC / LOAD`；没有就先用 `biw-stiffness-header` 生成 | 先跑兄弟技能 |
| 目标工况 | `target_subcase`；只有一个 SUBCASE 时可省略 | 多工况不指定就直接报错 |
| 候选区域 | 全车用 `sheet_metal`。局部可用 `region` 或 `pids` | 先核对范围，再用 `--dry-run` 核实选中面积及单元数 |
| 加强层厚度 | 单层 t（常 0.6–1.0 mm） | 问用户，不要默认 1.5 |
| 质量预算 | `budget.volume_fraction`（0.05–0.20 才现实）；体积分数 ≠ 质量比例。给 `mass_kg_target` 时只有**单一材料**设计域能精确折算，钢铝混排直接报错 | 全保留质量会被打印出来，按 kg 预算反推 |
| 扭矩 | `moment_Nm` **必填**（VTD-DS-071 = 2000）；缺失直接报错 | 从 deck 的 FORCE 反算后写进 config |
| 单位制 | `units = "mm-tonne"`；`MAT1` 密度按 t/mm³ 校验 | 模型是 kg/mm³ 或 t/m³ 时先换算 |
| 迭代模式 | `mode = quick`（DESMAX 8）或 `final`（80） | 首轮筛选用 quick，正式方案用 final |

## 工作流

### 1. 先算基线（不要跳过）

用同一份 deck 跑一次静力，记下 `Compliance`。纯扭工况：

```
θ = 2C / T        K = T / θ = T² / (2C)
```

K 与 C 成反比，所以优化每轮的 compliance 直接就是刚度指标，不必等位移后处理。

### 2. 选域与预检查（只读，几秒）

**全车钣金选址**使用 `"selection":"sheet_metal"` 和 `"sheet_inventory":"sheet_review.csv"`。
清单路径相对配置文件。保留原工况、模型和扭矩，显式给出 `budget.volume_fraction`（0 到 1 之间）。
不传 `pids`、`region` 或公斤预算。让入选的钢铝钣金在同一工况中竞争材料，保留竖直板。
混材时体积分数不等于质量比例，按全域单元面积、厚度、材料密度与设计密度积分核对虚拟层质量。

1. 运行 `python scripts/build_overlay.py config.json --sheet-inventory sheet_review.csv`，导出当前模型的壳属性清单，不覆盖已有文件。
2. 先按[自动识别与人工复核](#自动识别与人工复核)生成建议。对疑点用 BOM、CAD 工艺或经核实的 ANSA 零件分组填写 `classification` 和 `evidence`（证据来源）。
   同一 PID 的全部零件均确认属于钣金才标 `sheet`，全部为非钣金才标 `exclude`。
   玻璃、铸件、挤压型材、刚性替代件和连接辅助壳排除。不能仅凭 PSHELL、厚度、密度或牌号推断工艺。
   未知留 `review`，混用标 `mixed`，暂停建模。混用时先按零件拆分属性并复核基线，再重新导表。
3. 核对模型版本和清单完整性。工具会拒绝漏项、重复项、未确认项和不支持的已选壳单元。
   清单只覆盖解析出的壳单元，需与源模型的壳单元总数核对。全车选址不按 G1 排名截断。

```bash
python scripts/build_overlay.py config.json --dry-run
```

打印：模型规模、最大单元号、**INCLUDE 展开数 / 大字段行数**、选中单元数、面积、
平均单元尺寸与 `MINDIM` 比值、按材料分几组、**全保留质量与预算质量**。

预检查是硬门禁，命中就报错而不是静默少选：

| 情况 | 处理 |
|---|---|
| `INCLUDE` 找不到 / 循环引用 | 报错（相对路径按引用它的 deck 目录解析） |
| 区域内有 `CQUAD8`/`CTRIA6` 等未支持壳单元 | 报错，先转 `CQUAD4/CTRIA3` 或缩小区域 |
| 选中的单元引用了 `PSHELL` 里没有的 PID（`PCOMP`/`MAT8`） | 报错，拿不到厚度/材料 |
| `MAT1` 密度不在 1e-11..1e-6 t/mm³ | 报错，单位制不对 |
| 模型没有 `SOL` 卡 | **自动补 `SOL 200`** 并在终端说明。不补的话 OptiStruct 默认 SOL 101，DTPL/DESOBJ 全失效，静力算完不产 `.dens` |
| `MINDIM` 不在平均单元尺寸 3–12 倍 | 警告（不阻断，但制造约束基本失效） |

`--dry-run` 还会打印**滤掉多少单元**：

```
滤掉：区域外 1204 / 竖直板(nz<0.50) 386 / 非选域 PID 0 / 节点缺失 0
!! 被 nz_min 滤掉的竖直板往往正是扭转刚度最有效的加强位置。要保守估计增益上限，把 nz_min 设 0 再跑一次对比
```

这一行别跳过 —— 见下面「选域的默认偏差」。

输入格式：**定列（8/16 列）与自由格式（逗号分隔）都认**，混用也行。
2026-12-14 之前只认定列，自由格式 deck 会被整份跳过，最后只报「选定区域为空」。

### 3. 生成 deck

```bash
python scripts/build_overlay.py config.json
```

做的事：

1. `SOL 101 → SOL 200`，注入 `OUTPUT/DENSITY(OPTI,DES,TOPO)`，`DESGLB` 放 case control，
   `DESOBJ` 只写进**目标 SUBCASE** 内部（不靠输出请求行定位）；
2. 按材质把候选单元分组，每组一个 PSHELL（`T = 加强层厚度`，**T0 不写 = 0**）；
3. 每个候选单元复制一条，**节点号原样复用**，单元号从「全部 C 卡最大值」之后顺延；
4. 追加 `DTPL`（每卡 ≤6 PID，`MEMBSIZ` 在续行）、`DRESP1 comp COMP`、
   `DRESP1 volfrac VOLFRAC`、`DCONSTR`、`DOPTPRM DESMAX`；编号先查占用，撞号自动让开；
5. 写盘后**回读自检**：节点是否真共用、编号是否唯一、DTPL 是否 ≤80 列/≤6 PID、
   PSHELL 是否没有 T0、`DESOBJ`/`DESGLB` 是否各一处且 **`DESOBJ` 指向本技能的 COMP 响应**、
   `SOL` 是否 200 且恰好一处。任一条不过就非 0 退出。

### 4. datacheck（约 3 min / 8.6 M DOF）

```bash
optistruct.bat out/topo.fem -check -tmpdir <scratch>
```

正常情况下 `.out` 里会显示：

- `Total # of topology design elements` = 期望值
- `Shell Design Elements` 表里每个 overlay PSHELL 都是 `T0=0.00 / T=<厚度>`
- 自由度与基线**完全一致**（证明没有新建节点）
- 唯一该出现的警告是 `#1884`（DESMAX 小于官方建议的 80，带 MINDIM 时）

如果这里看不到设计单元，先回去看 `SOL` —— 按 SOL 101 跑的话上面三行一行都不会出现。

### 5. 求解

```bash
optistruct.bat out/topo.fem -tmpdir <scratch>
```

8.6 M 自由度、40 万设计单元、8 轮，本机（16 核 / 43 GB）约 30 min/轮；求解器会
自动 in-core，scratch 峰值约 7–50 GB，跑完自清。

### 6. 后处理

```bash
python scripts/postprocess.py --dens out/topo.dens --deck out/topo.fem \
       --summary out/topo_summary.json --out out/topo.out --csv out/density.csv
```

给出：0.3/0.5/0.7 三档阈值的单元数、面积、等效厚度、增重；以及每轮 compliance 折算的
K 曲线与增幅。阈值只是**看布局用的透镜**，不是保留标准。

扭矩来自 `--moment-nm` 或摘要里的 `moment_Nm`，**没有隐式默认值**——项目规范不同，
默认 2000 N·m 会让 K 静默错掉。

### 7. 交给设计师，结束选址任务

全车模式保留建模生成的 `*_locations.csv` 和 `*_summary.json`，后处理必须传同一批次的
`--summary`、`--deck`、`--dens`。用 `--csv density.csv --json topo_post.json` 导出结果。
CSV 中 `eid` 是叠层单元号，`source_pid` 是原始属性号，`x_mm/y_mm/z_mm` 是原网格节点坐标的算术平均值。
仅在 GRID 坐标为统一全局坐标时直接使用这些位置。JSON 中 `virtual_mass_kg` 为全域虚拟层质量。

核对求解收敛、约束可行性和密度覆盖率。交付全车密度图、局部放大图、密度 CSV 和候选区域表。
表中列出原件 PID、位置或坐标范围、面积、不同密度阈值下保留情况及未确认项。
按原单元节点对应关系回查 PID，不能把新叠层 PID 当零件号。跨阈值持续出现的连片区域优先讨论。
密度反映本工况和预算下的相对材料需求。注明虚拟层假设，不能据此承诺实际增刚率。
加强板边界、厚度、连接与工艺留给设计师。不要自动调用 `biw-reinforcement-patch`、生成板件或启动 R1。

## 自动识别与人工复核

使用同一份已展开的 Nastran 模型、全局节点坐标、mm-tonne 单位。先生成原始 `sheet_inventory`，
保持所有项为 `review`。在**新的空白 ANSA 后台会话**里执行以下脚本，不向当前会话导入模型。

```python
exec(open(r"<skill>/scripts/export_ansa_parts.py", encoding="utf-8-sig").read())
export_parts(r"<G0>/torsion.fem", r"<out>/ansa_parts.json")
```

在含 NumPy 的普通 Python 环境中执行。配置中模型路径相对工作目录，清单路径相对配置文件。

```bash
python scripts/classify_sheet.py --config config.json --ansa <out>/ansa_parts.json --out <out>/classification
```

脚本核对模型指纹、逐 PID 单元编号和 ANSA PART 归属。零件名与材料名中的工艺词、板材牌号、
弹性模量及密度相互核对。按共边连通区计算面积、主轴跨度、法向沿长轴的投影、自由边与分叉边。
颜色名和通用壳名不证明制造工艺。任何一块有疑点即保留整组待审，多个零件共 PID 也需复核。

当前保守筛查参数为厚度 0.35–3.5 mm、至少 8 个单元、次主轴跨度至少 8 倍厚度、
面积至少 100 倍厚度平方。长宽比 ≥5 且面积加权法向轴向投影小于 0.08 时提示长直截面。
这些是筛查启发式阈值，不是工艺标准。通用材料号和几何特征不能单独判定铝挤压、铸造或冲压。
自动判定不代表 BOM 认证。不得按候选数量或灵敏度排名调宽判据。

打开 `review.html` 查看可旋转的网格轮廓、区域和判据。抽样线框仅用于定位。
`classified.csv` 是全量初判，`needs_confirmation.csv` 仅列疑点，`components.csv` 提供逐区指标。
浏览器按模型指纹在本机保留核对记录，导出全量 CSV 后将配置的 `sheet_inventory` 指向该文件。
不要把仅含疑点的 CSV 替代完整清单。混合或未确认项仍会拦截选域。清单和模型轮廓仅限授权范围内使用。

## 卡片要点（都是实测踩出来的）

| 现象 | 原因 | 正确写法 |
|---|---|---|
| `ERROR #1993 free format cannot contain more than 9 fields` | 自由格式上限 9 字段 | 优化卡片用 8 列定列 |
| `#1485 field 2 unrecognized label` / `#1490 unexpected continuation card` | DTPL **不接受 PID 续行** | PID 每卡 ≤6 个，多出来的另开一张 DTPL |
| `#1000 field #9 Expected <name>ID, found STRING "MEMBSIZ"` | `MEMBSIZ` 挤在 PID 位 | `MEMBSIZ` 单独一条 `+` 续行 |
| `ERROR 13 Element repeated` | 新单元号只避开壳单元，撞上 CHEXA | 从全部 C 卡取最大号 |
| 设计层不消失、始终有最小厚度 | PSHELL 写了 T0 或 DTPL 写了 `T,<值>` | PSHELL 只写 PID/MID/T，DTPL 不写 T |
| 算完没有逐点密度 | 只开了 `.pch`（OptiStruct 2020 不生成） | `DENSITY, OPTI, DES, TOPO, YES` → `.dens` |
| `-scratch` 报 unknown option | Altair 2020 的参数名是 `-tmpdir` | `optistruct.bat model.fem -tmpdir <dir>` |
| 优化跑完没有目标函数、或去了错的工况 | `DESOBJ` 按「有 DISPLACEMENT/STRESS 的行」插，且不看工况号 | 只写进 `target_subcase` 内部 |
| 设计域明显偏小、自由度却没变 | 网格在 `INCLUDE` 里没展开，或大字段只按 8 列读了 | 预检查（INCLUDE 递归 / 16 列解析） |
| 增重差几个数量级 | `MAT1` 的 RHO 单位不是 t/mm³（G 留空时它在第 5 个字段） | 配置 `units=mm-tonne` 并校验量级 |
| 8 轮就算完，结果像半成品 | `DESMAX` 太小，制造约束尚未收敛 | `mode=final`（80 轮）并看最后几轮是否还在变 |
| 报「选定区域为空」但模型明明有单元 | 2026-12-14 前只认定列格式 | 现已支持自由格式；若仍报，用 `--dry-run` 看 `节点缺失` 计数 |
| 求解跑完没有 `.dens`、`.out` 里没有设计变量 | 输入 deck 没有 `SOL` 卡、被按 SOL 101 算了 | 已自动补 `SOL 200`；`self_check` 也会核 SOL，不再是静默失败 |
| 后处理把全部壳单元当成设计域 | summary 缺 `max_eid_old`（旧版本或别的工具生成） | 现在直接报错，要求重新生成 summary |
| 优化跑完密度分布明显不对，像在优化别的东西 | 模型自带 `DESOBJ` 且指向的不是 COMP，被「保留原值」放过了 | 现在会报错并给出原响应类型；指向 COMP 的则复用原响应号，不重复建 DRESP1 |
| 钢铝混排、给了 kg 预算，最终质量对不上 | VOLFRAC 约束的是体积占比，不是质量 | 现在多材料 + `mass_kg_target` 直接报错；改给 `volume_fraction` 或用 `postprocess` 的 `mass_density_kg` 复核 |

## 模型局限（必须向用户说明）

1. **共面叠层有两个方向相反的理想化**，不能一句话说「偏乐观」：
   - 面内：整个重合面共节点连续传力，真实点焊加强板只在焊点传剪力 → **高估**；
   - 面外：没有厚度方向偏置，缺少平行轴项（两层合计 `2D`，完全结合的 2t 整板是
     `8D = E(2t)³/12(1-ν²)`）→ **低估**。
   净误差方向取决于焊点布置、搭接与胶接形式，**不确定**。所以本方法只用于
   **加强位置筛选**，不能给出实际加强板增益。
2. **共节点 ≠ 点焊**：模型里两层在整个重合面连续连接，真实加强板只在焊点处连。
3. 后约束点取后减振器座还是后弹簧座要按规范/项目约定，写进 config 并在报告里注明。
4. 质量约束目前只有**体积分数**；钢/铝混排时体积分数不等于质量比例，多材料质量预算
   需要 `DRESP1 MASS`，该卡片尚未在 2020 上验证，技能里直接拒绝而不是静默近似。

### 选域的默认偏差（`nz_min`）

`region.nz_min` **不写时不滤（代码与扭转示例默认 0.0）**；
一旦写了非零值，且只在 `|y| < rocker_y`（默认 550 mm）的中央区生效：
地板区只保留**水平板**，竖直板被滤掉。

**这对扭转工况是反向的**：扭转刚度的提升主要来自闭口截面的立板（门槛内板、A 柱下接头、
中通道立壁），地板铺层对扭转贡献小。默认值等于在选域阶段先把最有效的位置排除，
优化器只能在地板上找加强，结果看着合理、但增益上限被压死。

按工况选：

| 工况 | `nz_min` | 理由 |
|---|---|---|
| 扭转（VTD-DS-071） | `0`（全留），或分两次跑（水平板 / 立板）对比 | 立板是主要贡献，滤掉会低估上限 |
| 弯曲 | `0.5` | 地板/顶盖的水平板正是主承力面 |
| 只想知道「地板上放哪」 | `0.5` | 明确是局部问题，不是全局最优 |

`--dry-run` 会把滤掉的单元数打出来；看到 `竖直板(nz<0.5) N` 里 N 不小，就该问一句
「这些位置是不是本来最该加强」。

## 成本参考（本机实测，Model3 BIW）

| 动作 | 规模 | 时间 |
|---|---|---|
| 选域 dry-run | 1.43 M 节点 / 205 MB deck | ~40 s |
| 生成 deck（40.7 万设计单元） | +240 MB | ~60 s |
| datacheck | 8.58 M DOF | 3 min |
| 优化 1 轮 | 同上 + 灵敏度 | 约 30 min |
| 优化 8 轮 | — | 约 4.5 h |

体积分数 0.10 时预算约 7.9 kg（13.8 m² 候选面 × 0.8 mm × 0.1）。

## 验收基线（2026-12-14，OptiStruct 2020 实跑）

本技能此前所有验证都是「生成逻辑自洽」，没有一条证明求解器真认这套 deck。
下面这次是在真实 Model3 BIW 上跑的 datacheck，四条验收一次过。换车型照这张表核。

**输入**：VTD-DS-071 扭转工况 deck（`biw-stiffness-header` 产出，SOL 101，1,435,909 GRID、
1,332,662 壳、135 PSHELL、23 MAT1、8.58 M DOF、扭矩 2000 N·m）。
**选域**：`region` x 1000–2000 / |y|<700 / z −50–200，`nz_min=0` → 选中 43,141 单元
（1.41 m²，均 5.7 mm，6 种材料）。

| 验收项 | 判据 | 本次结果 |
|---|---|---|
| ① 优化卡被识别 | `.out` 出现 `Total # of topology design elements` = 选域数 | **43,141** ✓；`Objective Function: Minimize Compliance`、`volume fraction responses: 1`、`compliance responses: 1` |
| ② 设计层能消失 | `Shell Design Elements` 表里每个 overlay PSHELL 都是 `T0=0.00` / `T=<厚度>` | 6 个 PSHELL 全 `0.00 / 0.80` ✓；`.out` 另标 `PSHELL with membrane only data = 6` |
| ③ 没有新建节点 | GRID 数与基线**完全相等**，DOF 也相等 | GRID 1,435,909 → **1,435,909**；DOF 8,583,608 → **8,583,608** ✓ |
| ④ 只有预期警告 | 除 `#1884`（DESMAX<80 带 MINDIM）外无新增 | 只有 `#1884` ✓；`#1200`（`$HMxx` 元数据）与 6 条 `#347`（RBE3 近奇异）是**原模型自带**，基线 deck 里也有 |

**0 个 ERROR。** 单元增量也对得上：CQUAD4 1,282,364 → 1,324,279（+41,915）、
CTRIA3 50,298 → 51,524（+1,226），合计 +43,141；PSHELL 135 → 141。

耗时（本机 16 核 / 43 GB）：dry-run 22 s、生成 219 MB deck 43 s、datacheck **2 min 17 s**。

> 这一条**不能**代替求解验证：datacheck 只证明卡片语法与设计域被接受，
> 不证明密度分布有意义。位置筛选需核对完整优化的收敛、可行性与区域稳定性。

## 实测：一次完整优化（2026-12-17，同一副 deck）

在 12-14 那份 43,141 设计单元的 deck 上跑了完整 quick 优化（`-nt 14`）：

| 项 | 实测 |
|---|---|
| 耗时 | **76 分 47 秒**（本机 16 核 Ryzen 7 3800X / 43 GB，`-nt 14`） |
| 轮次 | 6 轮（0–5）就报 `OPTIMIZATION HAS CONVERGED / FEASIBLE DESIGN`，DESMAX=8 没用满 |
| 目标 | compliance 5002.09 → 5000.56（−0.03%） |
| K | 6978 → 6981 N·m/deg（**+0.03%**） |
| 密度 | min 0.010 / max **0.759**；0 个 >0.9，8,760 个在 0.1–0.9，34,381 个（80%）落到 0.01 |
| 阈值表 | 0.3 → 4,343 单元 / 0.904 kg（密度加权 0.570）；0.5 → 3,295 / 0.674；0.7 → 2,431 / 0.494 |
| `postprocess` | 6 轮全解析，`read_dens`/`read_history` 一次通过 |
| `g2-done --post` | auto 判 `converged=True`（第 4→5 轮 K 变化 0.02%） |

**两条读数的告诫**：

1. **`CONVERGED` 是「目标函数不再变」，不是「密度场成熟」**。
   max ρ 只有 0.759、没有一个单元 >0.9，说明密度还在中间态——目标停变只因为
   这块设计域本身对整车影响小。`g2-done` 判 `converged=True` 是就「数值稳定」而言，
   不能据此说布局已成型；看结果时先看 `density` 的 0/1 化程度。
2. **选域决定一切**：这次选的是地板中段（x 1000–2000 / |y|<700 / z −50–200，
   `nz_min=0`），1.41 m² 的加强层对整车扭转只换来 +0.03%。
   这不是工具出错，是物理事实——**扭转刚度靠闭口截面立板**，和上面
   「选域的默认偏差」那节说的完全一致。要看到有意义的增益，设计域必须含立板。

## 参考

| 文件 | 内容 |
|---|---|
| `references/overlay-topology.md` | 方法原理、刚度矩阵、卡片全字段、与 Free-size/Topography 的区别 |
| `assets/config.example.json` | 配置模板（region / pids 两种选域） |
| `scripts/build_overlay.py` | 选域 + 复制单元 + 追加优化卡片 + 自检 |
| `scripts/postprocess.py` | `.dens` + `.out` → 阈值统计、增重、K 曲线 |
