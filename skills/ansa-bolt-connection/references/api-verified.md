# 已验证 API — ANSA 25.0.0 / NASTRAN deck

以下内容全部于 2026-11-17 在真实模型（61211 个节点、60430 个壳单元、
39 个 PSHELL）上实际执行过。签名按绑定实际接受的形式书写，而非
文档的表述方式。

## 螺栓实体 → 轴线

```python
base.Open(catpart)                                  # REPLACES the model
faces = base.CollectEntities(constants.NASTRAN, None, "FACE")
crv   = base.CreateCurvesAtTubesCenterLine(faces)   # {Entity: {"diameter": float}}
base.GetCurveLength(curve)                          # float
base.EvaluateCurvePoint(curve, 0.0)                 # [x,y,z]  (single float U, 0..1)
```

返回的最长曲线是杆部。较短的曲线是圆角/头部
（`diameter` 16、28.5 …）。取最长者的 `diameter` 作为螺栓直径。

## 孔

```python
connections.DefineConnectionHoles(
    parts, create="Bolt_Type", output_mode="properties",
    parts_proximity_for_connection_merging=0.0, maximum_length=0.0,
    exclude_single_part_connections=False, match_hole_params="any",
    search_holes=True, use_hole_shape=True, use_hole_proximity=True,
    hole_proximity_distance=100.0, hole_proximity_angle=10.0,
    hole_minimum_diameter=3.0, hole_maximum_diameter=25.0,
    tube_minimum_diameter=0.0, tube_maximum_diameter=0.0,
    search_tubes=False, tubes_feature_line_angle_limit=30.0)
# -> list[Entity];  b.position -> (x,y,z);  b.get_entity_values(DECK,["D"])["D"]
```

探测后删除——该实体只用作孔探针。

`output_mode` **不会**改变 `P1` 里存的内容：`#28` 是 PSHELL/pid，不是
零件 id。零件 id = `base.GetEntityPart(shell)._id`；在本模型中两者相差 2。不要混用。

## 节点、集合、刚体

```python
s = base.CreateEntity(DECK, "SET", {"Name": "BOLT_x"})   # -> Entity (type 3105)
base.AddToSet(s, [node, ...])                            # -> 1
base.RemoveFromSet(s, [gn])                              # -> 1
base.CreateEntity(DECK, "RBE2", {"GN": node, "GM NSET": s, "CM": "123456"})
base.CollectEntities(DECK, set_entity, "GRID", recursive=True)   # set members
```

`RBE2` 卡片字段：`EID, GN, CM, GM NSET, ALPHA, No.of.Nodes`。**没有**
直接的节点列表——从节点存放在 SET 中。

## 梁 + 截面

```python
# no CreateEntity path exists — write nas and import
base.InputNastran(path_with_PBARL_and_CBAR)
pbar = cbar.get_entity_values(DECK, ["PID"])["PID"]      # type N_PBAR, ansa_type "PBARL_ROD"
pbar.set_entity_values(DECK, {"DIM1": 14.0})             # the only way DIM1 sticks
```

`PBARL_ROD` 卡片字段：`TYPE, PID, MID, SECTION, DIM1..DIM6, NSM`。
`SECTION` 读作 `"ROD"`，`DIM1` 即直径——但仅在手动设置之后。

导出时写出 `PBARL       1001       1MSCBML0 ROD`，不带 DIM1；之后修补
第 41-48 列。

## 模型 I/O

| 调用 | 行为 |
|---|---|
| `base.InputNastran(path)` | 合并；返回 1 |
| `base.Open(path.nas)` | 不导入 nas（会清空模型） |
| `base.Open(path.ansa)` | **仅在 GUI 模式**下有效；批处理下返回 2 |
| `base.OutputNastran(path)` | 导出当前 deck |
| `base.SaveAs(path)` | 保存 .ansa |

## 参考结果（本项目）

18 颗螺栓 → 30 个 RBE2 + 12 个 CBAR + 12 个 PBARL，932 个从节点，0 个自由节点，间隙 ≤ 45.1°。

| 螺栓 | 侧面 | 每侧节点数 | 间隙 | 梁 |
|---|---|---|---|---|
| 023 ×2 | 2 | 44 / 31–32 | 17–26 | 65.7 |
| 024 ×2 | 2 | 24 / 20–24 | 27–41 | 61.2 |
| 025 ×2 | 2 | 23–28 / 21–25 | 26–37 | 61.2 |
| 080 ×4 | 2 | 39–45 / 39–42 | 21–27 | 46.3–46.6 |
| 402 ×2 | 2 | 12 / 24–46 | 23–45 | 38.3–38.5 |
| 401 ×4 | 1 | 26 | 36 | 无 |
| 026 ×2 | 1 | 12 | 35–44 | 无 |

023 的 A 侧和 402 的第二层是**拟合**得到的——孔查找器没有看到它们，
因此中心来自节点环。
