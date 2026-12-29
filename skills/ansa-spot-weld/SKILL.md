---
name: ansa-spot-weld
description: 在 ANSA 中由焊核几何与独立划分网格的板件构建焊点，采用 ACM（六面体砖单元 + RBE3 蛛网）并按每个焊点记录层数。读取连接库（每个焊核一个 CAD 体），测量每个焊核实际穿过的板件数，每个焊点只附着恰好这么多零件，实现 ACM 表示，并报告所有不得不回退到 RBE2 的焊点。适用于以下请求：“焊点用 ACM 建出来”、“焊点六面体加 RBE3”、“两层焊/三层焊/四层焊”、“按焊点信息生成焊点连接”、“spot weld as ACM”、“3T / 4T spot welds”、“nugget + RBE3”、“把焊球连到钣金上”，或任意 BIW 壳网格模型需要在不共享节点的情况下把焊点做到求解器可用之时。也适用于焊点出错的情形：三层层叠只连接了两块板，或焊缝根本没有任何单元。
agent_created: true
---

# ANSA 中以 ACM（六面体 + RBE3）构建焊点

把一份连接库加上一个存放独立划分网格板件的文件夹，变成求解器可用的焊点：每个焊核一个连接，**每个板件间隙一个六面体单元**，每块板件一个 RBE3 蛛网，且每个焊点具有精确的零件数。

## 结果必须包含的内容

- **每个焊核一个 `SpotweldPoint_Type` 连接**，位于焊核中心，卡片上带焊核直径（`D`）——**默认 6 mm**，因为 CAD 体是 8×8×8 mm 的建模块，而不是工程师指定的焊缝
- **被连接所指名的零件数恰好等于焊缝实际穿过的板件数**——2T 为 2 个，3T 为 3 个，4T 为 4 个。不是“至少两个”
- **每个板件间隙一个 `CHEXA`**：2T 焊点有 1 个砖单元，3T 有 2 个，4T 有 3 个
- **每种层数一个属性、一个零件**——`SPOT_WELD_2T`、`SPOT_WELD_3T`、`SPOT_WELD_4T`，各自带独立的 `PSOLID`（全部指向钢材）和独立的 `ANSAPART`，这样一类接头才能被单独审计、关闭或重新划分网格。不得不回退到 RBE2 的焊点归入**同样的**层数组：它们只是一种表示，而不是另一种接头
- **每块板件上都有一个 RBE3 蛛网**，使砖单元被绑定到板件网格上，而不是悬空
- **导出的 deck 中存在 `PSOLID` 材料且为钢材**——ANSA 在实现（realise）时会创建焊缝材料，但导出时又把它漏掉；通过 API 创建的材料也会被同样丢弃，所以要在导出之后对 deck 打补丁
- **没有不被任何单元使用的节点（grid）**——悬空节点是奇异自由度
- **每个焊点都有交代**：要么是 ACM，要么是明确标注的 RBE2 回退，要么作为不可连接项列出并给出它实际得到的板件数
- **deck 旁边有一份连接 sidecar**（`<deck>.connections.csv`）：每个连接一行，记录它产生的单元 id。没有它，deck 就无法追溯：分组会把单元移入 `SPOT_WELD_<n>T`，移动之后 `GetFirstFeRep(connection)` 返回 **None**，并且再也没有任何零件携带该连接 id（已在 4 734 个焊点的运行中验证）

一个什么都没实现的焊点不是焊点。`RealizeConnections` 只返回一个数字，并不会告诉你它跳过了哪个连接——要回读它。

## 何时使用

适用于板件**独立**划分网格（不共享节点）的壳模型，且其接头以焊核体的形式存在于 CAD 连接库中。焊核可能是立方体、圆柱或球体；关键在于它们是位于焊点位置的封闭体。

不适用：焊缝与焊道（使用 `ansa-seam-weld`）、胶粘（`AdhesiveLine_Type`）、螺栓（`ansa-bolt-connection`），或板件已经共享节点的模型。

## 层数——唯一决定这项工作的一件事

**层数是板件的属性，而不是焊核的属性。** 在 BIW 参考库中，每个焊点都是单个 8×8×8 mm 立方体，最近的焊核中心相距 15 mm，所以 3T 焊点*并非*三个堆叠的几何体。CAD 中没有任何信息编码了板叠。

因此需要两种测量，且只有第二种是权威的：

| 来源 | 做法 | 可信度 |
|---|---|---|
| `spot_audit.py` | 球半径 `radius` 内有节点的板件 | 仅作预筛，**会多计** |
| ANSA，本技能 | `AutoSetConnectivityInConnections` 沿焊点轴线投影，降序 `find_exactly` | 权威 |

球体会多计，因为它没有方向性：平面内相距 6 mm 的加强件并不是第三块板。在参考样本上实测：球内有 11 个焊点读出 4 块板，而 ANSA 找到 3 块。

因此构建时从 `n_max` 到 2 **降序**尝试 `find_exactly`：

```
n=5  "Less than 5 parts found"  -> carry to the next round
n=4  "Less than 4 parts found"  -> carry
n=3  attached                    -> this spot is 3T, stop
```

降序排列让多计问题能自我纠正：真正的 4 板焊点在 5 处失败、在 4 处附着，因此绝不会被强行塞进 3T 组。`find_exactly=0` **并不**表示“任意数量”——每个连接都会保持为空（已验证）。

审计数字仍有两项用途：跳过模型中完全没有板件的焊点，以及把 `ansa_n < audit_n` 标记为*可疑*——存在超出搜索距离的中间板件。只有这些（且仅有这些）焊点会进入 `retry_distance` 这一轮重试。

## 拓扑

```
plate A node ──RBE3 spider──┐
                            ├── CHEXA (one per gap) ── RBE3 spider ── plate B node
plate A node ──RBE3 spider──┘         (2T: one brick, 3T: two, 4T: three)
```

砖单元的节点是新建的；板件保留各自的网格。这正是 ACM 相对于共享节点的全部意义。

## 工作流

对于包含多个参考族的 BIW，使用 `../ansa-biw-preprocess/SKILL.md` 建立几何身份与连接台账。`spot_extract.py` 会报告每个文件中被过滤的组与无面的组，以及实测到的几何体；在解读接头数量之前，先把它们与原始库对账。小的几何体仅仅是焊点候选。当其提取 JSON 混合了焊缝与胶粘参考时，使用 `spot_audit.py --tag WELD`，并在构建前审查几何。

```
scripts/spot_extract.py   connection library -> JSON,  INSIDE ANSA
scripts/spot_audit.py     plates per spot,          offline, no license
scripts/spot_build.py     attach + ACM + export,    INSIDE ANSA
scripts/spot_verify.py    deck gates,               offline
```

### 0. 解析连接库

```python
PARAMS = {"folder": r"<case>/refs",
          "pattern": r"R\d+_.*_WELD\.CATPart",   # optional file filter
          "out_json": r"<case>/_connections.json"}
exec(open(r"<skill>/scripts/spot_extract.py", encoding="utf-8").read(), globals())
RESULT
```

导入时一个 CAD 体变成一个 PSHELL 组，因此几何体列表是 `CollectEntities(deck, None, "PSHELL")`——**而不是**零件列表，后者会把整个 CATPart 合并成一个 `ANSAPART`。每个几何体记录中心、包围盒尺寸、直径、面积、面数、源文件与标签（WELD / ADHESIVE / FOAM）。`shape` 把 `spot`（等轴，≤ `spot_max_dim`）与 `strip`（细长）区分开，这样在开始任何焊接之前就能对混合库排序。

`base.Open` 会替换数据库：每个文件被打开、测量、然后丢弃。只有 JSON 留存下来。当文件夹中同时存放目标零件时务必给出 `pattern`——没有它，这次运行会测量全部 554 个文件，而不是 13 个参考文件。

### 1. 对照 deck 做审计（离线，数秒）

```bash
python scripts/spot_audit.py --conn _connections.json --nas-dir 07_网格 \
    --radius 6 --out _spot_audit.json
```

每个焊点输出：半径内有节点的板件、每块板件上最近的节点，以及判定（`weldable` / `self` / `floating`）。在 r = 6 mm 的 BIW 运行中：5 802 个焊点，4 623 个可焊（79.7 %），按板件数分布为 `{2: 2588, 3: 1812, 4: 315, 5: 18}`。在 r = 3 mm 时 3T 总体从 1 812 骤降到 846——3T 板叠的中间板件通常距焊核中心 3–5 mm，所以 3 mm 的球看不到它。半径只是预筛，永远不是判定。

`--radius` 太小会少计，太大会把平面内的相邻件抓进来。在新模型上先把 3 / 6 / 8 扫一遍、读表，再确定取值。

### 2. 构建

```python
PARAMS = {
    "nas_dir":    r"<case>/mesh",
    "spots_json": r"<case>/_spot_audit.json",
    "probe_xml":  r"<case>/_conns.xml",
    "rep":        "RBE3-HEXA-RBE3",
    "fallback_rep": "RBE2",
    "distance": 5.0, "retry_distance": 8.0, "n_max": 5,
    "export_nas": r"<case>/spot_ACM.nas",
    "out_json":   r"<case>/_spot_build.json",
}
exec(open(r"<skill>/scripts/spot_build.py", encoding="utf-8").read(), globals())
RESULT
```

`parts` 把运行限制在某个子集（用于初看）；全模型则省略它。`limit` 限制焊点数量。`settings` 通过 `connections.SetDefault` 传递额外的 pattern 默认值。`conn_map` 覆盖连接 sidecar 的写出位置（`False` 表示跳过）；默认写在 `export_nas` 旁边。

### 3. 校验 deck

```bash
python scripts/spot_verify.py spot_ACM.nas --out _verify.json \
    --map spot_ACM.connections.csv
```

阻塞性门禁：`PSOLID` → `MAT1` 闭环、至少一个体单元、每个体单元的节点互不相同、无自由节点、（严格模式）至少一个蛛网；带 `--map` 时，sidecar 必须与 deck 精确对应：没有不属于任何连接的单元、没有过期的 id、没有 id 被声明两次。

`CPENTA` 也计为体单元。ANSA 会把两个面重合的砖写成 6 节点楔形体，因此砖单元数是 `CHEXA + CPENTA`；只读 `CHEXA` 会低报接头数。

## 参数

| 键 | 默认值 | 含义 |
|---|---|---|
| `folder` / `pattern` / `out_json` | — / `""` / — | 库文件夹、可选的文件名正则、JSON 输出 |
| `spot_max_dim` | 15.0 | 最大尺寸不超过该值的几何体视为焊点 |
| `radius`（审计） | 4.0 | 预筛用的球半径；整车尺度取 5–6 |
| `nas_dir` / `spots_json` / `probe_xml` | — | deck、审计 JSON、XML 暂存路径 |
| `parts` / `limit` | all / 0 | 按零件代码取子集，限制焊点数量 |
| `rep` | `"RBE3-HEXA-RBE3"` | ACM 表示；`"SOLID-NUGGET"` 在 24.1.2 上是别名 |
| `fallback_rep` | `"RBE2"` | 对 ACM pattern 拒绝的焊点所用的第二遍回退；`""` 禁用 |
| `distance` | 5.0 | 附着搜索距离，mm |
| `retry_distance` | 8.0 | 对 `ansa_n < audit_n` 可疑项的第二次机会；0 禁用 |
| `n_max` | 5 | 降序扫描中尝试的最高层数 |
| `diameters.default` | **6.0** | 写入每个焊点的焊核直径（`D`） |
| `use_measured_diameter` | False | True = 改用 CAD 体尺寸（8 mm 块） |
| `settings` | `{}` | 额外的 `connections.SetDefault` 键值对 |
| `group_parts` | True | 每种层数一个 `PSOLID` + 一个 `ANSAPART` |
| `group_prefix` | `"SPOT_WELD"` | 名称前缀：`SPOT_WELD_2T`、`SPOT_WELD_3T`、…… |
| `weld_material` | `{"name": "steel", "E": 210000, "NU": 0.3, "RHO": 7.85e-9}` | 赋给每个焊缝 `PSOLID` 的材料；该卡片在模型中创建，**也**补丁写入 deck |
| `conn_map` | 与 `export_nas` 同目录 | 连接 sidecar 路径；`False` 跳过 |
| `export_nas` / `save_ansa` | — | 输出 |

## 决定焊点成败的规则

1. **按层数组分别附着，而不是整个模型只附着一次。** `find_exactly` 对一次调用而言是单个数字；把 3T 焊点按 2 要求，只会附着两块板，中间那块板于是就什么也没焊上。
2. **从 XML 读取零件数，而不是从返回值读取。** `AutoSetConnectivityInConnections` 返回 `None`；XML 中的 `<connection_group><connected_to><pid>` 才是每个焊点唯一的答案。
3. **用 `SetDefault` 设置表示，而不是用参数字典。** 见陷阱。
4. **每个会话只用一种表示。** `EraseConnectionFeRep` 不会撤销局部重划网格，因此在同一会话中测第二种 pattern 时，报告的是整个会话的数字，而不是该 pattern 的数字。
5. **导出后为焊缝材料打补丁。** ANSA 写出了 `PSOLID`，却没有写出它的 `MAT1`。
6. **不要只信成功计数。** 在样本上 `RealizeConnections` 返回 223 个中的 209 个，而 deck 只显示真正存在的砖单元——两个数字都需要。

## 耗费数小时的陷阱（已在 24.1.2 上验证）

| 陷阱 | 事实 |
|---|---|
| `RealizeConnections(conns, {"SpotweldPoint_Type": X})` 中的 FE 名称对焊点**会被忽略** | `"ZZZ_NONSENSE"` 返回的结果与 `"RBE3-HEXA-RBE3"` 相同：同为 209 个已实现、2 152 个 RBE3 与 329 个 CHEXA。真正起作用的开关是 `connections.SetDefault(("SpotweldPoint_Type", rep))`，会话级全局且具有粘性。 |
| `find_exactly=0` 不是“任意数量” | 每个连接都保持为空；降序扫描是读出计数的唯一方法。 |
| `SOLID-NUGGET` 与 `RBE3-HEXA-RBE3` 在这里是同一回事 | 相同焊点上的单元计数完全一致。`SOLID-NUGGET` 的旋钮（`NumberOfHexas`、HAZ、`NumOfSupportLayers`）在默认值下没有任何改变；砖单元数跟随的是板件间隙，而不是旋钮。 |
| 焊缝材料被创建但不被导出 | 样本中 `PSOLID 9/10/11` 对照的是 `MAT1 1..8`——悬空的 MID，求解器绝不会原谅。`patch_weld_materials()` 以**钢材**（E 210000，ν 0.3，ρ 7.85e-9）追加，而不是沿用模型里原来有什么。 |
| `CreateEntity(deck, "MAT1")` 可用，但导出不了 | 探针：id 3 已创建、数值回读正确、导出的 deck 仍然只含 `MAT1 1..2`。只有 deck 级补丁才能存活。 |
| 材料字段的标签名随版本而异 | 在 24.1.2 上 `{"MID": id}` 被接受且可回读；`_assign_material()` 依次尝试 `MID` / `Material` / `MAT`，并验证回读结果，而不是相信调用本身。 |
| `Height` / `SpecifyHeight` 无法挽救被拒绝的连接 | 设置 `Height=1.0` + `SpecifyHeight=true` 后仍是 223 个中的 209 个。这 14 个拒绝是几何原因，而非厚度退化；由 RBE2 回退覆盖。 |
| 对导入的 deck，`CollectEntities(deck, part, "PSHELL")` 返回 0 | 属性挂在壳单元上；读取每个零件中一个壳单元的 PID 来建立 pid→part 映射。 |
| 球半径不是层数 | 在 r = 6 mm 时 11 个焊点读出 4 块板，而 ANSA 找到 3 块。两个数字都要报告，而不是悄悄选一个。 |
| 装配 N 个 deck 可能多出一个 `ANSAPART` | 8 个 deck 产生了 9 个零件（一个空的导入容器）。按 deck 统计零件，而不是按零件列表。 |
| ACA pattern 会做局部重划网格 | RBE2 回退让样本增加了 15 个壳单元；仅 ACM 增加 0 个。这不是缺陷，但要说明是哪一遍造成的。 |
| 分组之后连接会忘记自己的 FE | 单元一旦被移入 `SPOT_WELD_<n>T`，`GetFirstFeRep(conn)` 就返回 `None`，并且没有任何零件携带该连接 id。要在移动单元**的同时**捕获单元 id——sidecar 正是为此存在的 |
| `CollectEntities(deck, None, "CNCTN_PSW")` 返回 0 | ANSA 把每个已实现的焊点存放在它自己的容器零件 `CNCTN_PSW` 中，其 **id 等于连接 id**，但该类型无法按名称收集，且 `GetEntity(deck, "CNCTN_PSW", id)` 返回 `None`。改为遍历 `GetEntityPart(element)`。 |
| `SetEntityCardValues(solid, {"PID": id})` 返回 **0** | 这里的 0 是成功码；要靠回读来证实。用 `GetEntityCardValues(..., ["PID"])` 验证。 |
| CAD 块尺寸不是焊核直径 | 库中存的是 8×8×8 mm 的体；因为“几何就是这么写的”而写入 `D = 8`，会建出比设计宽 33 % 的焊点。默认值为 6 mm，且每个焊点都会记录 `D`。 |
| 参考库比模型大 | 5 802 个焊点中有 526 个在 6 mm 内完全没有板件；它们的配对件根本不在那 540 个零件的集合里。这不是焊接失败。 |

## 失败分类

| 症状 | 实质 | 处理方式 |
|---|---|---|
| `radius` 内没有板件 | 配对零件不在模型中，或焊核属于另一个总成 | 上报，不要盲目扩大半径 |
| 恰好一块板件 | 自焊或缺少配对件 | 记为 `self` 上报 |
| `ansa_n < audit_n` | 中间板件超出 `distance` | 跑一遍 `retry_distance`，然后报告剩余项 |
| 已附着，但实现被拒绝 | ACM pattern 无法构建该接头（此处 223 个中有 14 个） | RBE2 回退，列出这些 id |
| `PSOLID` 的 MID 没有对应的 `MAT1` | 导出时遗漏了焊缝材料 | `patch_weld_materials()` |

## 验证

构建前先调用 `ansa_snapshot("pre_spot")`；构建后 `ansa_diff("pre_spot")` 会显示新增的单元，以及被回退路径重新划分的任何壳单元。`ansa_verify("counts,native")` 一次调用即可回答结构门禁，并同时运行 ANSA 自身的连接检查（代码 `E3881` 总厚度，`E3877` 外板距离，`E3875` 投影失败）。

| 门禁 | 期望 |
|---|---|
| 保留的连接 | 每个连接点名的零件数恰好等于其测得的层数（2/3/4），数值从 XML 读取 |
| 零件数 | `ansa_by_layer` 之和等于 `connections_kept` |
| 砖单元 | `CHEXA` ≈ Σ(gaps) = 每个 2T 为 1、每个 3T 为 2、每个 4T 为 3 |
| 每个焊点的砖数 | `groups.brick_count_mismatch_total == 0`：每个已实现的焊点恰好拥有 `n-1` 个砖单元 |
| 分组 | 每种层数一个 `PSOLID` 和一个 `ANSAPART`；每个 `PSOLID` 的 MID 都解析为钢材 |
| 分组覆盖率 | `groups.spots_without_fe == 0`：每个保留的焊点（无论 ACM 还是 RBE2）都位于某个层数组零件中 |
| 蛛网 | `RBE3` 非零；自由节点为 **0** |
| 材料 | 每个 `PSOLID` 的 MID 都有对应的 `MAT1`，且焊缝的那个是钢材（`report["materials"]` 给出规格） |
| 覆盖率 | `with_fe_rep + without_fe_rep = connections_kept`，回退之后 `without` = 0 |
| 报告拆分 | `by_rep` 给出多少焊点是 ACM、多少是 RBE2 |

参考数字，8 零件 BIW 样本（205 931 个壳单元）：范围内 225 个焊点，ANSA 测得 99×2T + 117×3T + 7×4T，223 个已附着，209 个 ACM（+2 152 RBE3，+329 CHEXA），14 个 RBE2 回退，0 个自由节点，`CHEXA` = 99×1 + 106×2 + 7×3 = 329。

## 报告

把三种论断区分开：连接存在且板件数正确；焊点产生了单元；接头在工程上有效。本技能不断言第三条——带 RBE3 蛛网的 ACM 砖是一种刚度表示，焊缝强度仍需更精细的焊核以及 HAZ/焊点疲劳方法。

绝不要仅凭 `RealizeConnections` 就报告“已焊接”：它统计的是连接数，会接受无意义的 FE 名称，而且不会说明它跳过了哪些。

## 随附资源

- `scripts/spot_extract.py` — 库 → JSON，在 ANSA 内运行。
- `scripts/spot_audit.py` — 每个焊点的板件数，离线运行。
- `scripts/spot_build.py` — 降序附着、ACM、材料补丁、导出。
- `scripts/spot_verify.py` — deck 门禁，离线运行。
- `references/acm-verified.md` — 上文每个陷阱背后的实测数据。
- `tests/` — 离线：针对伪连接管理器测试审计、deck 门禁以及降序附着逻辑。
