# CAEWeave 工程案例 / Engineering showcases

[项目主页](../README.md) · [English](../README.en.md) · [离线合成算例](../benchmarks/README.md)

## 白车身前处理 / BIW pre-processing

[![ANSA 白车身几何](biw-preprocessing/img/01_all_ansa.png)](biw-preprocessing/README.md)

**2026-12-27 · ANSA 24.1.2**

| 核查范围 / Evidence | 实测结果 / Result |
| --- | --- |
| 输入审计 / Input inventory | 553 CATPart + 1 CATProduct，SHA-256 全部匹配 |
| 目标实例 / Target instances | 540 |
| 历史钣金批处理 / Historical meshing | 374/389 交付（96.1%），61 min |
| 历史连接建模 / Historical joint FE | 4,721 焊点，359 胶粘 ACM |

输入审计、历史模块实测和相邻副车架求解验证均附日期与统计口径。553 件整车的 G2–G8 重建及整车求解验收待执行。

[案例说明 / Case overview](biw-preprocessing/README.md) · [HTML](biw-preprocessing/index.html) · [PDF](biw-preprocessing/BIW-Preprocessing-Case.pdf) · [JSON](biw-preprocessing/data/summary.json)

## 副车架自动建模与扭转刚度 / Subframe torsional stiffness

[![副车架实际求解位移](subframe-torsion/img/10-displacement.png)](subframe-torsion/README.md)

**2026-12-25 · ANSA 24.1.2 + OptiStruct 2020**

| 核查范围 / Evidence | 实测结果 / Result |
| --- | --- |
| 钣金网格读回 / Sheet mesh read-back | 25/25 |
| 最终壳单元 / Final shells | 66,214 |
| 扭转载荷 / Torque | 760 N·m |
| 扭转刚度 / Torsional stiffness | 51,424 N·m/deg |
| 求解器质量错误 / Solver quality errors | 0（21 项质量推荐范围警告） |

包含装配、网格、焊缝、紧固件接口、载荷与位移云图。刚性连接、统一线弹性钢材和安装边界为案例建模假设。

[案例说明 / Case overview](subframe-torsion/README.md) · [HTML](subframe-torsion/index.html) · [JSON](subframe-torsion/data/summary.json) · [复现提示词 / Prompts](subframe-torsion/PROMPTS.md)

## 使用说明 / Viewing

在 GitHub 上阅读上述 Markdown 和 PDF，或下载仓库后使用浏览器打开案例的 `index.html`（保留相对资源目录）。各案例的 JSON 保存结构化汇总及证据口径。

公开材料包含脱敏汇总及案例图像。合成 deck 的可复现离线验证见 [benchmarks](../benchmarks/README.md)。
