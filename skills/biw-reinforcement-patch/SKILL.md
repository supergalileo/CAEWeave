---
name: biw-reinforcement-patch
description: 将白车身或副车架叠层拓扑优化 G2 密度场转成 G3 独立等厚加强板壳网格，确定区域、独立节点、法向偏置、实际板件增重、连接候选及工程复算输入。适用于 overlay 密度结果落地、真实加强板建模、G3 复算与模型差异审计；支持几何预览、离散刚性点及已标定弹簧接点，真实连接按项目工艺配置和验证。
metadata:
  agent_created: true
---

# G3 加强板有限元重构

G2 使用共节点的虚拟设计层定位加强区域。G3 从冻结的 **G0 SOL 101** 模型建立具有独立 GRID、全厚 PSHELL 和实际法向偏置的板件，然后用适合材料和装配的连接建模，沿用 G0 工况独立复算。当前脚本提供离线几何重构、离散 RBE2 刚性接点研究模型、以及有标定依据的 CBUSH/PBUSH 离散接点。真实焊点、铆接或胶接需要落实相应工艺的连接表示及验证。

## 运行前

| 需要 | 依据 |
|---|---|
| 原始 G0 FEM 与 G2 FEM | 同一已冻结、单工况的 mm–N–t 扁平 deck；G2 只增加 overlay、优化卡及输出控制 |
| G2 summary、完整 `.dens` 指定迭代 | 记录真实求解完成/可行性、密度成熟度和区域；脚本拒绝不完整或错域数据 |
| 重构阈值、质量预算、各母板材料/厚度/偏置侧/间隙 | 从实际制造和装配约束确定；不把设计层连续密度当作成品厚度 |
| 工艺与接点复核 | 查询安装空间、搭接、板法向、原有连接、工艺可行性和接点参数 |

先阅读 [重构与连接验收](references/patch-validation.md)，配置参考 [config.example.json](assets/config.example.json)。该脚本严格支持当前已验证的扁平小字段或自由格式 CQUAD4/CTRIA3 + MAT1/PSHELL 模型；大字段、INCLUDE、非基本 GRID 坐标、母板显式 ZOFFS/角点厚度覆盖需先转换或扩展验证。

## 1. 生成独立壳网格与连接候选

```powershell
python skills/biw-reinforcement-patch/scripts/build_patch.py patch.json --out <独立新目录>/preview --mode preview
```

程序验证 G0 与 G2 原始 bulk 内容一致、设计 EID 区间、完整 `.dens`、母板节点连接与材料映射；按阈值和每个母板的共享边连通区域分块，拒绝歧义、反向法向、非流形或严重偏置失真。节点偏置距离为 `side × ((t_parent+t_patch)/2 + gap)`，按照面积加权平均局部法向生成新 GRID，PSHELL 采用完整膜、弯曲、剪切材料定义。按**偏置后面积**计算等厚板质量。

只做一块试点时，可在配置里写 `"components": ["7:211199"]`，或在命令行加 `--component 7:211199`（可重复，命令行覆盖配置）。键取自预览 `report.json` 的 `components[].key`（`父 PID:最小原始 EID`）；未知键、或所选连通块小于 `min_component_elements` 会直接拒绝。`report.json` 的 `component_selection` 记录请求/可用/实际生成的块；`build` 的 `sites_by_component` 键必须与所选块完全一致（不允许夹带未选块的接点表）。

| 输出 | 用途 |
|---|---|
| `patch_cards.inc` | 几何预览用独立 GRID/PSHELL/壳单元，引用 G0 MAT1 |
| `element_map.csv` | overlay EID → 原始 EID → patch EID、PID 与密度 |
| `joint_sites.csv` | 每个 patch GRID 与母板 GRID 的坐标、边界标记及现有约束/刚性连接参与情况 |
| `report.json` | 每块板面积、质量、偏置、网格面积比、连通情况、输入哈希和验证待办 |

在 ANSA 独立会话中叠加检查原结构、候选板、法向、搭接、最小边距和间隙。密度阈值可能产生锯齿、孔洞、孤岛或过短连接边；先导出并审查轮廓，再按需要调整阈值、连通区选择或重构平滑轮廓。`min_component_elements` 可过滤小岛，报告列出被删除块；若需人为平滑、桥接和重新划分网格，使用 ANSA 并保留 EID 映射和质量重算。

## 2. 建立实际或研究连接

有明确工艺的，优先采用有证据的真实连接表示。可复用项目 `ansa-spot-weld`、`ansa-adhesive-connection`、`ansa-bolt-connection` 等技能处理已确认实际连接点/胶线与材料。铝材或混合材料连接必须显式选择工艺及材料参数，钢焊点的默认值不能自动迁移。检查每块板真实接头位于目标母板；禁止与无关零件误连。

在连接工艺、刚度或 CAD 参考缺失但需要初步结构研究时，已有离线建模路径：人工在 `joint_sites.csv` 选择经过复核的若干独立接点。将 `joint_model.type` 设为 `rigid_points`，按 `component key`（原 PID:最小原始 EID）写入 base GRID 列表及工程假设、间距和边距。再执行：

```powershell
python skills/biw-reinforcement-patch/scripts/build_patch.py approved_patch.json --out <独立新目录>/rigid --mode build
```

每个选定的母板节点以 RBE2 123456 连接对应的新板节点。脚本拒绝母板已参与刚性连接/约束的接点、重复接点、少于三点、共线、间距不满足或满场刚性节点绑定，检查每块板最近接点覆盖距离；只在板件估算增重满足预算时生成 `torsion_R1_rigid.fem`。该模型表达离散刚性节点连接假设，未标定的刚性接点不能声称是实际焊点或生产加强板结果。输出状态为 `RIGID_RESEARCH_DECK_UNSOLVED`。

已取得接头的等效 6 自由度刚度时，可将 `joint_model.type` 设为 `calibrated_cbush`，填写 `stiffness: [K1,K2,K3,K4,K5,K6]`（前三项 N/mm，后三项 N·mm/rad）和 `calibration_source`（工艺、刚度来源）。局部 x 轴沿两板节点连线，K2=K3、K5=K6 的对称条件避免臆造接头滚转方向；每个接点生成带 G0 方向节点的 CBUSH 和对应 PBUSH。生成 `torsion_R1_cbush.fem`，状态 `CALIBRATED_JOINT_DECK_UNSOLVED`。标定来源、节点接点效应和接头质量仍须验证。

## 3. 独立复算

最终 R1 使用 G0 的完整 SPC/LOAD、测量定义、求解器及单位。在求解资源可用时使用独立任务目录提交新的 datacheck 和 SOL 101，检查新板和连接节点引用、干涉/网格质量、求解状态、刚度/质量及力矩闭合。真实连接方案的增益只有在其独立复算和工艺验证后才可称为 G3 工程成果。刚性接点研究方案另行标注假设。G0/G2 源 deck 和密度文件须保持不变。

## 验证

```powershell
python -B skills/biw-reinforcement-patch/tests/test_patch.py  # 14 tests
python -B skills/biw-reinforcement-patch/tests/validate_class5.py --out out/g3-skill-validation/<fresh-id>
```

Class 5 集成测试沿用现有副车架 SOL 101 的工况与真实网格，生成独立 G2 输入和明确标记的合成密度掩码，检查重构与连接输入文件。测试为离线几何、ID、映射、质量和连接保护回归，无法证明 OptiStruct 数值收敛或真实接头刚度。真实求解验证单独归档。

**Class 5 已完成求解器集成验证（2026-12-26）**：135 个新增壳、168 个新增板节点、0.8 mm 板、1.65 mm 中面偏置，板估算质量 0.019 kg。OptiStruct 2020 的 datacheck 通过；两种连接表示分别完成 760 N·m 静力，求解器质量增量均为 0.019 kg，反力矩闭合。RBE2 和 CBUSH 两种测试分别得到约 51,429.33 和 51,424.28 N·m/deg（G0 51,424.06）。该测试用合成掩码及刚性/人工弹簧参数验证生成、读回和求解链路。原始 G0 工况保持一致，真实拓扑和生产连接仍需项目验证。受控本地证据在 `out/g3-skill-validation/class5-offline-final/solver_validation.json`。
