# 从 553 份总装 CAD 到可审计的白车身前处理

**CAEWeave 工程作品案例 · 2026-12-27**

[全部案例](../README.md) · [在线文件 / 本地 HTML](index.html) · [PDF 报告](BIW-Preprocessing-Case.pdf) · [副车架求解验证](../subframe-torsion/README.md)

从 553 份 CATIA 总装文件出发，把输入审计、工程分类、5 mm 中面网格、多工艺连接与独立验收组织成 G0–G9 十个门禁阶段。本目录是可直接对外展示的脱敏成品，包含网页版与 7 页 PDF 版。

## 文件

| 文件 | 用途 |
| --- | --- |
| `index.html` | 主展示页，响应式、可离线打开、支持打印 / 导出 PDF；需与 `img/` 保持相对位置 |
| `BIW-Preprocessing-Case.pdf` | 7 页 A4 单文件版，适合直接投递或面试前发送 |
| `data/summary.json` | 全部关键指标、来源日期与口径边界 |
| `img/01_all_ansa.png` | 2026-12-27 在 ANSA 24.1.2 中只读打开 all.ansa 的实际视图 |
| `img/02_subframe_mesh.png` | 25 件副车架 5 mm 中面网格（已公开副车架案例） |
| `img/03_subframe_torsion.png` | 副车架扭转位移模量云图（真实 OptiStruct PCH 后处理） |

## 30 秒摘要

- **本轮输入审计（2026-12-27）**：553 份 CATPart 与 1 份 CATProduct 的 SHA-256 全量复核一致，审计 0 错误。ANSA 24.1.2 只读打开 all.ansa，实测 554 个 ANSAPART = 540 个目标部件（O 186 / B 349 / G 5）+ 13 个连接参考库 + 1 个未命名辅助容器；446,912 个几何面、1,070,227 条 CONS，无 FE 网格。
- **工程分流**：540 个目标件预审为 7 条去向——结构候选 395、螺栓 / 螺柱 51、紧固接口 46、套类 8、非结构 29、玻璃 5、名称待核 6；另有 13 个参考库单列。44 组重复叶级件号（覆盖 159 个实例）按实例保留；9 个非恒等位姿 O116–O124 列为专项复核项。
- **5 mm 批处理实测（2026-12-13）**：389 件钣金 → 374 件交付（96.1%），61 min（6 workers，3.8× 加速），1,560,823 个壳单元，374/374 单连通块，边长中位数 4.89 mm；11 件抽中面失败、4 件导出回读未通过，全部保留记录。
- **连接 FE 实测（2026-12-05）**：5,792 个焊点候选中 4,734 个找到第二块板并进入建模、4,721 个实际出 FE（4,468 ACM + 253 RBE2 兜底），6,620 块 CHEXA 与层数逐点满足 n−1，0 自由节点。893 个胶粘参考体中 403 个具备双板条件、359 个实现 ACM；6,481 个胶层实体（CHEXA 4,168 + CPENTA 2,313）。146 个初始塌陷连接强制 0.3 mm 间隙并逐条记录，重建后塌陷为 0。
- **闭环验证（2026-12-25，副车架）**：25/25 件网格读回、66,214 个壳单元（94.97% 四边形）、760 N·m 扭转工况、51,424 N·m/deg、0 求解器质量错误、反力矩相对误差 3.32×10⁻⁸。

## English abstract

This case study presents a traceable BIW pre-processing workflow built on CAEWeave, ANSA 24.1.2 and Python. Starting from 553 CATIA files, it separates 540 target instances from 13 connection-reference libraries and organises the work into ten gated stages, G0–G9, covering input audit, engineering routing, 5 mm midsurface meshing, multi-process connection modelling and independent acceptance. In the 2026-12-27 audit, all 553 CATPart hashes matched and a read-only ANSA session confirmed 554 ANSAPARTs, 540 target parts and 13 reference parts with conserved counts. Dated module-level runs provide the scale evidence: 389 sheet parts produced 374 delivered decks (96.1%) in 61 minutes on six workers, and 4,721 spot-weld and 359 adhesive connections were verified from exported FE decks with zero free grids. A 25-part subframe case closes the loop to OptiStruct with 66,214 shells and a torsional stiffness of 51,424 N·m/deg. The page explicitly distinguishes verified audit evidence, module-level measurements and the 553-part full-vehicle rebuild that remains the next milestone.

## 证据边界（必须与数字一起阅读）

1. 本页通过的是 **输入审计** 与 **模块级 / 相邻案例闭环实测**；553 件输入的整车 G2–G8 全链重建与整车求解验收未在本案例窗口内执行，页面未将其写成既成结论。
2. 389（2026-12-13 历史 `01_钣金件` 批处理）与 395（2026-12-26 新预审结构候选）口径不同，不混算。
3. 3,751 条参考 Body 度量、6,943 个连接几何候选、物理接头候选与实际 FE 数量属于不同层级，不能相加或互相替代。
4. 2026-12-05 连接批的钢（E = 210 GPa、ν = 0.30、ρ = 7.85×10⁻⁹ t/mm³）、胶（E = 2,000 MPa、ν = 0.40、ρ = 1.2×10⁻⁹ t/mm³）、焊点 D = 6 mm 与强制 0.3 mm 胶厚均为显式建模参数 / 假设，不是项目材料表或设计规范结论；5T 仅 9 个样本。
5. 公开页只含脱敏汇总指标、1 张本轮 ANSA 几何截图与 2 张已公开副车架案例图；原始 CAD、求解 deck、零件号与本地路径未包含在内。

页面的 `§05` 与 `data/summary.json` 均保留了完整的口径说明、补充假设与图像来源。
