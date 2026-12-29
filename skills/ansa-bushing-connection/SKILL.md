---
name: ansa-bushing-connection
description: 在 ANSA 中把橡胶衬套连接构建为 RBE2 蛛网加 CBUSH/PBUSH，可采用两种被接受的理想化之一——位于板间隙处的零长度点式衬套（默认，行业标准）或跨越两块板的真实长度衬套。适用于"衬套怎么处理"、"建衬套连接"、"橡胶衬套用 CBUSH"、"衬套刚度"、"把橡胶衬套连到两块板"、"bushing connection"、"rubber mount joint"、"bushing for a stiffness model" 等请求，或任何需要把各自独立网格化的零件组成的壳模型在其衬套孔口处连接起来、且分析人员必须在等效零长度单元与全长单元之间做选择而不能重复计算摇摆刚度的场合。也适用于既有 CBUSH 被判定为错误的情况，例如 K1..K6 顺序错误、单元没有 G0 方向、导出的 PBUSH 因字段粘连丢失了 K5/K6、接头被"为了补偿一个杠杆"而缩放（CBUSH 并不存在该杠杆），或衬套被网格成橡胶而不是被凝聚成一个弹簧。
agent_created: true
---

# ANSA 橡胶衬套：RBE2 + CBUSH

把橡胶衬套（穿过一对板件孔口的 2-6 个橡胶实体）变成求解器就绪的弹簧接头：
一个 CBUSH、一个 PBUSH、两个 RBE2 蛛网，中心位于孔口轴线上，从节点位于每块板的孔边。

## 结果必须包含的内容

- **每个衬套一个 CBUSH + 一个 PBUSH**
- **恰好两个 RBE2**，每块板一个，中心**位于孔口轴线上**
- **整个孔环**都在每个蛛网内——5 mm 网格上角间隙 <= 45 度
- **PBUSH 顺序为 [轴向, 径向, 径向, 扭转, 摇摆, 摇摆]**——
  即按 Nastran 顺序的 K1、K2、K3、K4、K5、K6。写成其他任何顺序，模型在径向方向会静默地错 4 倍。
- 只要 K2...K6 非零，CBUSH 卡片上必须有**一个 G0 grid**（是 grid，不是坐标系），
  否则 OptiStruct 会拒绝该 deck
  （`ERROR #99 ... must be zero for CBUSH with no G0, CID, and blank X1, X2, X3`）
- **报告出来的面刚度**，而不仅是单元刚度——见
  `references/stiffness-modeling.md`

## 何时使用

各自独立网格化的板件在衬套孔口处不共享节点，橡胶以 CATPart/STEP 形式提供，
且分析人员想要弹簧接头而不是网格化的橡胶体。这是本技能唯一接受的输入：
它不做网格划分、不做焊接、不做胶粘，也不拆分板件。

不适用于：实体橡胶网格、胶粘接头、螺栓接头（请用
`ansa-bolt-connection`），以及刚度矩阵是带耦合项的完整 6x6 的衬套——
本技能只构建对角 PBUSH。

## 前置条件

- `ansa_status` 报告 `connected: true`；否则先 `ansa_launch`。
- 结构 deck 已完成网格并加载（`.nas` 通过 `InputNastran`，
  `.ansa` 通过 GUI 模式的 `Open`；批处理下对 `.ansa` 调用 `base.Open` 返回 2）。
- 橡胶零件以 CATPart/STEP 形式提供，或提供此前提取得到的轴线。
- 径向刚度（或允许使用占位值）。Class5 对 63 mm 孔口使用
  1000 N/mm；没有试验报告时，这是占位值而不是实测值，
  必须如实标注。

## 拓扑

```
[plate A ring] --RBE2_A(GN = A side grid)
                        |
                  CBUSH  PBUSH (K1..K6)
                        |
[plate B ring] --RBE2_B(GN = B side grid)
```

两个 grid **位于孔口轴线上**，相距 2 mm（point 模式）或分别位于两块板的
中面处（spanning 模式）。环节点是每块板的孔边节点，
在 `ring_band` 与 `+-z_tol` 范围内、于板位置附近选取。

## 两种理想化，同一刚度

| | `mode: "point"`（默认） | `mode: "spanning"` |
|---|---|---|
| 单元长度 | 位于间隙中心的 2 mm | 真实的板到板间隙 |
| grid | 孔口轴线上，间隙中点 | 孔口轴线上，各板平面处 |
| 跨越间隙的是什么 | RBE2 辐条 | CBUSH 自身 |
| PBUSH | K2 = `k_rad`，K5/K6 = `k_rad*L^2/12` | 相同 |
| 求解刚度 | 参考 | 与 point 相同（已验证） |
| 何时使用 | 默认；grid 更少，每块板一个带宽 | 当分析人员希望看到全长单元，或间隙必须由单元填充时 |

为什么两者一致：OptiStruct CBUSH 是一个**两节点弹簧**。它把 GA 的六个
自由度与 GB 的六个自由度用弹簧相连，不带长度耦合，因此 K2 本身
就是板件处的力/相对位移，K5/K6 本身就是力矩/相对转角。把 44 mm 间隙
交给辐条还是交给单元，求解结果都一样——class5，加载点 +Z 1000 N 与
+Y 1000 N：point 165.6 / 9913.9 N/mm，spanning 165.6 / 9913.9 N/mm，
五位有效数字完全一致。

由此得出：

- **绝不要为了"补偿杠杆"把 K2 乘以 4。** 不存在杠杆项；
  这样缩放只会让接头变硬。（`spanning_fix: "scale_radial"` 会被拒绝
  并给出警告，写入的是物理 K。）
- `spanning_fix: "rigid_rocking"`（K5=K6=1e5*k_rad）仅用于刻意做成刚性
  接头的情况：在 class5 上它把 +Z 刚度从 165.6 提高到 200.2 N/mm，+21%。
- 两种模式都通过 RBE2 蛛网把孔环刚化。若要考察孔口应力，
  请改用 RBE3 或网格化的橡胶体——本技能面向全局刚度。

## 工作流

完整的 BIW 请参见 `../ansa-biw-preprocess/SKILL.md`。使用 PBUSH 之前先确认确实是
橡胶：名为导套或螺纹衬套的部件可能是刚性金属嵌件或螺栓接口。
未实测的刚度必须明确标注为占位值。

分为两个阶段，因为对零件调用 `base.Open()` 会**替换**当前模型。

### 阶段 1 - 提取轴线

```python
exec(open(r"<skill>/scripts/bushing_connection.py", encoding="utf-8").read(), globals())
RESULT = run({"stage": "extract", "rubber": [r"<parts>/06_nonmetal"],
              "work_dir": r"<workdir>"})
```

遍历每个橡胶实体，调用 `CreateCurvesAtTubesCenterLine` -> 最长曲线
作为轴线，曲线的 `diameter` 作为该表面的直径，然后把同轴零件归为一个
衬套（`axis_tol` 5 mm，`angle_tol` 5 deg）。写出
`bushing_geo.json`：每个衬套记录 origin、dir、span、L、`r_in`（最小
直径 -> 孔口）、`r_out_est`（最大直径 -> 橡胶外径）。

### 阶段 2 - 在结构上构建

```python
RESULT = run({"stage": "build", "geo": r"<workdir>/bushing_geo.json",
              "mode": "point", "k_rad": 1000.0,
              "export_nas": r"<out>/model_with_bushings.nas"})
```

`stage: "all"` 先提取，再重新加载 `PARAMS["structure"]`，然后构建——从零开始时
一次调用即可。大模型：通过 `ansa_run_async` 驱动，而不要用
`ansa_run_python`，后者会在整个运行期间占用 IAP socket。

## 参数

| 键 | 默认值 | 含义 |
|---|---|---|
| `stage` | `"all"` | `extract` / `build` / `all` |
| `rubber` | - | 橡胶零件路径或一个目录 |
| `structure` | `None` | 结构 `.nas`（`all` 必需） |
| `work_dir` | - | json / 卡片交换用的临时目录 |
| `geo` | `None` | 此前提取得到的 `bushing_geo.json` |
| `bushings` | `[]` | 显式规格，与 `geo` 合并 |
| `mode` | `"point"` | `point` / `spanning` |
| `spanning_fix` | `"physical"` | `physical` / `rigid_rocking`（刻意的刚性接头） |
| `k_rad` | `1000.0` | 板件面处的目标径向刚度，N/mm |
| `E`, `G` | `4.0`, `0.6` | 橡胶模量，MPa，用于轴向与扭转 K |
| `ring_band` | auto | 覆盖孔边带宽的 `[r_lo, r_hi]` |
| `z_tol` | `8.0` | 选取单块板环的轴向半带宽 |
| `min_ring` / `max_gap` | `6` / `90` | 每侧的拒绝阈值 |
| `export_nas` / `save_ansa` / `report` | `None` | 输出 |

它写入的刚度（`r_out` 默认取实测的孔环半径）：

```
K1 = E*A/L,  A = pi(ro^2 - ri^2)        axial
K2 = K3 = k_rad                         radial
K4 = G*J/L,  J = pi/2(ro^4 - ri^4)      torsion
K5 = K6 = k_rad*L^2/12                  rocking

Same numbers in both modes: the idealisation moves the gap, not the stiffness.
```

## 决定接头成败的规则

1. **绝不要让 G0 为空。** K2...K6 需要方向：G0 是一个 **grid id**
   （CBUSH 卡片的第 6 字段），局部 x 轴即为 GA->G0。把 CID 或
   X1/X2/X3 放错字段会报
   `*** ERROR # 1000 *** ... Field 'CID' of CBUSH bulk data`。
2. **point 模式下保留 2 mm 的偏置。** OptiStruct 会以 `ERROR #40` 拒绝零长度
   CBUSH；沿轴线 +-1 mm 就足够，且附加刚度可忽略。
3. **把两个 grid 放在孔口轴线上**，而不是环节点上。环节点
   天生就差一个半径。
4. **用角间隙判断环的完整性**，而不是节点数：5 mm 网格上 <= 45 度为
   完整。
5. **把中心节点从它自己的从节点集合中移除**——Nastran 禁止 GN 出现在
   GM 中，ANSA 不会替你处理（脚本已过滤）。
6. **不要用 `CollectEntities("CQUAD4")` 回读 deck**——壳单元用
   `"SHELL"`，节点用 `"GRID"`；CBUSH/PBUSH 可以正常回读。
7. **CBUSH 无法用 `CreateEntity` 创建**（返回 None），GRID 同样不行——
   把卡片写进一个小的 `.nas` 再 `InputNastran` 导入，然后通过 API 添加
   RBE2。PBUSH *可以* 创建，但文本路线能把六个 K 值集中在一处。
8. **声明占位值。** 如果 `k_rad` 来自本表而不是试验报告，要明确说明；
   此时整个模型的绝对刚度仅供参考。

## 验证

```python
# per bushing: ring node counts and gaps come back in RESULT["build"]["sides"]
# free nodes must be 0
used = {n._id for sh in base.CollectEntities(DECK, None, "SHELL")
        for n in sh.get_entity_values(DECK, ["G1","G2","G3","G4"]).values() if n}
```

验收条件：每一侧 `gap <= 45`、`len(ids) >= 6`，导出的 deck 中每个
衬套有一个 `PBUSH` 和一个 `CBUSH`，且从 deck 回读的 `PBUSH`
六个 K 值齐全（见下方导出粘连的坑）。

然后每个方向求解一个工况；若对两种模式都有疑问，就在 point 构建与
spanning 构建上求解同一工况：加载点位移必须在百分之几以内一致。
在 class5 上二者五位有效数字一致（165.6 与 9913.9 N/mm），
因此出现 4 倍差异说明错的是 PBUSH 数值，而不是单元长度。

## 耗费数小时的坑（全部已验证）

| 坑 | 事实 |
|---|---|
| `ERROR #40` 零长度 CBUSH | 单元需要非零长度；2 mm 是公认的变通做法 |
| `ERROR #99` K2..K6 | 没有 G0/CID/向量时只有 K1 可非零 |
| `ERROR #14` Missing GRID | G0 引用了一个不存在的 grid，而不是缺少坐标系 |
| PBUSH 写出时没有 `K` 标志 | 应为 `PBUSH,pid,K,k1..k6`；没有该标志时 ANSA 把 K1..K6 读成 0 |
| ANSA 写出 `PBUSH 7001K ...` | `K` 标志紧贴 pid；这是合法的，保持原样 |
| ANSA 会把较长的 PBUSH 数值粘连 | 固定 8 列导出会写出 `27429.8161333.3`（= 27429.8 + 161333.3），于是 K5/K6 被静默丢失；构建器在导出后把每个 PBUSH 重写为自由场 `PBUSH,pid,K,...`，回读精确且求解结果相同 |
| 批处理下 `.ansa` 不可读 | `base.Open` 返回 2；仅限 GUI 模式 |
| `session.New("discard")` | 批处理下在零件之间卸载的唯一可靠方式 |

## 报告

逐个衬套说明：模式、单元长度、板间距、环节点数与角间隙、
六个 K 值，以及（若运行了工况）求解得到的加载点刚度。
说明哪些刚度是占位值，哪些来自实测数据。
