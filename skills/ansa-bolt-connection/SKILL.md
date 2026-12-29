---
name: ansa-bolt-connection
description: 在 ANSA 中基于真实螺栓实体建立螺栓连接——每颗螺栓一个 CBAR（PBARL ROD，直径 = 螺栓杆径）加两个 RBE2 蛛网，每个板叠一个，中心位于孔轴线上，从节点取自整个孔环。适用于"用螺栓建立连接"、"建螺栓连接"、"螺栓用 RBE2 加 beam"、"把紧固件连到副车架/车身"、"bolt connection from CATIA bolts"、"bolt joints for a stiffness model" 等请求，或任何需要把各自独立网格化的零件组成的壳模型在其螺栓孔处连接起来、且分析人员关心每个蛛网是否真正闭合到整个孔而不是只抓住半个孔的场合。也适用于既有螺栓连接被判定为错误的情况，例如某个蛛网偏心、只覆盖部分环，或一个多层板叠被拆成了多个蛛网。
agent_created: true
---

# 从螺栓实体建立 ANSA 螺栓连接

把一组螺栓 CATPart 加一个壳模型，变成求解器就绪的螺栓连接：
每颗螺栓一根梁，每个板叠一个蛛网，中心位于孔轴线上。

## 结果必须包含的内容

- **每颗螺栓一个 CBAR**，`PBARL` `ROD` 截面，`DIM1` = 螺栓杆径
- 贯穿螺栓**每颗恰好两个 RBE2**，单板螺栓**一个**
- **每个 RBE2 中心位于孔轴线上**，而不是孔边节点上
- **整个孔环都在蛛网内**——5 mm 网格上角间隙 ≤ 45°
- **每个板叠一个 RBE2**，即使板叠有 3 或 4 层
- 任何蛛网的从节点集合中都没有自由（无单元）节点

上述任一条不满足，接头就是错的，即使它"看起来已连接"。

## 何时使用

每个零件都是**独立**网格化的壳模型，因此任意两个零件在螺栓孔处都不共享节点，并且螺栓实体以 CATPart 形式提供。
这是本技能唯一接受的输入——它不做焊接、不做胶粘、不触碰网格。

不适用于：焊缝、胶粘、冲铆、实体螺栓网格（六面体螺栓本体），或零件已经连接在一起的模型。

## 前置条件

- `ansa_status` 报告 `connected: true`；否则先 `ansa_launch`。
  **使用 `mode="gui"`**——在批处理模式下对 `.ansa` 文件调用 `base.Open()` 会返回 2 且什么也不加载，因此已保存的结果无法在那里重新打开或验证。
- 结构模型已完成网格并加载（`.nas` 通过 `InputNastran`，
  `.ansa` 通过 GUI 模式的 `Open`）。
- 18 个螺栓 CATPart，或 BOM 中列出的任意数量——路径或目录。
- 明确哪些零件号是**单板**螺栓（焊接螺柱 / 盲孔攻丝）。它们只有一个蛛网、没有梁；把它们列进 `single_side`。

## 连接拓扑

```
[stack A ring nodes] ──RBE2_A(GN = hole centre A)
                            │
                      CBAR  PBARL ROD  DIM1 = shank ∅
                            │
[stack B ring nodes] ──RBE2_B(GN = hole centre B)
```

因此一颗贯穿螺栓拥有 **2 个 RBE2 + 1 个 CBAR**。模型中只有一块板的螺栓（焊入盲孔的焊接螺柱）拥有 **1 个 RBE2** 且没有梁——不要凭空造出第二块板。

## 工作流

在完整的 BIW 中，先应用 `../ansa-biw-preprocess/SKILL.md`。轴线使用装配实例摆放，并为每个已安装的螺栓或螺柱保留唯一身份。焊接螺母/垫圈可以支撑已有的接口，但不应各自新增独立的刚性接头。在认可累积模型之前，检查它们与先前已实现的焊点及其他连接之间的依赖关系。

分为两个阶段，因为对 CATPart 调用 `base.Open()` 会**替换**当前模型。

### 阶段 1 — 提取轴线

```python
exec(open(r"<skill>/scripts/bolt_connection.py", encoding="utf-8").read(), globals())
RESULT = run({"stage": "extract", "bolts": [r"<bolts>", ...], "work_dir": r"<workdir>"})
```

遍历每个 CATPart，调用 `base.CreateCurvesAtTubesCenterLine` → 最长的曲线即螺栓杆轴线，其 `diameter` 即螺栓直径。写出
`bolt_geo.json`。

### 阶段 2 — 在结构上构建

```python
RESULT = run({
    "stage": "build",
    "work_dir": r"<workdir>",
    "single_side": ["A007S010401", "A007S010026"],
    "grab_grow": 5.0,
    "on_axis_tol": 3.0,
    "export_nas": r"<out>/model_with_bolts.nas",
    "save_ansa":  r"<out>/model_with_bolts.ansa",
})
```

`stage: "all"` 会依次完成两步，并在中间重新加载 `PARAMS["structure"]`——一次调用从头开始时使用；否则优先用两个显式阶段，这样阶段 2 失败时不会连带丢失提取结果。

大模型：通过 `ansa_run_async` 调用，而不要用 `ansa_run_python`——普通调用会在整个运行期间占用 IAP socket。

## 参数

| 键 | 默认值 | 含义 |
|---|---|---|
| `stage` | `"all"` | `extract` / `build` / `all` |
| `bolts` | — | CAD 路径列表或一个目录；目录会扫描 `.catpart` / `.stp` / `.step` / `.igs` / `.iges` / `.x_t` / `.x_b` / `.jt` |
| `structure` | `None` | 阶段之间要加载的 `.nas`（`all` 必需） |
| `work_dir` | — | `bolt_geo.json`、`plan.json`、`bolt_skipped.json` 与交换用 `.nas` 的临时目录 |
| `grab_grow` | `5.0` | 从节点半径 = 孔半径 + 该值 |
| `on_axis_tol` | `3.0` | 孔中心到轴线的距离在该值以内时，该孔属于这颗螺栓 |
| `layer_gap` | `3.0` | 超过该轴向间隙即开始新的板层 |
| `merge_gap` | `4.0` | 相邻层间距小于该值时共用一个 RBE2 |
| `single_side` | `()` | 视为单板的零件号前缀 |
| `max_gap_deg` | `45.0` | 超过该限值时报出周向覆盖警告 |
| `export_nas` / `save_ansa` / `report` | `None` | 输出 |

存放 STEP 螺栓的目录过去会产出空列表（只识别
`.catpart`），且阶段 1 会返回 `bolts: 0` 而不报错。
现在不存在的路径会打印 WARNING。导入后没有面的文件，或
几何中没有管轴线的文件（是实心螺母而非螺栓），会连同原因写入
`bolt_skipped.json` 并报告为 `skipped`——它们绝不计入成功的轴线，也不会被静默丢弃。

`bolts` 直接接受一个目录或单个文件，包括路径字符串。
空目录会在打开 CAD 之前被拒绝；如果所有输入都得不出轴线，提取会失败并给出诊断报告。对于多实例 STEP
装配，先使用中面拆分工具的 `--separate-instances` 选项。

构建阶段在创建中心网格之前会拒绝不完整的侧面。同一计划中完全相同的整体接头环共享一个接口，重复项会报告在 `plan_diagnostics.json` 中。对于单侧环，如果所有环节点都是某个既有六自由度 RBE2 的依赖节点且其中心匹配，则可复用该 RBE2。
其他重叠情况会报告以供评审。显式指定的 `single_side` 不能通过回退的层拟合变成贯穿螺栓。构建器根据已加载模型选择空闲的 GRID、
CBAR 和属性 ID，并记录实际 ID 以供导出。即使接头已生成，角间隙超过 45° 也会报告；
在用于分析前请检查该环。

## 决定接头成败的规则

1. **`on_axis_tol` 必须保持较小（≈3 mm）。** 真实的同轴孔偏离轴线 0.4–1.0 mm。把它放宽到 25 mm，21 mm 外的相邻孔就会并入同一侧——中心随后漂移 2–4 mm，每个蛛网看起来都"偏了"。这是最常见的单一缺陷。
2. **中心 = 该侧各孔中心的均值，然后吸附到螺栓轴线上。**
   绝不要用孔边节点：它天生就差一个半径。
3. **从节点集合 = 位于层带宽 ±2.5 mm 内、且距离在 `hole_radius + grab_grow` 以内的所有节点。** 不要按"最小半径 + 3"过滤——那正是丢掉半个环的原因。
4. **用角间隙判断完整性**，而不是节点数。把环投影到垂直于轴线的平面上；5 mm 网格上 ≤ 45° 为完整，> 70° 意味着漏了节点。
5. **多层板叠共用一个 RBE2。** 此时中心位于层与层之间，距最近孔中心 1–4 mm 是*预期*的。如果分析人员要求中心正好落在某个孔上，唯一诚实的答案是一层一个 RBE2。
6. **把中心节点从它自己的从节点集合中移除**——
   `base.RemoveFromSet(set_ent, [gn])`。Nastran 禁止 GN 出现在 GM 中，而 ANSA 不会替你处理。
7. **单板螺栓不加梁。** 两块贴合的板之间放一根 2 mm 的梁，不是螺栓，而是数值事故。

## 耗费数小时的坑（全部已验证）

| 坑 | 事实 |
|---|---|
| `CreateEntity` 无法创建梁 | `CBAR`、`CROD`、`PBAR`、`PBARL`、`PBARL_ROD` 全部返回 `None`；可以创建空的 `PBARL_ROD` 实体，但 `SECTION`/`DIM1` 拒绝写入。**只有导入 nas 才有效。** |
| `GRID` 同样无法创建 | `CreateEntity(DECK,'GRID',{...})` → `None`；`CreateEntity(...,{})` → invalid mbcontainer。写一个很小的 nas 再用 `InputNastran` 导入。 |
| `PBARL` 双向都丢 `DIM1` | ANSA 读到 `SECTION='ROD'` 但 `DIM1=None`，写出的是没有直径的 `PBARL 1001 1 MSCBML0 ROD`。导入时用 `set_entity_values({'DIM1': d})` 修复，导出后用 `patch_pbarl_dims()` 修复。 |
| ANSA 内部类型名 | `PBARL_ROD` 是实体类型，但只用于**查询/修补**已有实体。`CollectEntities('PBAR')` 和 `'PBARL'` 返回 0。 |
| 批处理下 `.ansa` 不可读 | `base.Open` 返回 2 且不加载任何内容。仅限 GUI 模式。 |
| 对构建到一半的属性用 `DeleteEntity` | 曾一次清空了整个数据库（GRID 61241 → 0）。先 `ansa_save`。 |
| proximity 为 0 的 `DefineConnectionHoles` | 每个连接都变成单零件，`RealizeConnections` 返回 0。这里无关紧要（孔只做探测随后删除），但若走内置的 Bolt 路线则是致命的。 |
| `AssignConnectionSettings` | 会重置所有未传入的字段；始终先读 `GetAllConnectionSettings`，修补后再写回。 |

## 验证

```python
# centres vs the hole they belong to
d = min(math.dist(gn.position, h["pos"]) for h in holes)

# ring completeness  -> already reported per side as gap_deg
# free nodes         -> must be 0
used = {n._id for sh in base.CollectEntities(DECK, None, "SHELL")
        for n in sh.get_entity_values(DECK, ["G1","G2","G3","G4"]).values() if n}
```

验收条件：每一侧 `gap_deg ≤ 45`、`free nodes = 0`，且 `.nas` 中的 `PBARL` 行第 41–48 列带有直径。

## 报告

逐颗螺栓说明：侧面、从节点数、角间隙、梁长，以及中心是否为**拟合**得到（孔查找器漏掉了该层）。拟合中心是估计值——要如实说明，而不要把它当作孔中心呈现。
