# ANSA API 事实 - 于 2026-10 验证，ANSA 23.0.0 / NASTRAN deck

这里的一切都在真实的 ANSA 23.0.0 会话上执行过。标记为**未验证**的条目从未在其他
版本上实际运行过，依赖它们之前必须重新检查。

## 环境

| 项 | 值 |
|---|---|
| 使用的 ANSA 版本 | 23.0.0（编译于 2022 年 7 月） |
| Deck | NASTRAN（`base.CurrentDeck()` 返回 `1`） |
| 内嵌 python | 3.9+ |
| 绑定形式 | C 扩展，**没有 docstring**；`__text_signature__` 永远是 `None` |

既然签名在运行时不可发现，就调用函数并读取 `TypeError` 文本：它会指出缺失的位置
参数。这样逐个迭代比照文档去猜更快。

## 中面

### `base.Skin(...)`

```
base.Skin(apply_thickness, new_pid, offset_type, ok_to_offset, max_thickness,
          delete, entities, similarity, treat_chamfers, new_part, part, property,
          deviation, larger_side, fail_on_all_errors) -> int
```

已验证可用的调用：

```python
base.Skin(apply_thickness=True, new_pid=True, offset_type=2, ok_to_offset=True,
          max_thickness=3.0, delete=False, entities=<part FACE list>)
```

| 观察 | 细节 |
|---|---|
| 返回值 | `1` = 零件被识别为薄实体并完成转换；`0` = **未知**，不是“不薄” |
| `apply_thickness=True` | 把**实测**壁厚写入新的 PSHELL `T` |
| `new_pid=True` | 创建一个名为 `<old name>@SKIN` 的 PSHELL |
| `delete=False` | 保留原始实体面——迭代期间必不可少 |
| 副作用 | **重新给面编号**。不要通过比较面 id 集合的差异来找结果 |

#### `0` 是有歧义的 - 三种不同原因，一个返回值

`max_thickness` 是**硬过滤器，不是钳制（clamp）**。壁厚超过上限会让 Skin 返回
`0`；它绝不会把 `T` 截断到上限。在 class5.stp 上实测：

| 零件 | 真实壁厚 | `max_thickness=3.0` | `max_thickness=6.0` |
|---|---|---|---|
| `JA10-34-881` | 3.5 mm | `0` | `1`, T=3.5 |
| `JA10-34-8N1` | 3.5 mm | `0` | `1`, T=3.5 |

但上限并不是唯一的原因。同一模型上有 13 块大面板在上限为 6、15 **乃至 40 mm** 时
都返回 `0`——所以对它们来说原因是拓扑，而不是厚度。其中两块（`JA10-34-821`，
1514 个面；`JA10-34-8Z1`，702 个面）也没有产生任何 MidSurfAuto 输出，它们确实是
实体。其余 10 块产生了均匀的网格。

实际后果：绝不要用 Skin 的返回值来分支判断“这是不是钣金？”。把每一个 `0` 都喂给
`MidSurfAuto`，让网格及其单元厚度去决定。

反过来，`T` 等于上限**并不**是发生截断的证据：class5.stp 上有四个零件在上限为 3.0
和 6.0 时都返回正好 `T=3.000`，因为它们确实是 3.0 mm。

之后选中中面的正确做法：取本次调用创建的属性，并收集它的面。

```python
before = {p._id for p in base.CollectEntities(deck, None, "__PROPERTIES__")}
base.Skin(...)
new_props = [p for p in base.CollectEntities(deck, None, "__PROPERTIES__")
             if p._id not in before]
mid_faces = base.CollectEntities(deck, new_props[0], "FACE")
```

### `base.MiddleGeometry(faces, thickness_tolerance)` - Casting，仅面

这是 `MidSurfAuto` 的几何那一半，也是当网格必须来自 `mesh.Mesh` 或 Batch Mesh
会话时该用的那个。MidSurfAuto 运行时 ANSA 会打印 `Middle-Casting time : N s`；
这里就是同一个例程去掉了网格划分。

```python
ret = base.MiddleGeometry(faces, 1.0)      # both args positional, no keywords
d   = ret[0] if isinstance(ret, list) else ret
d["faces_success_rate"]        # 100.0
d["perimeters_success_rate"]   # 99.79
d["problematic_faces"]         # [] - inspect this, not only the rate
d["result_faces"]              # the created middle-surface FACEs
```

已在 ANSA 24.1.2 上对七个被 553 零件白车身文件夹中 Skin 拒绝的零件验证：
每一个都是 100% 面成功，每个耗时 1-3 s。创建的实体只有 FACE——`SHELL` 保持为
0——所以结果可以被任何引擎重新划网格。用项目的 5 mm mpar 对这些面跑 `mesh.Mesh`，
产出 96-21 298 个壳，而且 `GetShellThickness` 立刻返回了真实的厚度
（五种规模上分别为 1.02 / 1.37 / 1.52 / 2.91 / 3.42 mm），所以之后不需要再做一遍
厚度处理。PSHELL 的 `T` 仍是默认的 1.0，必须手工写入。

签名探测方法，以便复用：`MiddleGeometry()` -> `missing 'input'`；
`MiddleGeometry(faces)` -> `missing 'thickness_tolerance'`。尽管存在 `input`，
用关键字 `faces=` 会被拒绝，所以两个参数都按位置传。

另外还存在但没有文档也未测试的：`base.FacesMiddleSingle`、
`base.CurvesMiddle`、`base.MidSurfExtrusion`、`base.IsPartForSkin`、
`base.CalculateSimilarityOfCastingParts`。

### `base.MidSurfAuto(faces=..., thick=..., length=..., ...)`

找到的唯一遵从目标单元尺寸的例程。用到的有文档参数：`faces`、`thick`、`length`、
`elem_type`、`part`、`property`、`ret_ents`、`get_result_type`。

```python
r = base.MidSurfAuto(faces=faces, thick=1.8, length=5.0, elem_type=3,
                     part="auto_create", property="auto_create",
                     ret_ents=True, get_result_type=True)
r.type        # [[input_part_id, output_part_id, result_type, solid_pct], ...]
r.ents        # created elements when ret_ents=True
```

| `length` | 得到的等效边长（`sqrt(area/n)`） |
|---|---|
| 10.0 | 9.76 mm |
| 5.0 | 4.91 mm |

观察到的 `result_type`：`"Steady thickness"`。文档列出的其他取值为 `"Ribs"`、
`"Variable thickness"`、`"Solid"`。

**一次调用可以创建多个输出零件，而 `ret.type` 并不会把它们全列出来。**
`ret.type` 只为每个*被报告*的零件保留一行，但它报告的零件集合是不完整的。
在 class5.stp 上实测：

| 运行 | 报告的零件数 | 被报告零件上的壳数 | 模型中实际存在的壳数 |
|---|---|---|---|
| 完整模型，只取 `ret.type[0]` | 30 个输入 | - | 39 个输出零件 |
| drop 策略，遍历每一行 `ret.type` | 71 | 66,084 | 69,352 |

3,268 个壳的缺口，以及三个从未得到实测 `T` 的属性（分别有 7,494 / 1,696 / 1,672
个壳），都是这次调用创建了却从未报告的零件。取 `ret.type[0]` 不够，遍历所有行也
不够。

可靠的手段是**零件集合差分**：

```python
before = {p._id for p in base.CollectEntities(deck, None, "ANSAPART")}
ret = base.MidSurfAuto(...)
created = [p for p in base.CollectEntities(deck, None, "ANSAPART")
           if p._id not in before]
```

度量每一个有壳的已创建零件，并在写出 deck 之前保留一次最终扫尾，处理任何仍未被
认领的东西。通过回读导出的属性来验证结果——状态计数器对文件里实际落地了什么
一无所知。`base.GetEntityCardValues(part, ["PID"])` *是*可信的：在 33 个零件上，
零件的 PID 与它每一个壳上的 PID 都匹配，0 个不匹配。

**`thick` 是检测提示，不是结果。** 证据：在一个真实壁厚为 2.8 mm 的零件上，
`thick=1.0` 仍然得到 2.797-2.800 的 `GetShellThickness` 值。给一个量级差不多的值，
让算法自己去量。

推论，在 class5.stp 上实测：MidSurfAuto 用 `thick=1.0` 在那些真实壁厚为 2.0、2.5
和 3.25 mm *并且*被 Skin 直接拒绝的零件上成功了。所以一个瞎猜的提示就足以找回
Skin 拒绝的零件——它不必接近真实值。

`property="auto_create"` 会建一个 PSHELL，但把 `T` 留在默认的 1.0。实测厚度住在
单元上，不在属性里。

**回读它们：min/max 不是可用的判据。** 在 class5.stp 上实测，同一零件号
`JA10-34-801` 的两个实例（面数、包围盒和面积完全相同）从一个 40 单元的 min/max
窗口得到相反的结果：

| 实例 | 中位数 | 采样区间 | 判定 |
|---|---|---|---|
| 零件 8 | 3.25 | [2.83, 3.25] | 离散度 12.9% → 被拦下 |
| 零件 46 | 3.25 | [3.0, 3.25] | 离散度 7.7% → 已写入 |

相同几何，相同中位数，相反的判定——因为 `shells[::step]` 落在不同的单元上，
而 min/max 由一个单元决定。MidSurfAuto 偶尔也会错配面：`JA10-34-803` 中位数为
3.23 mm，却有一个单元在 **20.137 mm**，min/max 让那一个单元给整个零件判了死刑。
在几百个单元上使用 p2/p98，并单独报告原始极值。

### `base.GetShellThickness(deck, shell)`

签名陷阱：第二个参数必须是 **Entity**，而不是 id。

```python
base.GetShellThickness(deck, shell_entity)   # correct, returns float
base.GetShellThickness(deck, shell._id)      # TypeError: argument 2 must be ansa.base.Entity
base.GetShellThickness(shell._id)            # TypeError: missing required argument 'shell'
```

这是 `MidSurfAuto` 产生的逐单元厚度，也是要写进 PSHELL 的值。

### `mesh.CalculateThickness(middle_entities, skin_entities, ...)`

Batch Mesh 的 “Calculate Thickness” 步骤，可作为独立调用使用。需要中面实体
**以及**原始的蒙皮（skin）面。完整参数列表**未验证**——在识别出两个必需的位置
参数之后就停止了探测。

### `base.CreatePropertiesFromShellsThickness(shells, thickness_step)`

按厚度把壳分组到 PSHELL。已验证：在一个 1232 单元的零件上 `thickness_step=0.01`
产生两个属性——1230 个单元为 `T=2.8`，2 个单元为 `T=2.73`。那 2 个是圆角单元，
量得的壁面距离更短，并不是真的第二种厚度。在等厚冲压件上这会产生虚假拆分；
只对真正变厚度的零件使用它。

相关的还有：`mesh.GetGridsThickness(grids)` / `mesh.SetGridsThickness`、
`base.GetPlanarGMatrixAndThickness`、`base.ApplyThicknessToLaminateElements`。

## 单元尺寸 - 负面结果

以下全部在 `mesh.BatchGenerator()` 上试过，都**没有**用。不要再在它们身上花时间。

| 尝试 | 结果 |
|---|---|
| `mesh.SaveMeshParams(f)` -> edit `target_element_length = 10.` -> `mesh.ReadMeshParams(f)` | `ReadMeshParams` 返回 `1`，网格未变（4.85 mm，5420 mm2 的面上 230 个单元） |
| `mesh.SetMeshParamTargetLength(5.0)` | `TypeError: argument 1 must be str, not float` |
| `mesh.SetMeshParamTargetLength('target_element_length', 5.0)` | `Invalid label given` |
| 标签 `''`、`'default'`、`'Target length'`、`'target length'`、`'Target Length'`、`'shell'`、`'surface'`、`'batch'`、`'general'`、`'General'` | 全部 `Invalid label given` |
| `mesh.BatchGenerator(faces)` | 可用，但永远按会话自身的默认目标尺寸 |

结论：`BatchGenerator` 适合“按会话默认值随便划一下”，对指定尺寸毫无用处。
请用 `MidSurfAuto(length=...)`。

## 零件分类

### `base.IsPartForSkin(part, thickness_tolerance) -> bool`

存在，但**两个方向都会错**，而且对容差并不单调。

| 零件 | 0.1 | 0.3 | 1.0 | 3.0 | 实际情况 |
|---|---|---|---|---|---|
| `JA10-34-8H1` | True | False | False | False | MidSurfAuto：5696 个壳，T=2.5 均匀 |
| `JA10-34-8G1` | False | False | True | True | MidSurfAuto：5870 个壳，T=2.5 均匀 |
| `JA10-34-8P8`（6 面块） | True | True | True | True | 实心块，不可能有中面 |

把 `MidSurfAuto` 的输出当作权威，这个函数只当作弱提示。

### `base.GetPartDepth(part)`

返回 `{"depth": int, "parent_part": Entity}`——是装配层级的深度，不是厚度。
看名字很容易误读。

### 几何测量

```python
base.BoundBox(entities) -> [xmin, ymin, zmin, xmax, ymax, zmax]
base.GetFaceArea(face) -> float          # mm2
base.CalcShellArea(shell) -> float       # mm2
```

对于建模为闭合薄实体的平板件，包围盒的最小维度是壁厚的一个很好的初步估计；对曲面
零件它毫无意义，因为厚度不沿坐标轴对齐。

## Checks 模块

`base.checks` 恰好暴露四个子模块：`general`、`geometry`、`mesh`、`penetration`。
**没有** `base.checks.shell`。

```python
chk = base.checks.mesh.MeshQuality()
chk.execute()
```

`execute()` 正常返回只意味着检查跑过了。把数值结果读回来是**未验证**的；该对象
暴露 `parameters`、`quality_criteria`、`read_f11_values`。

## 视图与截图

```python
base.ZoomAll()                 # fit everything
base.ZoomInEnt(entities)       # zoom onto a selection
base.SetViewAngles(...)        # exists, argument shape unverified
utils.SnapShot(path, "png")    # returns 0 on success
```

`utils.SnapShot` 写出当前图形窗口。在一次测试中，之后旋转视图并没有改变后续的
快照——如果需要第二个角度，请重新验证。

## 求解器与文件

```python
base.SaveAs(path)                       # returns 0 on success
base.OutputNastran(filename=path)       # returns 1 on success
base.OutputAbaqus(filename=path)        # returns 1 on success
```

返回码是整数，不是布尔值。请从磁盘上的文件大小确认成功。

`base.Open(path)` 在文件缺失时**不会抛异常**。它把 `File does not exist !` 写进
ANSA 日志然后返回，给会话留下一个空的 `Untitled` 零件。之后一切下游行为都正常，
运行报告 “no thin-walled part found”，于是一个被改名的文件夹看起来跟一个
`max_thickness` 设得太低的模型一模一样。总是先对路径做 `os.path.isfile()`，
并在加载后验证 `len(CollectEntities(deck, None, "FACE"))`。

Abaqus 写出器从属性名派生 `ELSET` 名。一个名为 `Default PSHELL Property` 的属性
会变成 `ELSET=P74072;Default PSHELL Property, ...`，这无法解析。先把属性重命名为
紧凑的标识符；名字里的 `.` 会被导出器改写为 `X`。注意导出器仍然会输出零件 id
和属性名并用 `;` 连接（`P161;SHELL_T1`），所以 ELSET 名里的分号会在重命名后幸存
——它来自 ANSA，不是来自你的属性名。

## 各 deck 的实体类型命名

类型字符串是当前 deck 的卡片名，写错名字会返回空列表而不是报错。

| 概念 | NASTRAN | 备注 |
|---|---|---|
| 节点 | `GRID` | `NODE` 静默返回 0 |
| 壳 | `SHELL` | |
| 属性 | `PSHELL` | |
| 材料 | `MAT1` | |
| 伪类型 | `__PROPERTIES__`, `__MATERIALS__` | 跨 deck 通用 |

## 杂务

```python
session.New("discard")     # clear the database without saving
base.DeleteEntity([ents])  # accepts a list
base.GetEntity(deck, "ANSAPART", part_id)
base.CollectEntities(deck, container_entity, "FACE")   # container filters scope
```

## 网格引擎（已在 ANSA 24.1.2、NASTRAN deck 上验证）

### `mesh.Mesh` == Shell Mesh > Mesh

```python
mesh.ReadMeshParams(mpar)          # -> 1
mesh.ReadQualityCriteria(qual)     # -> 1
base.SetANSAdefaultsValues({"mesh_change_option": "macro perimeters"})
mesh.Mesh(faces)                   # takes FACE or SHELL entities, or "visible"
```

`mesh_change_option` 接受 `"macro perimeters"`（默认；周界可被连接/释放，且所有
特征处理都会生效，包括圆角锐化这类会改变几何的处理）、`"perimeter grids"` 和
`"mesh"`（周界不动，不做特征处理）。它是一个 ANSA 默认值——**不**存储在 `.ansa`
里，所以每次运行都必须设置。

### Batch Mesh 会话

```python
ses  = batchmesh.GetNewSession("BM")
batchmesh.ReadSessionMeshParams(ses, mpar)        # -> 1
batchmesh.ReadSessionQualityCriteria(ses, qual)   # -> 1
scen = batchmesh.GetNewMeshingScenario("SC", "PARTS")
batchmesh.AddPartToMeshingScenario(parts, scen)   # parts that own FACEs
batchmesh.AddSessionToMeshingScenario([ses], scen)
batchmesh.RunMeshingScenario(scen, time_limit=20) # 1 = ran, 2 = did not run
```

- `GetSessionMeshParamsName([ses])` / `GetSessionQualityCriteriaName([ses])`
  即使在成功读取之后也返回 `""`。作为证据毫无用处。
- 一个只拥有壳而没有 FACE 的零件产出 0 个单元：会话应用
  `existing_mesh_treatment = Erase`，并且没有宏可以重新划网格。
- Batch Mesh Manager **不**抽取中面（已在
  `docs/assets/best_practices/Batch_Mesh_Manager.pdf` 中确认）。先用
  Skin/MidSurfAuto。

### mpar 真的到达网格器了吗？

仅靠往返读写不够——`SaveMeshParams` 反映的是当前激活的参数集，它可能本来就等于
文件内容。决定性的探测是：在副本里改一个值，看网格是否跟着变：

| 加载的文件 | edge p50 | 单元数（12 面面板） |
|---|---|---|
| 用户 mpar，目标 5 | 4.777 mm | 218 |
| 同一文件把目标改为 8 | 6.711 mm | 134 |
| 根本不加载 mpar | 4.777 mm | 218 |

第三行不是失败：用户文件与出厂默认只有三行不同（`target_element_length` 5、
`joined_perimeters` Reset 对 Keep、`maximum_aspect_ratio` 5 对 2），所以它划出来
的结果跟默认一样。下结论之前，先把用户文件与全新会话的 `mesh.SaveMeshParams()`
做一次 diff。

### 在 `base.SaveAs` 之后回读结果

`CollectEntities(deck, property, "SHELL")` 和 `CollectEntities(deck, part, "SHELL")`
在重新打开的 `.ansa` 上返回 0，尽管单元确实存在。请用单元卡片：

```python
pid = int(base.GetEntityCardValues(deck, shell, ["PID"]).get("PID"))
```

不知道这一点，验证脚本会在一个完全正常的文件上报告 “no properties, no
thickness”。

### 几何修复之后的 `base.Skin`

两个面数分别为 417 和 442 的 CATPart，在 `max_thickness` 直到 40 mm 的每个取值下
`Skin` 都返回 0，而在下面这步之后产出了 135 和 147 个中面面片，厚度正确
（1.709 mm）：

```python
base.CheckAndFixGeometry(input=part,
                         options=["CRACKS", "SINGLE CONS", "OVERLAPS", "NEEDLE FACES"],
                         fix_options=[1, 1, 1, 1],
                         return_one_matrix_for_every_error=False,
                         remaining_errors=True)
```

- 要在 Skin **之前**运行它，且之后不要跟 `base.RebuildTopology`——那会把 B####
  打回 0。在 `CheckAndFixGeometry` 成功的场合单独用 `RebuildTopology` 也失败。
- 当没有任何报告时它返回 `None`；拓扑仍然被规范化了。
- `Skin(apply_thickness=True, new_pid=True, new_part=True)` 把中面放进它自己的
  零件，其 PSHELL 带有实测的 `T`；随后对这些面划的网格会继承该属性，所以不需要
  额外的厚度写入——但要检查没有已划网格的 PSHELL 还停在占位的 1.0 mm。

### 决定数字的是运行顺序，不是引擎

一个零件（B####），一个 Skin 结果，一个会话，相同的参数文件——只有网格调用的
顺序变了：

| 步骤 | 单元数 | 最大长宽比 |
|---|---|---|
| `mesh.Mesh`，第一遍 | 204 | 2.864 |
| 删除网格后的第二遍 `mesh.Mesh` | 218 | 2.345 |
| Batch Mesh，第三遍 | 208 | 2.861 |

第二遍不是“更好的引擎”——它从第一遍已经重写过的周界节点分布出发
（`change_option = macro perimeters` 允许连接/释放周界）。后果：

- 在同一张面上比较两个引擎，只有在全新 Skin 的**第一遍**上才有意义；重新划网格
  永远测到的是第二遍。
- 重新打开保存的 `.ansa` 再划网格也是第二遍，这就是它给出与原始运行不同
  （通常更好看）数字的原因。
- 报告数字来自哪一遍，否则读者会把它归因于引擎。


### `OutputNastran` 会静默丢掉 MAT1，除非 DEFINED=YES

CATPart 导入会带来一个名为 “Default MAT1 Material” 的占位 `MAT1`，其
`DEFINED = NO`。然后 `base.OutputNastran()` 写出 `PSHELL ... MID1=1` 却**没有
`MAT1` 卡片**，并且返回 1，所以这个失败在求解器运行之前不可见。

| 尝试 | deck 里的 MAT1 |
|---|---|
| 直接 `OutputNastran(filename=...)` | 无 |
| 先 `base.All()` 再导出 | 无 |
| `OutputNastran(..., mode="all")` | 无（只会加上空的原点 PSHELL） |
| 新建一个 MAT1，把 `PSHELL.MID1` 指向它 | 无——新实体同样是 `DEFINED=NO` |
| 先 `SetEntityCardValues(deck, mat1, {"DEFINED": "YES"})` 再导出 | **有** |

正确顺序：翻转 `DEFINED`，`base.SaveAs` 保存数据库使两者一致，然后
`OutputNastran`。用 `grep '^MAT1'` 验证，期望看到
`MAT1           1 210000.             0.3  7.85-9`。

### `base.Skin` 返回值：三个桶（ANSA 24.1.2）

```python
ret = base.Skin(apply_thickness=True, new_pid=True, offset_type=2, ok_to_offset=True,
                max_thickness=6.0, delete=False, entities=faces,
                treat_chamfers=True, new_part=True, fail_on_all_errors=False)
# ret == {"skinned": [...], "check": [...], "failed": [...]}
```

- `skinned` 和 `check` 都包含创建出来的中面 FACE（`len(g["skin"])`）。
  `check` = 已建好但被标记待复核；仍然可以划网格。
- `failed` 条目持有源面，没有任何蒙皮。
- 每次调用都会为每个组创建一个新的 ANSAPART，**无论落在哪个桶**，所以重试会留下
  上一次尝试的零件，除非把它们删掉。在 `B####_A##########` 上验证过：三次尝试
  留下了三个各有 58 个面的零件。

### `DetectSolidDescription(estimate_thickness=True)` 哨兵值

返回 `[{thickness: area_fraction}]`。在开口体 / 混合壁面上它会回答 `{-1.0: 0.0}`
或 `{-1.0: 1.0}`。`-1` 意味着*估计失败*；绝不能拿它去和厚度限值比较。在
`B####_A##########`（15.8 MB）上见过这种情况，它后来其实以 1.062 mm 成功完成了
Skin。

### 同时运行多个 ANSA 实例

三个 `ansa64.bat -nogui -nolauncher -exec load_script:` 进程在不重叠的文件列表上
运行，没有许可问题：每个约 0.4 GB RSS，16 核。worker 必须共享同一张由完整、
按名称排序的文件列表算出的词干映射，各自写独立的 `_progress_w<n>.jsonl`，并跳过
共享的汇总 CSV（`write_summary=False`）——并发重写同一个 CSV 会互相踩坏。

### 几何检查：`checks.general.Geometry()` 对比已废弃的 `CheckAndFixGeometry`

`base.CheckAndFixGeometry` 自 **v24.0.0** 起已废弃（“new features are not
supported”）。在 24.1.2 上验证：

| | `CheckAndFixGeometry(options=[...])` | `base.checks.general.Geometry()` |
|---|---|---|
| Problematic Surfaces | 不支持 | `problematic_surfs = 1` |
| Needle Areas | 不支持 | `needle_areas = 1` |
| Unchecked Faces / Collapsed Cons / Triple Cons | 支持，需显式开启 | 默认开启 |
| Needle Faces / Overlap Faces / Cracks | 支持，需显式开启 | 默认开启 |
| Single Cons / Sharp Edges | 支持，需显式开启 | 默认关闭 |
| 返回值 | `None` / matrix | `list[CheckReport]` |

`Geometry()` 的默认值正是 ANSA **Checks > Geometry** 面板出厂的设置，所以这才是
与 GUI 一致的 API。

```python
obj = base.checks.general.Geometry()          # attributes are writable, e.g.
obj.single_cons = 1                           # turn an extra check back on
for _ in range(3):
    reports = obj.execute()
    if not reports:
        break
    before = len(base.CollectEntities(deck, None, "FACE"))
    for r in reports:
        r.try_fix()
    base.RedrawAll()
    if len(base.CollectEntities(deck, None, "FACE")) == before:
        break
```

- `try_fix()` 在成功时和空操作时都返回 `None`。可观察的信号是 FACE 数量
  （`O###`：第一轮 158 -> 157）或者重跑 `execute()` 仍然返回报告。
- 对 101 个 Skin 已经拒绝的零件的效果：2 个被找回
  （`B####_A##########` -> 5 338 个单元，`B####_A##########` -> 4 391），
  99 个仍然失败。另外 5 个看起来像钣金的（均匀 1.0-1.8 mm，面积占比 85-98 %），
  即使 16 种 `Skin` 参数组合加上这次修复也没有产出任何东西，所以无论厚度估计
  怎么说，那些体都不是闭合的薄壁实体。

## `base.MidSurfExtrusion` - 走到了形状检查，然后拒绝

```python
ret = base.MidSurfExtrusion(min_thick=1.0, max_thick=6.0, length=4,
                            elem_type="Mixed", constant_profile_ratio=0,
                            faces=faces, ret_ents=False,
                            property="use_current", part="use_current")
```

文档字符串说 **“成功返回 0，失败返回 1。”** 然而在走到 Casting 第二遍的 20 个
零件上，每次调用都返回 **3**，耗时 **0.1 s**，什么也没创建。扫过以下组合——
全部都是 3 / 0.1 s / 0 个壳：

| 变动项 | 试过的取值 |
|---|---|
| `part` / `property` | `use_existing`、`use_current`、`auto_create`、`id=1`、省略 |
| `min_thick` / `max_thick` | 1.3/1.7（直方图范围），1.0/6.0（宽范围） |
| `constant_profile_ratio` | 0（关闭检查）、0.5、0.8 |
| `faces` | 显式列表、省略（可见面） |
| 调用风格 | 关键字、位置、官方文档示例原样照抄 |

3 不在文档所说的 0/1 对里，而且 0.1 s 对任何几何工作来说都太快了，所以这读起来
像是一道**前端形状门禁**——“这不是拉伸型材”——而不是调用坏了。没有靠传不同参数
能修的东西。

那道检查在这里还是多余的：`constant_profile_ratio` 描述的是同一个属性（1.0 =
纯拉伸，<1.0 = 之后被冲压或弯折过），所以两道门禁都同意这些零件不是拉伸件。

**为什么 Casting 第二遍清单里一个拉伸件都没有。** `Extrusion` 和 `Skin` 立足于
同一个前提——截面恒定、壁面平行。真正的拉伸型材恰恰就是 `Skin` 第一遍能处理的
东西，所以它永远不会落进救援清单。这里的 20 个零件是多层盒体和焊接总成；
低长宽比（6-14）和厚度直方图（97% 的面积集中在一种厚度上）都与这一点吻合，
而且它们没有一个是等截面棱柱。

**不要用“沿长轴的节点数变异系数（CV）”测试去找拉伸件。** 它会给一个均匀间距的
多层面板打出低至 0.010 的分数，和真正的型材一样，因为均匀分布的单元并不能说明
截面是否恒定。如果这个问题重要，请用 `constant_profile_ratio`。

`base.MidSurfAuto`（`casting_midsurf.py --casting autosurf`）仍然是这些零件的
路径：一个连通面片，每个约 70 s。
