# 已验证的 API——ANSA 24.1.2，焊缝

下面的签名读自 24.1.2 的 Sphinx 参考文档
（`<ANSA_HOME>/docs/extending/python_api/html/reference/api_ref_ansa/generated/`），
随后在活动的 GUI 会话中实际运行过。标为**负面**的内容都试过且无效——记录下来
以免下一次重蹈覆辙。

## 几何

```python
base.CreateCurvesAtTubesCenterLine(input_ents) -> dict
#   input_ents: list of faces and shells
#   returns {curve_entity: {"diameter": float}}
#   one entry per tube found; a bead can yield two entries (see taxonomy)
```

```python
base.EvaluateCurvePoint(CURVE, U) -> list[float]     # [x, y, z]
#   U is the NORMALISED arc length, 0.0 .. 1.0 - not millimetres.
#   U = 0.6 means 60% along the curve.
```

```python
base.CreateCurve(total, x, y, z) -> object
#   total points, three parallel coordinate lists. Produces a spline through
#   the points; use >= 15 stations for a curved bead.
```

## 连接

```python
connections.CreateConnectionLine(type, curves, id, connectivity) -> Entity
#   type: "SpotweldLine_Type" | "AdhesiveLine_Type" | "SeamLine_Type" | "Hemming_Type"
#   id: 0 lets ANSA assign; connectivity: [] on purpose, fill it with AutoSet
```

```python
connections.AutoSetConnectivityInConnections(
    connections, filter_visible=False, output_mode='pid',
    search_faces=True, search_shells=True, search_solids=False, search_tubes=False,
    search_projection=True, search_holes=False,
    use_hole_shape=True, use_hole_proximity=True,
    hole_proximity_distance=100.0, hole_proximity_angle=10.0,
    match_hole_params='any', search_distance=5.0, use_settings=False,
    search_on_direction=False, search_from=-1.0, search_to=1.0,
    find_nearest=2, find_up_to=2, find_exactly=2,
    between_parts=False, clear_connectivity=True,
    tubes_feature_line_angle_limit=30.0, consider_part_hierarchy=False,
) -> None
#   Clears each connection's connectivity, then re-detects it.
#   search_distance is ONE number for the whole model - sweep it.
#   find_exactly=2 is unsatisfiable when more parts than that are in range.
```

```python
connections.SetWeldPosition(connections, set_method='Manual') -> list[Entity]
#   "Automatic" works headless. "Manual" needs the GUI and returns an empty
#   failure list immediately - it is not a no-op you can script around.
```

```python
connections.RealizeConnections(connections, parameters) -> int
#   parameters: {"<Type>": "<FE rep>", "<Type>_<FE rep>_<field>": "<value>"}
#   Returns the number of connections realised; 0 when all failed.
```

```python
connections.EraseConnectionFeRep(connections) -> int
connections.CollectConnectionCurves(connection) -> list[Entity]
connections.GetFirstFeRep(connection) / GetNextFeRep(connection)
connections.OutputConnections(connections, filetype, filename) -> int   # "XML" | "VIP"
connections.GetAllConnectionSettings(connection) -> object | None
connections.GetConnectionSettings(connection, keys) -> object | None
```

## 模型

```python
base.InputNastran(filename, ..., merge_parts='on', model_action='merge_model', ...)
#   repeated calls append to the current database; this is how 22 part decks
#   become one model. Property ids are offset automatically.
base.OutputNastran(filename=...) -> int
base.ZoomAll()
base.BestView(entity)        # ONE entity, not a list
base.SaveAs(path) -> int
```

## 负面结果

| 尝试过 | 结果 |
|---|---|
| `base.CollectEntities(deck, None, "PART")` | **0**。零件实体类型是 `"ANSAPART"`；要用它，否则在存在 23 个零件时计数却读成"没有零件"。 |
| `RealizeConnections(conns, {"SeamLine_Type": "RBAR"})` | 返回成功并生成 **RBE2**。`"CWELD"` 和 `"ZZZ_NONSENSE"` 同样如此——未识别的名称会不警告地回退到该类型的默认值。 |
| `GetAllConnectionSettings(seam_connection)` | `None`。`SeamLine_Type` 的合法 FE 表示无法在运行时枚举。 |
| `conn.get_entity_values(deck, ["Connectivity"])`（还有 `CNCTN`、`ConnectivityString`、`Parts`、`PID`、`Defined`、`FE Rep`） | 每个标签都回 `{}`。连通性只能通过 `OutputConnections` 查看。 |
| `element.get_entity_values(deck, None)` | 抛出 `Entity.get_entity_values: invalid parameters`。必须列出标签。 |
| `get_entity_values(deck, ["G1", ...])` 类型检查 | 返回的是 **Entity** 对象（内部 id 为负），因此 `isinstance(x, int)` 会把所有东西过滤掉，每个节点看起来都未被使用。 |
| `base.BestView([shell, ...])` | `argument 1 must be ansa.base.Entity, not list`。 |
| `constants.ANSA` | `module 'constants' has no attribute 'ANSA'`——对这些 deck 请用 `constants.NASTRAN`。 |

## 连接列表 XML

`OutputConnections(conns, "XML", path)` 是唯一的回读途径。结构如下：

```xml
<connection_group>
  <id> 1 </id>
  <connected_to> <pid> 1 </pid> <pid> 16 </pid> </connected_to>
  <connection_list>
    <connection_1d>                 <!-- lines -->
      <id> 100004 </id> <type>seamweld</type>
      <loc_list> <loc> x y z </loc> ... </loc_list>
    </connection_1d>
    <connection_0d>                 <!-- points -->
      <id> 100242 </id> <type>spotweld</type> <loc> x y z </loc>
    </connection_0d>
  </connection_list>
</connection_group>
```

`connected_to` 为空表示该连接没有找到板件。共享同一对 PID 的连接会被归到一组，
因此一个组里可以有多个 `connection_1d`。

## RBE2 → CBAR 后处理

读取一个已实现的两节点 RBE2：

```python
vals  = e.get_entity_values(deck, ["GN", "CM", "No.of.Nodes"])
#   GN: Entity (grid), CM: 123, No.of.Nodes: 2
grids = base.CollectEntities(deck, e, "GRID")     # -> [<GN grid>, <GM grid>]
# "GM NSET" returns {} - the node list is only reachable this way
```

创建杆单元——**`CreateEntity` 做不到**，卡片必须以 deck 的形式进来：

```python
PBARL,%d,1,,ROD,%.3f                       # PID, MID, GROUP(empty), TYPE, DIM1
CBAR,%d,%d,%d,%d,%.4f,%.4f,%.4f            # EID, PID, GA, GB, X1, X2, X3
base.InputNastran(temp_nas)                # appends to the current model
```

然后在导入的属性上把直径写回去，因为导入保留了
`SECTION='ROD'` 却丢掉了 `DIM1`：

```python
pid.set_entity_values(deck, {"DIM1": 4.0})
```

导出时又在相反方向重演一次：实体回答 `DIM1 = 4.0`，
而 `OutputNastran` 却写出 `PBARL       5001       1MSCBML0 ROD` 就结束了。导出后
补每条 `PBARL` 行的第 41-48 列（`patch_pbarl_dims`）。

| 查询 | 回答 |
|---|---|
| `CollectEntities(deck, None, "PBARL")` | **0** |
| `CollectEntities(deck, None, "PBAR")` | **0** |
| `CollectEntities(deck, None, "PBARL_ROD")` | 1 |
| `__PROPERTIES__` | 23（22 个 PSHELL + 1 个杆） |

## SeamLine_Type 的 FE 表示——实测

名称不被校验，所以了解真相的唯一办法是实现，然后数产出了什么。
在 133 条缝的参考模型上的结果（W = 4 mm）：

| 传入的名称 | 返回数 | SOLID | RBE2 | RBE3 | 判定 |
|---|---|---|---|---|---|
| `RBE2` | 133 | 0 | 2 252 | 0 | 默认，两节点刚性连接 |
| `RBE3` | 132 | 0 | 0 | 2 205 | 真实，多节点插值蛛网 |
| `RBE3-HEXA-RBE3` | 118 | **832 CHEXA** | 174 | 3 722 | 真实：实体砖体 + 每侧一个蛛网 |
| `RBE3-PENTA-RBE3` | **0** | 0 | 0 | 0 | 已识别但什么也不建，在 W = 2 / 4 / 6 下 |
| `RBAR`, `CWELD`, `RBE3-HEXA`, `HEXA-RBE3`, `RBE3-WEDGE-RBE3`, `ZZZ_NONSENSE` | 133 | 0 | 2 252–2 284 | 0 | 未知名称静默回退到 RBE2 |

读这张表：**0 是诊断，不是失败**。未知名称不可能返回 0——它返回 RBE2 默认值。
所以 `RBE3-HEXA-RBE3` 返回 0 意味着该模式存在但无法构建，而 `RBE3-PENTA-RBE3`
在每个宽度下都返回 0 意味着楔形变体对缝未实现。

## 实体焊缝的具体细节

`W`——连接卡片上的焊缝宽度：

```python
c.get_entity_values(deck, ["W"])          # -> {'W': 0.0}   default!
c.set_entity_values(deck, {"W": 4.0})     # bead diameter
```

`W = 0` 时六面体模式返回 0 个单元且没有任何警告。设置了 `W`
它就能构建；焊接宽度还会影响 RBE3 蛛网的尺寸（在 W = 2/4/6 mm 之间，蛛网节点数
在 3 640 与 3 722 之间变化）。

### 模式设置——决定砖体几何的那些

每个连接模式都有自己的参数块，命名为
`<Type>_<Pattern>_<Field>`，存放在 profile 默认值中
（`config/<Profile>.defaults`——`NVH.defaults`、`CrashSafety.defaults` 等；
grep 该文件，它为每种模式列出数百个键）。只能通过以下方式访问：

```python
connections.SetDefault(("SeamLine_RBE3_HEXA_RBE3_Height", "2.0"))   # -> 1 on success
```

| 键 | 作用 | 已验证 |
|---|---|---|
| `SeamLine_RBE3_HEXA_RBE3_Height` | 焊缝厚度，单位 **mm** | 1.0 / 2.0 / 3.0 给出 1.00 / 2.00 / 3.00 mm 的砖体 |
| `SeamLine_RBE3_HEXA_RBE3_StepLength` | 焊缝位置间距，mm | 20 → 474 块砖体，中位长度 21.03 mm |
| `SeamLine_RBE3_HEXA_RBE3_NumOfLayers` | 厚度方向的单元数 | Height 3 下 2 层 → 每层 1.50 mm |
| `SeamLine_RBE3_HEXA_RBE3_NumOfStripes` | 宽度方向的单元数 | 未实测 |

**`SetDefault` 是会话全局的，而且没有任何东西会清空它。** 它在
`session.New()` 之后以及之后每次实现中都保留；从不碰它的运行会继承上一次运行的
值。用 `""` 清空某个键可回到模式自己的规则。否则两次仅在之前设过什么上不同的运行
会给出不一致的结果，当年"厚度是几何决定的"这一结论正是这样被误得出的。

同一块中尚未实测的其他键：
`SpecifyGap`、`SearchDist`、`RBE3Diam`、`PSOLID_ID`、`InsertRBE2`、
`OrientOnP1/P2`、`FailIfAspect`、`FeatureAngle`、`DistributionIndex`、
`DistributionOnLen/OffLen`、`KeepAllBranches`、`SeparateRefCPinflags`。

导出中的材料漏洞：

```
model:  MAT1 23 exists (created during realisation)
deck:   PSOLID        23      23      SMECH
        MAT1 1..22 only            <- MID 23 missing, property dangles
```

`patch_materials()` 补上缺失的卡片；小字段布局很关键——
从第 9 列开始六个 8 列字段（`MAT1    ` 是补齐到 8 列的标签），并且
密度写成 `7.85-9`，而不是 `7.85e-09`：

```
MAT1          23  210000           0.300  7.85-9
```

查询结果：实体对 `CollectEntities(deck, None, "SOLID")` 有回答
（ANSA 内部类型 529）；把 `CHEXA` / `CPENTA` 当实体类型查询返回 0，所以实体
计数无法说明卡片类型——要判断就去 grep deck。

## 壳 / 四边形表示

`config/<Profile>.defaults` 列出了 `SeamLine_Type` 的整个菜单；其中构建壳而不是
杆、砖体或蛛网的条目有：

| 模式 | 意图 | 实测（W = 4，5 mm 网格） |
|---|---|---|
| `OVERLAP-SHELL` | 搭接接头，四边形坐落在现有节点上 | **108 / 133**，+4 073 个壳，3 339 个四边形桥接两个零件，0 个 RBE2/RBE3 |
| `OVERLAP-SHELL-CLOSED` | 同上，封闭根部 | 95 / 133 |
| `T-JOINT-SHELL` | T 形接头 | 133 / 133 但仅约 500 个壳 |
| `T-JOINT-SHELL-CLOSED` / `-DOUBLE-CLOSED` | T 形接头，封闭 | 62 / 71 |
| `EDGEWELD-SHELL` | 边缘焊 | 133 / 133 但仅 **+90** 个壳 |
| `LASERWELD-SHELL` / `-CLOSED` | 激光焊 | 133 / 132，各 +90 |
| `CRIMPWELD-SHELL` | 压接焊 | 132，+90 |
| `Y-JOINT-SHELL` | Y 形接头 | 75，+1 960 |
| `RBE3-SHELL-RBE3` | 条带 + 每侧一个蛛网 | **133 / 133**，+2 090 个四边形，**全部悬空**，+3 107 个 RBE3 |
| `SHELL_RBE3` | 条带 + 单个蛛网 | 86，+1 109 |

"+90 shells" 的那些模式只增加一条焊趾条带；它们不是焊缝桥接。节点共享的是那些
`-SHELL` 接头模式，而且每一种只在接头确实是该类型的地方构建——`OVERLAP-SHELL`
会报告 25 条缝没有 FE，而不是静默地造出错误的东西。

参考模型上的四边形尺寸：短边 p50 4.74 mm（跟随 `W`），长边
p50 5.51 mm（跟随板网格，`StepLength` 对该模式没有影响）。

### 节点共享四边形流程的副作用

`OVERLAP-SHELL` 会重新网格化并重新赋属性，在模型内用前后各一次
element→property 快照实测：

| 影响 | 数值 |
|---|---|
| 新增壳 | 4 079 |
| 重划移除的壳 | 6 |
| 被重新分配给按焊缝属性的板壳 | **1 971** |
| 属性 | 22 → 28 |
| 被重新赋属性壳的厚度 | 不变 |
| 被重新赋属性壳的材料 id | **改变**（例如 PID 1/MID 2 → PID 52/MID 4） |

### 行数与恢复属性

`SeamLine_OVERLAP-SHELL_RootShells` 默认为 `"Double Row"`。两排在接头上的
一条脊线相接，很容易被误认为重复单元。

| `RootShells` | 实现数 | 新增壳 | 重新赋属性 | 桥接四边形 |
|---|---|---|---|---|
| `"Double Row"` | 108 / 133 | 4 073 | 1 971 | 3 339 |
| `"Single Row"` | 111 / 133 | 2 389 | 1 038 | 1 875 |

```python
connections.SetDefault(("SeamLine_OVERLAP-SHELL_RootShells", "Single Row"))   # rc=1
```

恢复板件属性——API 里没有任何东西做这件事：

```python
before = snapshot(deck)                 # {eid: (pid, pid_entity)}
# ... realise ...
fixed = restore(before, deck)           # writes the old PID back, returns the count
```

在参考模型上验证：1 038 个壳被重新分配，1 038 个被恢复，残留改动 0 个；随后导出
的 deck 中**没有任何**原有单元带有不同的属性。焊缝四边形保留自己的属性——只回滚
板件的分配。

### 为什么接头模式会拒绝某条缝——以及为什么容差修不好它

在参考模型上 `OVERLAP-SHELL` 拒绝了 22 条缝。它们每一条都已经
指名了**两个零件**（`P1`、`P2` 已填，`Error Class = "No FE Rep."`），所以失败
是几何性的，不是连通性的。这 22 条的接头角度从网格量得（Newell 法向，两个最近的
不同零件）：

| 类别 | 缝数 |
|---|---|
| 近共面（0–2°） | 11 |
| 夹层（175–180°） | 6 |
| 近垂直（67–112°） | 5 |

容差扫描，每一次都在干净加载的 22 缝隔离模型上：

| 杠杆 | 取值 | 实现数 |
|---|---|---|
| — | 默认 | 1 |
| `SeamLine_OVERLAP-SHELL_SearchDist` | 5 / 10 / 20 mm | 0 / 0 / 0 |
| `SeamLine_OVERLAP-SHELL_Parameters_Gap` | 0.5 / 1 / 2 / 3 / 5 mm | 0 / 0 / 0 |

加宽搜索是适得其反的：更多候选零件必须满足一个局部几何无法满足的条件。

真正覆盖它们的是没有根部几何要求的模式，作为第二遍跑在剩余项上：

| 表示 | 实现数（共 22） | 结果 |
|---|---|---|
| `RBE3-SHELL-RBE3` | **22 / 22** | +174 个壳，蛛网约束的条带 |
| `RBE3-HEXA-RBE3` | 16 / 22 | 43 块实体砖体 |
| `SHELL-RBE3` | 14 / 22 | +122 个壳 |

整个模型上的两遍结果：111 个节点共享四边形焊缝 + 22 条蛛网约束条带，
**0 个没有 FE 的连接**。

### 扫描多个模式是个陷阱

`EraseConnectionFeRep` 会移除它拥有的 FE 实体，却**不**移除模式重建的板壳，
因此在一个会话中运行多个模式会累积，并放大第一个之后的所有增量。
`LASERWELD-SHELL` 在扫描中测得 "+818 shells"，在干净会话中测得 "+90"；唯一
可信的数字是每个全新会话只跑一个模式、并在该次运行内测量。

## 参考模型上的已验证转换

| 步骤 | 结果 |
|---|---|
| 转换前 RBE2 | 2 252，全部 `No.of.Nodes = 2` |
| 跳过的蛛网 | 0 |
| 创建的 CBAR | 2 252（`PBARL ROD`，`DIM1` 4.00） |
| 转换后 RBE2 | 0 |
| 悬空 GRID | 65 446 个中 0 个 |
| 少于两个节点的杆 | 0 |
| 导出的 `PBARL` | `PBARL  5001  1 MSCBML0 ROD   4.00` |
| 壳 | 63 338 不变 |
