---
name: ansa-seam-weld
description: 在 ANSA 中由焊道实体（weld-bead solids）构建焊缝连接——读取每条焊道的中心线，将其重建为 3D 曲线，并驱动 ANSA 自带的连接管理器（CreateConnectionLine SeamLine_Type → AutoSetConnectivity → SetWeldPosition → RealizeConnections），使每个焊缝位置成为一个共享节点。输出可以是刚性 RBE2 连接、弹性 CBAR 后处理，或用于应力分析的实体焊缝砖体（CHEXA）加每块板上的 RBE3 蛛网。适用于 "把焊缝几何转成 seam line 建连接"、"焊缝自动生成连接"、"焊道用 RBE2/CBAR 建出来"、"焊缝用实体单元加 RBE3"、"六面体焊缝"、"把焊缝连到两块板"、"RBE2 转 bar 单元"、"seam weld from weld beads"、"solid weld with RBE3" 等请求，或任何独立网格划分的面板壳模型以管状实体携带焊道、且接头需要变成求解器可用状态的场景。同样适用于现有焊缝被判为错误的情况——连接只指到一个零件、焊缝位置偏离焊道、RealizeConnections 没有产出任何东西，或焊缝需要传递应力而不是充当刚性夹持。
agent_created: true
---

# ANSA 中由焊道实体构建焊缝

把一文件夹的焊道管体加一个壳模型变成求解器可用的焊缝：
每条焊道一条中心线，每条中心线一个连接，每块板在每个焊缝位置一个 RBE2。

## 结果必须包含什么

- **每条焊道中心线一个连接**，`SeamLine_Type`，指名**两个零件**
  （若是有意的自焊则为一个）
- **每个保留的连接都有 FE 表示**——没有 RBE2 的连接只是记账，不是焊缝
- **每块板在每个焊缝位置一个 RBE2**：一个共享节点，`CM=123`，每侧各连到一个
  节点。两板接头每个位置两个 RBE2
- **或者，在弹性变体中，每个 RBE2 一个 CBAR**——`PBARL ROD`，`DIM1` 等于
  焊道直径，且导出的卡片里确实带有该直径
- **或者，用于应力分析时，用实体焊缝**——CHEXA 砖体穿过每个接头，每块板上一个
  RBE3 蛛网，`PSOLID` 的材料在 deck 中存在，并明确列出回退为 RBE2 的连接
- **没有不被任何东西使用的 GRID**——不属于任何单元也不属于任何 RBE2 的节点是
  奇异自由度
- 壳数量会略有增加，因为插入焊缝节点会拆分一个壳

## 何时使用

零件被**独立**划分网格（没有共享节点）的壳模型，且其接头以焊道几何形式存在
（管体、`welding` 几何体、激光焊条带）。焊道必须是实体或面——本技能做的是投影线，
因此 CAD 中只是一条线的焊道不能作为输入。

不适用于：球状的焊点（用 `SpotweldPoint_Type`）、胶粘
（`AdhesiveLine_Type`）、包边，或结构螺栓（`ansa-bolt-connection`）。
也不适用于零件之间已经共享节点的模型。

## 前置条件

- `ansa_status` 报告 `connected: true`。**使用 `mode="gui"`**：文档说明
  `SetWeldPosition` 的手动方法仅支持 GUI，而且截图是确认焊缝位置是否落下的
  最省事方式。
- 已网格化的零件，每个零件一个 `.nas`，加上焊道的 STEP 文件，每条焊道一个。
- 已在 ANSA 24.1.2 验证。换用其他版本时重新检查下面的陷阱：FE 参数名既没有
  文档也没有校验。

## 拓扑

```
plate A node ──RBE2_A(GN = weld node, CM = 123)
                      │
                 weld node (new GRID)
                      │
plate B node ──RBE2_B(GN = weld node, CM = 123)
```

因此一个两板焊缝**每个焊缝位置拥有 2 个 RBE2**。焊缝节点是新建的；两块板各自
保留自己的网格，这正是关键所在。

## 工作流

对于完整的白车身（BIW），使用 `../ansa-biw-preprocess/SKILL.md` 做源到分段的
映射与累积装配整合。被拆分的中心线仍归属于其原始参考；要报告原始长度与实现长度、
部分段以及未解决的配对板件。在使用逐个导入 NAS 文件的构建脚本之前，先验证先前
的接头表示是否保留下来。

四个阶段。每个阶段都写出 JSON，因此某一步失败不会让前一阶段的成果白费。

```
scripts/seam_audit.py    offline geometry check (no ANSA, no license)
scripts/seam_extract.py  bead .stp -> centerline points, INSIDE ANSA
scripts/seam_build.py    assemble + connect + realise,   INSIDE ANSA
scripts/seam_chunks.py   fallback for the seams the manager refuses
scripts/seam_final.py    cleanup, acceptance numbers, deck export
```

### 传参——没有参数每个阶段都拒绝运行

**没有默认路径**。脚本过去自带参考模型的文件夹（`<project>/beads`、`<out>/weld`）
并且在裸 `exec()` 下就自行运行，结果没有上下文的智能体焊错了（或者根本没焊）
模型，却仍然看到成功。现在 `PARAMS` 是必需的，且在阶段开始前会检查其必需键：

| 脚本 | 入口 | 必需键 |
|---|---|---|
| `seam_extract.py` | `extract(PARAMS)` | `folder` |
| `seam_build.py` | `run(PARAMS)` | `nas_dir`, `seams_json`, `fe_type` |
| `seam_chunks.py` | `run(PARAMS)` | `bad_json`, `probe_xml`（可选：`fe_type`） |
| `seam_final.py` | `run(PARAMS)` | `probe_xml`（可选：`nas`, `delete_unused`, `delete_no_fe`, `out_json`） |
| `rbe2_to_bar.py` | `run(PARAMS)` | `work_dir` |
| `solid_rep.py` | `run(PARAMS)` | 无，但 `PARAMS` 必须非空 |
| `shell_rep.py` | `run(PARAMS)` | 无，但 `PARAMS` 必须非空 |

两种拒绝都会在异常文本中带有标记 `MCP_PRECONDITION:`，例如
`RuntimeError("MCP_PRECONDITION: seam_build: PARAMS is missing fe_type")`。
连接器把该标记读作*"脚本在触碰模型之前就拒绝了输入"*：它把该操作记作一次
干净失败，并保持**可安全重试**，而不是 `PARTIAL`——后者会阻止重试，因为模型
可能已经改变。守卫触发时没有任何东西被执行，因此改正后的 `PARAMS` 可以直接
重新传入。不要去掉该标记，也不要通过修改脚本来绕过守卫。

运行一个阶段的两种等价方式：

```python
# 1. set PARAMS, then exec — the script runs itself with your parameters
PARAMS = {"folder": r"<case>/beads", "out_json": r"<case>/_seam_lines.json"}
exec(open(r"<skill>/scripts/seam_extract.py", encoding="utf-8").read(), globals())
RESULT                      # left behind by the exec

# 2. same file, nothing happens at exec time, call the entry yourself
_SEAM_AUTORUN = False
exec(open(r"<skill>/scripts/seam_extract.py", encoding="utf-8").read(), globals())
RESULT = extract(PARAMS)    # run(PARAMS) for every other script
```

`_SEAM_AUTORUN` 是唯一的开关。它从*你 exec 进去的那个命名空间的* `globals()`
读取，所以要设在那里，并且要在 `exec` **之前**设置，而不是之后。它还会**粘住**：
一旦某个会话把它设为 `False`，同一命名空间里后续的每次 `exec` 也都保持安静，
当你自己用 `run(PARAMS)` 驱动每个阶段时这正是你想要的。如果下一个阶段应该自行
运行，把它设回 `True`（或 `del _SEAM_AUTORUN`）。

### 0. 先审计几何

```bash
python scripts/seam_audit.py --nas-dir <out>/parts --seams _seam_lines.json --radius 3
```

按焊道报告到最近壳节点的距离，以及半径范围内有多少个**不同零件**。范围内只有
一个零件的焊道是自焊，或焊到一个从未网格化的零件；离任何节点几百 mm 的焊道用
任何半径都焊不上。在消耗 license 时间之前先做这一步——在参考模型上，145 条缝
中有 118 条在 3 mm 处有两个零件，16 条有一个，5 条没有。

### 1. 提取中心线（ANSA）

```python
PARAMS = {"folder": r"<case>/beads",                    # one .stp/.step per bead
          "out_json": r"<case>/_seam_lines.json"}
exec(open(r"<skill>/scripts/seam_extract.py", encoding="utf-8").read(), globals())
RESULT
```

对 CAD 文件调用 `base.Open` 会**替换数据库**，所以每条焊道都是打开、测量、随即
丢弃；只有 JSON 留下来。轴线来自 `base.CreateCurvesAtTubesCenterLine(faces)`，
它返回 `{curve: {"diameter": d}}`，然后用 `base.EvaluateCurvePoint(curve, u)`
在 15 个站位上采样。

### 2. 构建连接（ANSA）

```python
PARAMS = {"nas_dir": r"<case>/parts",                   # one .nas per meshed part
          "seams_json": r"<case>/_seam_lines.json",
          "fe_type": "RBE2",                             # the only value honoured
          "xml_out": r"<case>/_conns.xml",
          "out_json": r"<case>/_seam_build.json"}
exec(open(r"<skill>/scripts/seam_build.py", encoding="utf-8").read(), globals())
RESULT
```

装配零件，为每条中心线重建一条样条，为每条曲线创建一个 `SeamLine_Type` 连接
且**连通性为空**，按距离扫描挂接板件，放置焊缝位置，并在末尾统一实现一次。

### 3. 扫描半径，而不是单纯放大它

默认 `steps = [(3.0, 2), (5.0, 2), (6.0, 1), (10.0, 1)]`，形式为
`(search_distance, find_exactly)`。第二个值不是细节：`(40.0, 2)`
会找到十几个零件却什么也满足不了，21 条缝正是在尝试更大半径时一直为空。

### 4. 把管理器仍然拒绝的切成小块

```python
PARAMS = {"bad_json": r"<case>/_bad_ids.json",          # the ids seam_build lost
          "probe_xml": r"<case>/_chunk_probe.xml",
          "fe_type": "RBE2",                             # or the quad rep used by shell_rep
          "xml_out": r"<case>/_conns.xml",
          "out_json": r"<case>/_seam_chunks.json"}
exec(open(r"<skill>/scripts/seam_chunks.py", encoding="utf-8").read(), globals())
RESULT
```

把每条失败的线切成约 20 mm 的小段，并对这些小段重跑同一条链。在参考模型上，
22 条缝产生了 97 个小段，其中 13 个焊上了。在所有合格小段都验证有 FE 表示之前，
保留原始连接。即便 `delete_originals=True`，部分实现的线也会保留，并在
`original_results` 中带有按原始线的小段审计。
`fe_type` 默认为
`RBE2`；请传入与主流程相同的表示，否则小段流程会把刚性蛛网重新放进已用四边形
焊接的 deck 里。

双零件连通性并不能证明焊上了：`seam_final` 会为指名了两块板却不拥有任何单元的
连接报告
`n_conn_no_fe`（四边形模式遇到不认识的接头会拒绝，而不回退）。用
`delete_no_fe` 删除它们，而不要算作已交付。
`shell_rep` 报告 `degenerate_removed`（无人认领的 RBE2 / 发育不良的 RBE3）和
`orphan_properties`；后者只报告，绝不删除——在有载荷的 deck 上删除一个 PSHELL
曾导致每个 GRID 都被重新编号。

### 5. 验收并导出

```python
PARAMS = {"probe_xml": r"<case>/_final_probe.xml",
          "delete_unused": True,
          "delete_no_fe": True,
          "nas": r"<case>/seam_welded.nas",
          "out_json": r"<case>/_seam_final.json"}
exec(open(r"<skill>/scripts/seam_final.py", encoding="utf-8").read(), globals())
RESULT
```

删除从未达到两个零件的连接，统计剩余项，检查悬空网格，并且——当给出 `nas` 时——
导出 deck 再回读，以证明焊缝确实在其中。当 deck 携带的 RBE2 少于模型中的两节点
RBE2 数量，或文件为空时，回读会抛出 `MCP_VERIFY_FAILED:`；GRID 数量不一致只会
打印出来。不给 `nas` 则不写 deck。

### 5b. 刚性焊缝装配的离线求解器预检

在施加刚度工况之前，对导出的 deck 运行预检：

```bash
python scripts/seam_solver_prep.py <case>/seam_welded.nas --report <case>/rigid_audit.json
```

该审计检查重复的 RBE2 从属自由度、同时作为主节点和从属节点出现的节点、缺失的
节点引用，以及小于 3° 的三角形角度。它不宣称已通过求解器验收。`seam_final`
还记录 `n_conn_realized` 和
`conn_unused`，以便把已定位的连接与 FE 区分开。

如果工程上选择六自由度全刚性焊缝，可以显式准备一份新的纯壳 deck。源 deck 会被
保留：

```bash
python scripts/seam_solver_prep.py <case>/seam_welded.nas --rigid-6dof --repair-slivers --out <case>/seam_prepared.nas --report <case>/prep.json
```

可选的碎边（sliver）修复只会把一条短自由边坍缩到一个已焊接节点上，要求另一端点为
非刚性、恰好两个同属性的壳、局部面积变化至多 1%。其他缺陷仍被标记为需重新网格化。
此重写只接受裸的壳/焊缝装配，即在施加其他 RBE2、载荷或 SPC 之前；把 CM=123
提升为 CM=123456 是一种接头刚度假设。准备好的文件只有在回读并重复审计之后才会
发布。对完成后的分析 deck 运行真正的求解器质量检查。

### 6. 可选：让焊缝变为弹性（RBE2 → CBAR）

```python
PARAMS = {"work_dir": r"<case>/weld",
          "diameter": 4.0,                               # bead diameter
          "export_nas": r"<case>/weld/seam_welded_bar.nas",
          "out_json": r"<case>/weld/_rbe2_to_bar.json"}
exec(open(r"<skill>/scripts/rbe2_to_bar.py", encoding="utf-8").read(), globals())
RESULT
```

把每个两节点 RBE2 替换为一个 `PBARL ROD` 的 CBAR，`DIM1` = 焊道
直径。把它作为后处理跑在已实现的模型上：连接管理器
无法生成杆单元（见陷阱），所以这是得到弹性焊缝的唯一途径。

每个焊缝位置变成 `plate A -- bar -- weld node -- bar -- plate B`。这在力学上
等同于一根全长杆：两根串联的共线杆给出 `EA/L1 + EA/L2 = EA/L`，中间的节点不增加
刚度。

三个或更多节点的蛛网被故意跳过——那是螺栓模式，把蛛网坍缩成单根杆只会连接
一个从节点。

切换表示会改变答案：RBE2 是刚性夹持（很硬，绝不可用于焊缝强度或疲劳），
CBAR 是弹性杆。要说明 deck 里装的是哪一种，并在切换后重跑模态检查——最先出现的
弹性模态会变化。

### 7. 可选：以实体焊缝焊接——CHEXA 砖体 + RBE3

```python
PARAMS = {"fe_rep": "RBE3-HEXA-RBE3",
          "width": 4.0,                                  # W — must be non-zero
          "height": 2.0,                                 # weld thickness, mm
          "export_nas": r"<case>/weld/seam_welded_solid.nas",
          "out_json": r"<case>/weld/_solid_rep.json"}
exec(open(r"<skill>/scripts/solid_rep.py", encoding="utf-8").read(), globals())
RESULT
```

连接管理器本身就能把焊缝建成**实体**：FE
表示 `RBE3-HEXA-RBE3` 在接头中穿过一块 CHEXA 砖体，每块板上带一个 RBE3
蛛网。这是交给应力或疲劳分析作业的表示；RBE2 和 CBAR 是不承载焊缝应力的
理想化。

两个条件决定它能否工作，而且两者都会静默失败：

| 条件 | 出错时的症状 |
|---|---|
| `W`（焊缝宽度）必须 > 0 | 卡片默认 `W = 0`，此时 `RealizeConnections` 返回 **0** 且没有单元——不是回退到 RBE2，而是什么都没有 |
| 焊缝材料必须存在于 deck 中 | ANSA 在实现时创建 MAT1，却**不把它写入导出**，于是 `PSOLID` 指向一个缺失的材料 |

`solid_rep.py` 会设置 `W`，应用模式默认值，实现，并在导出后补上缺失的 `MAT1`。

**焊缝厚度是一个参数，而不是间隙的结果。** 该模式拥有自己的设置，命名为
`<Type>_<Pattern>_<Field>`，存放在 ANSA profile 默认值中
（`config/<Profile>.defaults`，例如 `NVH.defaults`）：

| 键 | 含义 | 默认值 |
|---|---|---|
| `SeamLine_RBE3_HEXA_RBE3_Height` | 焊缝厚度，mm | 空 → 跟随板间隙 |
| `SeamLine_RBE3_HEXA_RBE3_StepLength` | 焊缝位置间距，mm | 空 → 自动（5 mm 网格下约 10 mm） |
| `SeamLine_RBE3_HEXA_RBE3_NumOfLayers` | 厚度方向的单元数 | 1 |
| `SeamLine_RBE3_HEXA_RBE3_NumOfStripes` | 宽度方向的单元数 | 1 |

只能通过 `connections.SetDefault(("SeamLine_RBE3_HEXA_RBE3_Height", "2.0"))`
访问它们。在参考模型上实测：

| `Height` | 砖体数 | 实测厚度 |
|---|---|---|
| 清空 | 832 | 0 – 2.64，中位数 0.49（跟随间隙，共面处坍缩） |
| 1.0 | 988 | 恰好 1.00 |
| 2.0 | 988 | 恰好 2.00 |
| 3.0 | 988 | 恰好 3.00 |
| 3.0 且 `NumOfLayers=2` | 948 | 每层 1.50 |

设置厚度还能**挽救退化位置**：`Height` 清空时 133 条缝中有 118 条实现，
设置后 133 条中有 132 条实现，因为固定厚度让砖体在两个中面重合处也能存在。

五面体变体：`RBE3-PENTA-RBE3` 在**尝试过的每个宽度（2 / 4 / 6 mm）下都产出零个
单元**，因此本版本只提供六面体砖。楔形焊缝必须手工构建。

预期是部分结果，而不是全部成功：在参考模型上 133 条缝中有 118 条以实体建成，
其余 15 条在同一次调用中回退为 RBE2（deck 中有 174 个 RBE2）。要按缝报告分布，
没有这份分布就绝不要把模型称为
"实体焊缝"。

### 8. 可选：以四边形壳焊接——节点共享

```python
PARAMS = {"fe_rep": "OVERLAP-SHELL",
          "width": 4.0,
          "root_shells": "Single Row",
          "fallback_rep": "RBE3-SHELL-RBE3",
          "restore_properties": True,
          "export_nas": r"<case>/weld/seam_welded_quad.nas",
          "save_ansa": r"<case>/weld/seam_welded_quad.ansa",
          "out_json": r"<case>/weld/_shell_rep.json"}
exec(open(r"<skill>/scripts/shell_rep.py", encoding="utf-8").read(), globals())
RESULT
```

`OVERLAP-SHELL` 用**坐落在现有板节点上的 CQUAD4** 构建焊缝，因此接头由共享
网格而非蛛网桥接。当焊缝在碰撞或耐久 deck 中需要看起来、表现得都像一个焊接
接头，又不想引入 RBE3 的额外自由度或砖体的厚度参数时，用这种表示。

在参考模型上实测（W = 4 mm，5 mm 板网格）：

| 指标 | 数值 |
|---|---|
| 实现数 | **108 / 133** |
| 新增壳 | 4 079（局部重划移除 6 个） |
| 跨越两个不同零件的四边形 | 4 415 个新四边形中的 3 339 个 |
| 四边形短边 | p50 4.74 mm（≈ W） |
| 四边形长边 | p50 5.51 mm（跟随板网格，而不是 `StepLength`） |
| 创建的 RBE2 / RBE3 | **0 / 0** |

**模式必须匹配接头，容差不是杠杆。** 在被 `OVERLAP-SHELL` 拒绝的 22
条缝中，每一条都已经指名了**两个零件**，所以连接管理器能看到配对板件——只是
模式拒绝了这个接头。这 22 条的实测接头几何：11 条近共面（0–2°），6 条夹层
（175–180°），5 条近垂直（67–112°）。

加宽搜索没有帮助，反而更糟，因为会有更多候选必须满足更严格的条件：

| 设置 | 实现的缝数（共 22） |
|---|---|
| 默认 | **1** |
| `SearchDist` 5 / 10 / 20 mm | 0 / 0 / 0 |
| `Parameters_Gap` 0.5 / 1 / 2 / 3 / 5 mm | 0 / 0 / 0 |

所以模式一旦拒绝就立刻停止调容差——改用别的表示。`fallback_rep`
（默认 `"RBE3-SHELL-RBE3"`）会对第一遍留下的所有无 FE 项跑第二遍。
该模式没有根部几何要求，在这里实现 **22 / 22**，从而给出完整覆盖：

| 轮次 | 表示 | 连接数 |
|---|---|---|
| 1 | `OVERLAP-SHELL`，单行，节点共享 | 111 |
| 2 | `RBE3-SHELL-RBE3`，蛛网约束的条带 | 22 |
| 留下无 FE | — | **0** |

两类并不等价——第 1 遍与板件共享节点，第 2 遍用 RBE3 约束条带——所以要报告
哪些连接来自哪一遍。

该家族的其余模式（`T-JOINT-SHELL`、`EDGEWELD-SHELL`、`LASERWELD-SHELL`、
`CRIMPWELD-SHELL`、`Y-JOINT-SHELL`）只构建焊趾条带——整个模型约 **90 个壳**，
不是焊缝桥接。`RBE3-SHELL-RBE3` 单独使用时确实能实现全部 133 条，但它的
2 090 个四边形是**悬空的**：没有一个与板件共享节点，它们靠 3 107 个 RBE3
约束。把它用作回退，而不是默认。

两个副作用由脚本计数，绝不留给人事后发现：

| 副作用 | 参考模型 |
|---|---|
| 焊缝周围的局部重划 | 新增 4 079 个壳，移除 6 个 |
| 板壳被重新分配给按焊缝的属性 | **1 971**——厚度保留，材料 id 改变 |

单行运行，用 `ansa_diff` 实测：壳 +2 560，RBE2 2 252 -> 86，
RBE3 0 -> 300，属性 22 -> 50，恢复后**被重新赋属性的为 0**——
也就是说恢复在 diff 中可见，不只是声称。

**导出会丢弃焊缝材料。** 模型能把全部 50 个属性解析到材料，但
`OutputNastran` 只写出原有的 22 张 `MAT1` 卡片，留下 7 个属性带着悬空的
MID。`patch_materials()` 把它们追加进去；随后 deck 以 28 张 `MAT1` 对应
28 个不同 MID 闭环。这与实体表示具有相同的故障，而且两者都是静默的。

两者都要报告。一次悄悄改掉 3 % 板件属性的焊缝流程是建模变更，不是显示细节。

#### 单行还是双行？

`SeamLine_OVERLAP-SHELL_RootShells` 出厂默认是 **`"Double Row"`**，它构建两排
四边形在一条脊线上相接——每块板一排，对搭接接头是正确的，但容易被读成
"重复的连接单元"。**本技能默认使用 `"Single Row"`**：一条从板边缘连到另一块板
的腹板，单元数大约减半。传入 `root_shells="Double Row"` 可恢复出厂行为。

| `RootShells` | 实现数 | 新增壳 | 重新赋属性 | 桥接四边形 |
|---|---|---|---|---|
| `"Single Row"`（技能默认） | 111 | **2 389** | 1 038 | 1 875 |
| `"Double Row"`（ANSA 默认） | 108 | 4 073 | 1 971 | 3 339 |

用
`connections.SetDefault(("SeamLine_OVERLAP-SHELL_RootShells", "Single Row"))`
显式设置它，或者干脆不动 `root_shells`，由脚本完成。

#### 把属性放回去

**没有任何东西会自动恢复它们。** `EraseConnectionFeRep`
只移除模式拥有的 FE 实体，把被重新赋属性的板壳留在焊缝属性上——所以一次后来
被"撤销"的流程仍然改变了模型。

`restore_properties=True` 依据实现前取的快照，把原始 PID 写回模式重新分配过的
每个壳。已验证：改动 1 038 个，恢复 1 038 个，残留改动 0 个，且导出的 deck 中
没有任何原有单元带有不同的属性。

## 参数

| 键 | 默认值 | 含义 |
|---|---|---|
| `folder` / `out_json` | — | 焊道文件夹、中心线 JSON 输出 |
| `n_pts` | 15 | 沿每条焊道轴线采样的站位数 |
| `nas_dir` | — | 每个已网格化零件一个 `.nas` |
| `steps` | `[(3,2),(5,2),(6,1),(10,1)]` | `(search_distance, find_exactly)` 扫描 |
| `fe_type` | —（`seam_build` 必需） | 本版本唯一认可的值：`"RBE2"`（见陷阱）。省略它会创建**完全没有任何 FE**的连接，而调用仍然返回成功 |
| `chunk` / `samples` | 20.0 / 40 | 回退小段长度、曲线采样 |
| `delete_unused` | True | 丢弃少于两个零件的连接 |
| `diameter` | 4.0 | CBAR 后处理用的杆直径 |
| `fe_rep` | `"RBE3-HEXA-RBE3"` | 实体焊缝表示；`"RBE2"` / `"RBE3"` 也有效 |
| `width` | 4.0 | 焊缝宽度 `W`——任何实体表示都**必须非零** |
| `height` | None | 焊缝厚度，单位 mm；None 让模式跟随板间隙 |
| `step_length` | None | 焊缝位置间距，单位 mm |
| `num_layers` | None | 厚度方向的单元数 |
| `fe_rep`（四边形） | `"OVERLAP-SHELL"` | 四边形焊缝模式；必须匹配接头类型 |
| `root_shells`（四边形） | `"Single Row"` | 每条缝一条腹板；`"Double Row"` 恢复 ANSA 默认 |
| `fallback_rep`（四边形） | `"RBE3-SHELL-RBE3"` | 对强化接头模式拒绝的缝跑第二遍；`""` 禁用 |
| `restore_properties`（四边形） | False | 在被重新赋属性的板壳上写回原始 PID |
| `conn_map` | `out_json` 旁边 | 连接旁路文件路径；`False` 跳过。**对 `SeamLine_Type` 未验证**：捕获规则与焊点和胶粘技能相同（已实现的连接拥有一个容器零件，其 id 等于连接 id），该规则尚未针对焊缝案例运行过。当规则不成立时 `seam_build` 会打印 `!!` 并报告 `conn_map.with_fe == 0`，所以捕获失效是响亮的，不是静默的 |
| `export_nas` / `save_ansa` | — | 后处理输出路径 |

## 决定焊缝成败的规则

1. **中心线要密集采样。** 145 条参考焊道中有 75 条偏离弦线，最严重的在
   224 mm 长的焊道上偏离 **76.6 mm**。3 点的样条会切掉那个弯，焊缝随后就沿
   错误路径走；15 个站位能跟上它。
2. **`EvaluateCurvePoint` 取归一化弧长，0..1**，不是毫米。
   喂毫米进去会静默地把所有采样夹到第一个毫米内。
3. **连通性必须从空开始。** 先 `CreateConnectionLine(type, curves, id, [])`
   再 `AutoSetConnectivityInConnections`——对于没有模块 id 的零件，
   `EntsToConnectivityString` 返回 `"-1"`，而 `-1` 的连通性什么也焊不上。
4. **`find_exactly` 必须与物理相符。** 两板焊缝用 2，同一个冲压件内的包边用
   1。对自焊要求 2 永远不可能成功。
5. **只在末尾实现一次。** 对已经拥有 FE 表示的连接调用 `RealizeConnections`
   会再添加一个表示。
6. **每个焊缝位置需要自己的节点。** 不要把板节点用作 `GN`：按构造该位置位于
   两块板之间，复用板节点会让接头偏心。

## 耗费数小时的陷阱（均在 24.1.2 上验证）

| 陷阱 | 事实 |
|---|---|
| `RealizeConnections` 不校验 FE 名称 | 未知字符串返回相同的成功计数和相同的 RBE2 输出——`RBAR`、`CWELD` 和 `ZZZ_NONSENSE` 都作为 RBE2 "正常工作"。而**已知**但无法构建的模式反而返回 **0**。所以 0 意味着"已识别但失败"，绝不是"未知名称"。 |
| SeamLine 上的 `W` 默认为 0 | 宽度为零时每个实体模式都静默地什么也不建（`realized = 0`）。在归咎于 FE 名称之前，先读出 `W` 并把它设为焊道直径。 |
| 焊缝材料被创建但不被导出 | 模型里有 `MAT1 n`，deck 里没有：`PSOLID` 最终指向文件中不存在的材料。导出后打补丁。 |
| `RBE3-PENTA-RBE3` | 在每个宽度下都返回 0——本版本中焊缝没有五面体/楔形变体，只有六面体砖体。 |
| `connections.SetDefault` 是会话全局的 | 该值在 `session.New()` 之后以及之后每次实现中都保留。"不去动它"的运行会继承上一次运行所设的值——用 `""` 清空某个键可恢复模式自己的规则。正是这一点让两次看似相同的运行产出不同的砖数。 |
| 模式设置不在 API 文档中 | 它们位于 `config/<Profile>.defaults`，每种模式有数百个带注释的键。在得出某个尺寸不可设置之前，先 grep 该文件。 |
| `EraseConnectionFeRep` 不会撤销重划 | 模式重建的壳留在模型中，因此**在同一会话中扫描多个模式会累积**——`LASERWELD-SHELL` 在扫描中显示 "+818 shells"，在干净会话中显示 "+90"。每个新模式配一个全新会话，否则数字会说谎。 |
| 四边形模式只为自己的接头构建 | `OVERLAP-SHELL` 让 133 条缝中有 25 条完全没有 FE；它不会回退。报告这些 id，而不要假定是缺陷。 |
| 没有任何东西撤销重新赋属性 | `EraseConnectionFeRep` 清除 FE 实体，但不清除被重新分配给焊缝属性的板壳。如果需要原始分配可恢复，先快照 element→PID。 |
| `RootShells` 默认为 `"Double Row"` | 于是搭接焊缝显示为两排四边形在一条脊线上相接。它不是重复——这是模式的默认值；`"Single Row"` 给出单腹板。 |
| 被拒绝的缝不是容差问题 | 全部 22 条被拒绝的缝都已指名两个零件。`SearchDist` 5/10/20 mm 给出 0，`Parameters_Gap` 0.5–5 mm 给出 0，而默认是 1。加大搜索半径永远不会把错误的接头类型变成正确的。 |
| `search_distance` 的有用性不是单调的 | 整个模型只有一个数；太小会漏掉较远的板件，太大会让 `find_exactly=2` 无法满足。成对扫描，并把失败项带下去。 |
| `GetAllConnectionSettings(conn)` 返回 `None` | 对 `SeamLine_Type` 文档说明为"无参数"；运行时无法枚举合法的 FE 取值。 |
| 无法从实体读取连通性 | `get_entity_values(deck, ["Connectivity"])`、`"CNCTN"`、`"Parts"`、`"PID"` 全都回答 `{}`。用 `OutputConnections(conns, "XML", path)` 回读并解析它。 |
| XML 标签取决于连接类型 | 线用 `connection_1d`，点用 `connection_0d`。只认识 `_1d` 的解析器会把每个焊点都报告为未挂接。 |
| `get_entity_values(deck, None)` | 抛出 `invalid parameters`；必须列出卡片标签。而且 `G1..G4` 返回的是**带负 id 的 Entity 句柄**，不是 int。 |
| `SetWeldPosition` 的手动方法需要 GUI | `"Automatic"` 可以无界面工作；`"Manual"` 返回空的失败列表且什么也不做。 |
| 在回退成功之前就删除 | 曲线会随连接一起消失。先构建小段，再删除。 |
| 实现后壳数增加 | 插入焊缝节点会拆分一个壳：参考模型上 63 188 → 63 338。不是缺陷。 |
| `base.BestView` 只接受一个 Entity | 传列表会抛出 `argument 1 must be ansa.base.Entity`；整个模型用 `base.ZoomAll()`。 |
| `CollectEntities(deck, None, "PBARL")` | **0**。杆属性存储为 `PBARL_ROD`；卡片存在时查询 `PBARL` 或 `PBAR` 都报告没有属性。 |
| `PBARL` 在**导出**时丢失 `DIM1` | 实体回答 `DIM1 = 4.0`，deck 却仍写出不带直径的 `PBARL 5001 1 MSCBML0 ROD`，且没有任何警告。在 `OutputNastran` 之后补第 41-48 列——即 `rbe2_to_bar.py` 中的 `patch_pbarl_dims()`。 |
| CBAR / PBARL 无法通过 API 创建 | `CreateEntity` 对两者都返回 `None`；写一个小的 `.nas` 再 `InputNastran` 它，然后在导入的实体上设置 `DIM1`。 |
| 读取 RBE2 的节点 | `"GM NSET"` 返回 `{}`；用 `base.CollectEntities(deck, rbe2, "GRID")`，对两节点连接它恰好返回 `[GN, GM]`。 |
| `.nas` deck 按文件编号 | 每个零件文件里，节点**和**属性 id 都从 1 重新开始，因此离线分析必须以 `(file, id)` 为键，否则 22 个零件会坍缩成一个，每条缝看起来都只有单个零件。 |

## 失败分类

参考模型上每个自发失败都属于四类之一——先分类，再发明修复方法：

| 症状 | 数量 | 是什么 | 怎么办 |
|---|---|---|---|
| chord = 0 | 4 | 这个"焊道"是焊核，不是焊缝 | 改用 `SpotweldPoint_Type` 构建 |
| 一条焊道两条中心线 | 4 | `CreateCurvesAtTubesCenterLine` 返回了两个候选 | 按中点距离去重，保留较长的 |
| 强曲率 | 5 | 66-118 mm 焊道，23-40 mm 拱起 | 切成 20 mm 小段 |
| 局部投影失败 | 9 | 该线无法投影到两块板上 | 切段，然后报告剩下的 |

切段在 97 个小段中救回 13 个；其余是第二块板不在模型里的缝。要如实说明，
而不是再次加大半径。

## 验证

以下各项都必须成立，且从模型和导出的 deck 中读取：

在焊缝流程之前调用 `ansa_snapshot("pre_weld")`；之后 `ansa_diff("pre_weld")`
会显示究竟改动了什么（新增的单元，以及任何被重新分配给焊缝属性的板壳），
而 `ansa_verify("counts,native")` 用一次调用约两秒就能回答结构门禁。
下面的表格就是这些数字必须说明的内容。

`native` 还会运行 **ANSA 自带的连接检查**，这是了解某条缝为何被拒绝或可疑的
最快方式——它按连接返回一条消息和一个错误码，而不只是一个计数：
`E3881` 总厚度不良，`E3877` 外部零件间距不良，`E3880` 翻边角度不良，`E3875`
投影失败。在参考模型上，它对 133 条缝标记了 154 个问题，而手写的结构检查
一个都看不到。

该分组是**参考性的，不是验收门禁**：ANSA 的阈值比一般项目更严格，某条缝可能
被标记（总厚度不良、翻边角度不良）却仍是正确的工程选择。当这些代码能解释问题时
引用它们；不要因为检查说 `error` 就否定一个焊缝。

| 门禁 | 期望 |
|---|---|
| 保留的连接 | 每个都指名 ≥ 2 个零件（从 XML 读取，而非实体） |
| FE 覆盖 | 每个保留连接 `GetFirstFeRep` 都返回东西 |
| RBE2 数量 | 非零，且每个 RBE2 都有 `No.of.Nodes ≥ 2` |
| 悬空 GRID | **0**，统计被壳、杆以及 RBE2 `GN` 使用的 GRID |
| deck | `.nas` 携带 `RBE2` 卡片，另有每个零件的 `PSHELL` 和 `MAT1` |
| 单元增量 | 壳数增长仅来自焊缝节点拆分 |
| 杆变体 | 每个 CBAR 有两个节点，`PBARL_ROD` 存在，且导出的 `PBARL` 行在第 41-48 列携带 `DIM1` |
| 实体变体 | 存在 `CHEXA` 卡片，每个 `PSOLID` 的 MID 在 deck 中都有 `MAT1`，且 deck 中残留的 RBE2 都归因到点名的回退缝 |
| 四边形变体 | `CQUAD4` 数量增加，`RBE2`/`RBE3` 为零（节点共享焊缝两者都不需要），列出失败的连接 id，并报告被重新赋属性的壳数 |

一个 22 零件、63 188 壳的副车架上的参考数字：145 条中心线，120 条完整缝 +
13 个小段，133 个连接全部为双零件，2 252 个 RBE2，0 个自由 GRID，
实现后 63 338 个壳。

## 汇报

按缝组说明：多少条以一条线焊成，多少条需要切段，
多少条仍然无法构建及其原因。把三个断言区分开：连接存在、焊缝产生了单元、
接头在工程上有效（本文没有任何内容断言第三点——RBE2 焊缝是刚性夹持，不是焊缝，
绝不可用于焊缝强度或疲劳）。

绝不只是根据 `RealizeConnections` 的返回值就报告成功：它数的是连接，
不是单元，而且它接受无意义的参数。

## 随附资源

除 `seam_audit.py` 外，`scripts/` 下的每个脚本都在 ANSA 内运行，且**它们全部在
没有 `PARAMS` 时拒绝运行**——必需键与 `_SEAM_AUTORUN` 开关见*传参*一节。
`seam_audit.py` 是唯一的离线工具；它接收 CLI 标志，而不是 `PARAMS`。

- `scripts/seam_audit.py` — 离线：每条焊道到最近节点的距离与不同零件数。
  在接触 ANSA 之前运行。
- `scripts/seam_extract.py` — 焊道 STEP → 中心线点、直径、弦长与拱高，
  每条焊道一个数据库。
- `scripts/seam_build.py` — 装配、创建线、扫描半径、放置焊缝位置、实现一次。
- `scripts/seam_chunks.py` — 把被拒绝的缝切成小段并重试。
- `scripts/seam_final.py` — 删除未使用的连接、验收数字、deck。
- `scripts/rbe2_to_bar.py` — 后处理：每个两节点 RBE2 变成一个 `PBARL ROD` 的
  CBAR；把直径补回导出的卡片。
- `scripts/solid_rep.py` — 实体焊缝：设置 `W` 的 `RBE3-HEXA-RBE3`，并把缺失的
  `MAT1` 追加到导出的 deck。
- `scripts/shell_rep.py` — 节点共享的四边形焊缝：`OVERLAP-SHELL`，统计重划与
  重赋属性两个副作用并列出失败的缝。
- `references/api-verified.md` — 上面每个陷阱背后的精确签名与负面结果。
- `references/failure-taxonomy.md` — 来自 143 条焊道模型的测量数据。
