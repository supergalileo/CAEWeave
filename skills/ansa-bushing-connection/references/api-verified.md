# 已验证的 ANSA / OptiStruct API 事实（衬套）

以下内容全部经过实际执行，而非从文档摘录。ANSA 2020、NASTRAN
deck、OptiStruct 2020。

## 创建实体

| 实体 | 生效方式 | 备注 |
|---|---|---|
| GRID | 只能 `base.InputNastran` | `CreateEntity(DECK,"GRID",{...})` 返回 None |
| PBUSH | `CreateEntity(DECK,"PBUSH")` 可用，字段 K1..K6 可通过 `GetEntityCardValues` / `SetEntityCardValues` 读写 | 文本导入更简单，且让 K 的顺序显式可见 |
| CBUSH | **只能文本导入** | `CreateEntity(DECK,"CBUSH")` 返回 None |
| RBE2 | `base.CreateEntity(DECK,"RBE2",{"GN":gn,"GM NSET":set,"CM":"123456"})` | 先建 SET |
| SET | `base.CreateEntity(DECK,"SET",{"Name":...})` + `base.AddToSet(set,[...])` | 每个蛛网一个 SET |

可干净导入的最小卡片块（自由场，逗号分隔）：

```
BEGIN BULK
GRID,970001,,0.0,0.0,0.0
GRID,970002,,0.0,0.0,2.0
GRID,970101,,2.0,0.0,0.0
PBUSH,7001,K,180.3,1000.0,1000.0,18297.8,161333.3,161333.3
CBUSH,1,7001,970001,970002,970101
ENDDATA
```

pid 后面的 `K` 标志是必需的。没有它，ANSA 会把 K1..K6 读成 0
（已用同一卡片的两个变体验证）。

## 回读模型

- 节点：`base.CollectEntities(DECK, None, "GRID")`，位置用 `n.position`，
  id 用 `n._id`
- 壳单元：类型字符串是 `SHELL`，**不是** `CQUAD4`/`CTRIA3`（后者
  返回 0，会让人以为导入失败）
- CBAR / CBUSH / PBUSH / RBE2 / PSHELL：直接用类型字符串即可
- PBUSH 数值：`get_entity_values(DECK, ["K1", ..., "K6"])` 按写入值返回六个 K——
  用它证明导出没有丢字段

## OptiStruct 卡片读取

- CBUSH 第 6 字段是 **G0 = grid id**。在那里放坐标系 id 会得到
  `*** ERROR # 1000 *** ... Incorrect data in field # 9. Field 'CID' of CBUSH bulk data.`
  （读取器会把其余字段左移）。
- G0 指向不存在的 grid：`*** ERROR #14 *** ... Missing GRID GO # 101 referenced by CBUSH # 1`。
- 没有 G0、没有 CID、X1/X2/X3 为空：只有 K1 可非零，
  `*** ERROR #99 *** K2/M2/B2, K3/M3/B3, K5/M5/B5, and K6/M6/B6 on PBUSH must be zero ...`
- 零长度单元：`*** ERROR #40 ***`。2 mm 就足够。
- 固定场 8 列卡片必须逐列构建
  （每个字段 `"%-8s"`）；字段错位会得到
  `*** ERROR #1484 *** ... Field 2 contains embedded blank(s).`
- 网格含有狭长单元（slivers）时需要 `PARAM,CHECKEL,NO`
  （`*** ERROR #2203 *** Acceptable range violation: Vertex Angle ...`）。
- 每个子工况只能有一张 `SPC` 卡片：第二张会得到
  `*** ERROR #1009 *** Multiple "SPC" cards in SUBCASE # 1`。应改为
  把自由度合并到同一个 SID。
- ANSA 会把自己的 `SET` 卡片写进 deck；在把 deck 交给 OptiStruct 之前
  要把它们（及其数字续行）去掉。

## 读取结果

- 位移：`.pch` 的 grid 点位移记录，每个值占 16 列，
  gid 字段宽 10 列，负数会向左溢出一列，
  因此用正则解析：
  `re.compile(r"[-+]?\d+\.\d+E[-+]\d+")`，而不是按列偏移。
- SPC 反力：对 .pch 中出现的**所有** SPC grid 求和，
  而不是脚本记住的那几个 id——否则平衡校核
  没有意义。

## 批处理模式事实

- 对 `.ansa` 文件调用 `base.Open` 返回 2 且不加载任何内容；请用 GUI 模式。
- 对 CATPart/STEP 调用 `base.Open` 会替换模型——因此采用提取/构建
  两阶段拆分，并在重新加载前调用 `session.New("discard")`。
- `OutputNastran` 会重新输出固定场卡片，因此导出的 deck 不再
  像自由场输入——这是预期行为，而且正是 OptiStruct 与 ANSA 都接受的
  格式。
- **但它会粘连 9 字符的数值。** 以自由场写出的 PBUSH 回来会变成
  `PBUSH     960001K          236.1   1000.   1000. 27429.8161333.3161333.3`——
  K4 与 K5 熔成一个 9 列 token，于是回读和求解器看到的是
  `27429.8` 和被破坏的 K5/K6。构建器在 `OutputNastran` 之后
  把每个 PBUSH 重写为 `PBUSH,pid,K,k1,...,k6`；此后回读精确得到
  236.137 / 1000 / 1000 / 27429.8 / 161333 / 161333。

## CBUSH 公式（实测，而非假设）

- CBUSH 是 GA 与 GB 的六个自由度之间的**两节点弹簧**；它没有
  长度耦合。同一 PBUSH，2 mm 与 44 mm 单元，class5 LC2/LC3：
  两种长度都是 165.6 / 9913.9 N/mm。早期笔记声称的杠杆柔度 `(L/2)^2/K5`
  并不存在；不要缩放 K2 去补偿它。
