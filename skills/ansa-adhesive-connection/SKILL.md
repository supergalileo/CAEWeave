---
name: ansa-adhesive-connection
description: 在 ANSA 中基于胶接面 CAD 体（胶带/结构胶/玻璃胶/隔震胶）构建胶粘连接（adhesive bond）——由六面体砖单元链与每块板件上的 RBE3 蛛网组成，砖单元厚度跟随 shell gap，每个 PSOLID 都带有胶粘材料，且每个胶粘类别对应一个属性/零件。读取胶粘库，为每条胶道两侧各挑选两块板件，显式写入连接关系，实现 AdhesiveFace_RBE3_HEXA_RBE3，并报告每个塌陷或无法匹配到两块板的胶接。适用于以下请求，如 "胶粘连接"、"结构胶/玻璃胶/隔震胶建出来"、"胶层用 RBE3+六面体"、"胶厚按 shell gap"、"adhesive bond"、"glue line FE"、"bond panels with adhesive"，或任何需要把 BIW 壳模型中的胶道变成求解器就绪、且不共享节点的接头的场景。
agent_created: true
---

# ANSA 胶粘连接（六面体 + RBE3）

把胶粘库转化为求解器就绪的胶接：每个胶粘体一个连接，**恰好连接两块板件**，
砖单元厚度即 shell gap，每个属性都带胶粘材料，并且每个胶粘类别对应
一个属性/零件。

> **命名。** 本技能叫 **adhesive（胶粘）**，不是 "ACM"。ACM 是焊点的术语
> （`ansa-spot-weld`）；在报告和 deck 中把胶线写成 ACM 已经在这里
> 造成过混淆，因此应当使用的词是 *adhesive / 胶粘 / 胶层 / 胶接*。

## 结果必须包含的内容

- **每个胶粘体一个 `AdhesiveFace_Type` 连接**，由该体
  自身的面构建
- **恰好命名两块板件**，位于胶道两侧各一块——管理器只连接
  两块，第三块会被静默丢弃
- **贯穿接头的 `CHEXA` 砖单元，以及每块板件上的一个 `RBE3` 蛛网**
- **砖单元厚度 = shell gap**（`SpecifyGap` 留空，`ForceGap` 为 false），因此
  不会凭空捏造手工输入的胶层厚度——除非间隙塌缩
  为零，这些会被**强制设为 `force_gap`（0.3 mm）并予以报告**
- **每个 `PSOLID` 都有胶粘材料**——ANSA 会创建它，但在导出时又将其遗漏，
  所以之后会对 deck 打补丁
- **每个类别一个属性和一个零件**：`ADH_STRUCT`、`ADH_PATCH`、`ADH_FOAM`
- **每个体都有交代**：已胶接、单侧、悬空，或因某原因失败
- **deck 旁边的连接附属文件（sidecar）**（`<deck>.connections.csv`）：每个胶接
  一行，包含 CAD 体名称、两个板件的 pid 以及它产生的单元 id。
  它在强制厚度处理**之后**才收集，因为
  `EraseConnectionFeRep` + 重新实现会分发新的单元 id

## 数据中是否有结构胶 / 玻璃胶 / 隔震胶？

**不存在任何标签。** 在参考库上用三种方式核查过：CATPart
命名只有 `胶接连接参考源_xxx`，各体命名为 `SHELL52` /
`MSBR1`，二进制中没有任何内容携带类别词。所以类别必须
**实测**得出，并且只有三个族能够清晰区分：

| 实测类别 | 规则 | 数量 | 尺寸特征 |
|---|---|---|---|
| `foam`（隔震胶/阻尼） | 名称包含 `FOAM` | 42 | 宽 56 mm，24 600 mm² |
| `struct`（结构胶条） | 细长（宽 ≤15 mm，长 ≥30 mm） | 403 | 宽 8–15 mm，100+ mm |
| `patch`（胶块） | 其余全部 | 448 | 短块或宽块 |

玻璃胶无法从该库中识别：只能定义为"位于玻璃上的
胶道"，而那五个玻璃零件在 553 个零件的集合中并未划分网格
（它们是非壳件、未网格化）。这类胶道会归入 `patch` 并
如实报告——不要声称存在玻璃胶分组。如果项目提供了
类型表，以 `class_overrides`（pid → class）传入，分组就会遵循该表。

## 拓扑

```
plate A ──RBE3 spider──┐
                       ├── CHEXA chain (thickness = shell gap) ── RBE3 spider ── plate B
plate A ──RBE3 spider──┘
```

## 工作流

对于完整的 BIW，使用 `../ansa-biw-preprocess/SKILL.md`。在匹配基材
之前，先确定固定玻璃及其胶道是否在范围内。配对件被
剔除的胶道会连同该原因保留在参考台账中；
范围内但未匹配的胶道需要诊断。制造出的间隙与强制
设定的间隙是各自独立的验收证据。材料占位值需要显式
标注，且前置的连接家族必须在累积构建中仍然存活。

```
scripts/adh_audit.py    plates per body + class,      offline, no licence
scripts/adh_build.py    attach + realise + material,  INSIDE ANSA
scripts/adh_verify.py   deck gates + brick thickness, offline
```

### 0. 先审计（离线，数秒）

```bash
python scripts/adh_audit.py --conn _connections.json --nas-dir 07_网格 \
    --radius 8 --out _adh_audit.json
```

`_connections.json` 来自 `ansa-spot-weld/scripts/spot_extract.py`，该脚本
对连接库只扫描一次以覆盖所有接头类型——胶粘体就是
被标记为 `ADHESIVE` 的那些。

对每个体：**位于相反两侧**的两块板件（两个向量之间
夹角 ≥120° 优先于原始距离）、按节点采样的间隙、范围内
其他板件，以及实测类别。在参考模型上 r = 8 mm 时：403 个已胶接、
82 个单侧、408 个悬空——悬空者距任何已网格化节点 9–34 mm，
即其配对板件不在 540 个零件的集合中。

参考运行（553 个零件的 BIW，r = 8 mm）：893 个胶粘体，**403 个已胶接**
（273 struct / 127 patch / 3 foam）、82 个单侧、408 个悬空。

审计得到的 `gap_mm` 会因 5 mm 网格而**偏高**（最近节点距离
包含面内偏移），所以它仅作为合理性提示。真实厚度以
实现后砖单元的实际测量值为准。

### 1. 构建

```python
PARAMS = {
    "catpart":    r"<case>/R001_ADHESIVE.CATPart",
    "audit_json": r"<case>/_adh_audit.json",
    "nas_dir":    r"<case>/mesh",
    "rep":        "AdhesiveFace_RBE3_HEXA_RBE3",
    "material":   {"name": "adhesive", "E": 2000.0, "NU": 0.4, "RHO": 1.2e-9},
    "group_parts": True, "group_prefix": "ADH",
    "probe_xml":  r"<case>/_adh_conns.xml",
    "export_nas": r"<case>/adh_bond.nas",
    "out_json":   r"<case>/_adh_build.json",
}
exec(open(r"<skill>/scripts/adh_build.py", encoding="utf-8").read(), globals())
RESULT
```

`limit` 限制体数量，便于初步查看；`parts` 不使用——板件
来自审计结果。`conn_map` 可覆盖连接附属文件的写入位置
（`False` 表示跳过）；默认写在 `export_nas` 旁边。

### 1b. 塌陷砖单元会被强制处理，并始终报告

当两个中面重合时，跟随得到的间隙为零，砖单元
退化。这些胶接会进入**第二遍处理**：仅对塌陷的子集
执行 `EraseConnectionFeRep`，然后设置 `SpecifyGap = force_gap`（默认 0.3 mm）
以及 `ForceGap = true`，再重新实现。其余一切保持其测得的间隙。

这是一个建模决策，因此运行过程总会明确说出来：

```
!! 6 of 20 bonds realised with a collapsed brick (thickness < 0.010 mm); forcing 0.30 mm
forced 6 bonds to 0.30 mm; after the pass 0 still under 0.010 mm, thickness median 0.49
```

`report["collapsed"]` 携带 `collapsed_before` / `collapsed_conn_ids` /
`realized` / `collapsed_after` / `thickness_after`。**向用户报告时请引用这些
数字**——强制厚度意味着 deck 不再表示"此处间隙完全由
几何决定"。即使强制处理后仍无法恢复的胶接会继续列在
`still_collapsed_ids` 中。

`SpecifyGap` 是会话级的模式默认值，这就是为什么它不能并入
主调用：一次调用无法既跟随间隙又强制间隙。

### 2. 验证

```bash
python scripts/adh_verify.py adh_bond.nas --out _verify.json \
    --map adh_bond.connections.csv
```

阻断性门禁：材料闭环、至少一个实体、实体格式良好、无
零体积实体、无自由 GRID 节点，并且使用 `--map` 时附属文件必须与
deck 完全对应。仅报告但不阻断：砖单元厚度分布以及
塌陷砖单元（<0.01 mm）的数量。

**`CPENTA` 也算作实体。** 当砖单元两个面重合时，ANSA 会将其写为
6 节点楔形单元，因此 deck 的砖单元计数为 `CHEXA + CPENTA`。在 553 个零件的那次运行中
为 4 168 + 2 313 = 6 481：只读取 `CHEXA` 会让 deck 看起来
丢了三分之一的砖单元，并且把所有楔形单元排除在门禁之外。楔形单元
不是缺陷——体积中位数 24.8 mm3——因此改为检查体积，
因为在楔形单元闭合的那条边上，横跨砖单元的节点对距离为 0。
**零体积**实体现在会被阻断。

## 参数

| 键 | 默认值 | 含义 |
|---|---|---|
| `catpart` / `audit_json` / `nas_dir` / `probe_xml` | — | 库文件、审计 JSON、deck、XML 临时文件 |
| `rep` | `"AdhesiveFace_RBE3_HEXA_RBE3"` | FE 表示——用**下划线**，不是连字符 |
| `material` | `{"name":"adhesive","E":2000,"NU":0.4,"RHO":1.2e-9}` | 赋给每个焊接 `PSOLID` 并补写进 deck |
| `group_parts` / `group_prefix` | True / `"ADH"` | 每个类别一个 `PSOLID` + `ANSAPART` |
| `force_collapsed` | True | 对零厚度胶接执行第二遍处理；False = 仅报告 |
| `force_gap` | 0.3 | 赋予这些胶接的厚度，mm |
| `collapse_threshold` | 0.01 | 薄于此值的砖单元视为塌陷 |
| `limit` | 0（全部已胶接） | 首次运行的数量上限 |
| `conn_map` | `export_nas` 旁边 | 连接附属文件路径；`False` 跳过 |
| `export_nas` / `save_ansa` / `out_json` | — | 输出 |
| `radius`（审计） | 6.0 → 整车尺度用 8 | 板件搜索的球半径 |

## 决定胶接成败的规则

1. **两块板件，离线选定。** `AdhesiveFace_Type` 恰好连接两块；第三条
   连接字符串会被无声丢弃。按侧向来选配对，而不是按
   距离。
2. **自己写入连接关系。** `AutoSetConnectivityInConnections` 不
   支持胶接面：它附加的是胶粘体*自身*的 pid。应从零件实体
   构建字符串——`EntsToConnectivityString` 返回 `-6` 是
   "无模块 id"的哨兵值，而管理器仍会将其解析到对应零件。
3. **表示名称使用下划线**（`AdhesiveFace_RBE3_HEXA_RBE3`）；
   带连字符的 `RBE3-HEXA-RBE3` 属于焊点。
4. **开关是 `SetDefault`**，而不是传给 `RealizeConnections` 的字典——
   与焊点相同的陷阱。
5. 如果厚度必须跟随 shell gap，**不要碰 `SpecifyGap`**。
6. **把胶粘材料补写进 deck**；模型侧的材料会被导出丢弃。
7. **必须在 deck 合并之前捕获面。** `base.Open` 会替换
   数据库，因此先打开库，其面才能在 `InputNastran` 之后仍然保留。

## 耗时数小时的陷阱（已在 24.1.2 上验证）

| 陷阱 | 事实 |
|---|---|
| 三条连接字符串、两个 pid | 已验证：为 3 层板叠传入 3 个零件，生成的组只有 2 个 pid；第三个被丢弃。多层板胶接应建模为两两连接。 |
| `AutoSetConnectivityInConnections` 用于 `AdhesiveFace_Type` | 只附加胶粘体自身的 pid（该面的属性），别无其他——XML 中只显示一个 pid，砖单元被构建成自连接。 |
| 连接字符串 `-6` 看起来像坏了 | 它是"零件没有模块 id"的哨兵值；`CreateConnectionFace` 仍能将其解析为正确的 pid。绝不要仅凭该字符串就断定零件有问题。 |
| 对胶粘体调用 `CreateCurvesAtTubesCenterLine` | 返回**空字典**——胶粘体是开放壳（5–7 个面），不是管件。不存在现成的中心线。 |
| 对胶道调用 `CurvesFromEntities` | 返回 45–55 段逐面碎片；最长的一段也远短于胶道（526 mm 的体上仅 194 mm），因此拼接"两条长轨"会无声地产生错误的中线。这就是采用面表示的原因。 |
| 表示名称 | `AdhesiveFace_RBE3_HEXA_RBE3`（下划线）。焊点可用的连字符拼写在这里不存在。 |
| 零厚度砖单元 | 两个中面重合，因此跟随得到的间隙为 0；砖单元退化。由第二遍处理应对（`EraseConnectionFeRep` + `SpecifyGap`/`ForceGap`），且数量始终会被报告。 |
| `SpecifyGap` 无法选择性应用 | 它是会话级的模式默认值：设置后会改变之后每一次实现。因此采用两遍设计——第一遍跟随间隙，只有塌陷子集被擦除并用强制值重新实现。 |
| 实现后出现自由节点 | 插入砖单元的节点会切分板壳；自由节点门禁是发现"什么都没连上的蛛网"的最快方式。 |

## 验证

在构建前调用 `ansa_snapshot("pre_adh")`；之后 `ansa_diff("pre_adh")`
会显示新增的砖单元和蛛网，`ansa_verify("counts,native")` 运行 ANSA
自带的连接检查（代码 `E3881` 厚度，`E3877` 外部零件距离）。

| 门禁 | 预期 |
|---|---|
| 连接数量 | 每个已胶接体恰好产生一个连接 |
| 零件数量 | 每个保留的连接在 XML 中命名 2 个 pid |
| 砖单元 | `CHEXA` 非零，且每个胶接 ≈ 沿胶道的段数 |
| 厚度 | 中位数 ≈ shell gap（参考模型：1.3 mm，p90 2.3 mm）；塌陷砖单元被列出 |
| 材料 | 每个 `PSOLID` 的 MID 都有对应的 `MAT1`，且胶粘材料带有 E/NU/RHO |
| 分组 | `ADH_STRUCT` / `ADH_PATCH` / `ADH_FOAM` 各自拥有一个 `PSOLID` 和一个 `ANSAPART` |
| 自由 GRID 节点 | **0** |
| 塌陷砖单元 | 在强制处理前后均计数；`collapsed_after` 应为 0，且 `thickness_after` ≈ `force_gap` |

参考数字，553 个零件的 BIW 上 403 个已胶接体（实现 359 个胶接）：
`CHEXA 4 969`、`RBE3 15 739`、`RBE2 217` 回退、`PSOLID` 3 个（ADH_STRUCT /
ADH_PATCH / ADH_FOAM）、胶粘 `MAT1` 已补写、自由 GRID 节点 0、砖单元厚度
中位数 **0.56 mm**（p90 2.69）、**676 个砖单元塌陷**，因为那些位置两个
中面重合——如实报告，不予隐藏。

## 报告

三个论断要分开：该连接存在且带两块板件；该胶接
产生了单元；该胶接在工程上有效。胶接是用胶粘材料 E 构建的刚度
表示——它不是失效模型，塌陷的砖单元必须被点名指出，
而不能算作成功。

## 随附资源

- `scripts/adh_audit.py` —— 每个体的板件、类别、节点采样的间隙（离线）。
- `scripts/adh_build.py` —— 显式连接关系、实现、材料、分组、导出。
- `scripts/adh_verify.py` —— deck 门禁以及砖单元厚度分布（离线）。
- `tests/` —— 离线：审计配对与类别规则、deck 门禁与厚度。
