<div align="center">

# CAEWeave

### AI-Powered CAE Workflow Automation

面向汽车结构仿真的智能 CAE 工作流自动化工具集

*Connect Tools. Automate Workflows. Verify Engineering.*

[![Python](https://img.shields.io/badge/Python-3.10+-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![ANSA](https://img.shields.io/badge/ANSA-24.1.2%20tested-087F8C?style=flat-square)](USAGE.md)
[![OptiStruct](https://img.shields.io/badge/OptiStruct-SOL%20200-355C7D?style=flat-square)](skills/biw-thickness-sensitivity/SKILL.md)
[![MCP](https://img.shields.io/badge/MCP-42%20tools-604ABD?style=flat-square)](USAGE.md)
[![License](https://img.shields.io/badge/License-MIT-239A75?style=flat-square)](LICENSE)
[![Offline tests](https://github.com/supergalileo/CAEWeave/actions/workflows/offline-tests.yml/badge.svg)](https://github.com/supergalileo/CAEWeave/actions/workflows/offline-tests.yml)

[**快速开始**](#快速开始) · [**核心能力**](#核心能力) · [**工程案例**](#工程案例) · [**测试与验证**](#测试与验证) · [**English**](README.en.md)

</div>

---

## 项目概览

CAEWeave 将 AI Agent 与 CAE 软件 API、工程脚本及质量检查流程结合，覆盖汽车结构仿真的批量前处理、连接建模、工况生成及刚度优化，并提供 **META 原生 GUI 后处理连接器**（`caeweave-meta`，云图/变形/极值标注/模态振型/真实截图）。

工程师可以通过自然语言调用 ANSA 与 META，也可以直接运行确定性的 Python 工作流。模型修改、导出文件、后处理截图与优化结果均可通过相应的检查环节进行验证。

**目标**是减少工程师的重复操作，提升建模与分析流程的效率和可复现性，并使失败结果能够被定位和复核。

## 实测成果

<table>
  <tr>
    <td align="center" width="25%">
      <strong>96.1%</strong><br>
      <sub>钣金件自动化交付率</sub>
    </td>
    <td align="center" width="25%">
      <strong>61 min</strong><br>
      <sub>389 件批处理总耗时</sub>
    </td>
    <td align="center" width="25%">
      <strong>1.56M</strong><br>
      <sub>交付网格单元数</sub>
    </td>
    <td align="center" width="25%">
      <strong>3.8×</strong><br>
      <sub>6 进程并行加速比</sub>
    </td>
  </tr>
</table>

> 数据来源为 2026-12-13 的整车钣金件批处理记录，使用 ANSA 24.1.2 与 5 mm 目标网格尺寸。交付率为通过该流程既定检查并成功导出的零件占比。并行加速比按单进程累计耗时与并行墙钟时间比较，未包含人工建模基线。

## 核心能力

| 能力 | 功能 | 当前状态 |
| :--- | :--- | :--- |
| **软件集成** | ANSA IAP 远程控制、MCP 工具、API 检索与环境诊断 | 已实现 |
| **本地工程知识库** | 公式和表格复核、本机 OCR、扫描书分章阅读、按牌号查材料表、PDF 和 Word 正文检索、只读 MCP | [V0.6 使用说明](docs/knowledge-base.md) |
| **前处理自动化** | STEP 拆件、分类、抽中面、厚度与材料赋值、壳网格、批量导出 | 已实现 |
| **连接建模** | 螺栓、焊点、焊缝、胶粘、衬套 | 已实现 |
| **工程质量检查** | 模型快照、实体差异、输入文件回读、属性与材料引用校验、失败隔离 | 已实现 |
| **刚度分析与优化** | 扭转、弯曲、模态工况，料厚灵敏度、叠层壳拓扑优化 | 已实现相关脚本 |
| **优化流程与报告** | 基线一致性检查、候选区域生成、独立加强板重构及 HTML 报告 | G0–G2 已实现；G3 工具链已在副车架上验证 |

## 工程案例

[查看全部公开案例与下载材料 →](showcase/README.md)

### 白车身前处理 · 553 份 CATPart 输入审计

2026-12-27 实测完成 553 份 CATPart 与 1 份 CATProduct 的 SHA-256 复核，并在 ANSA 中确认 540 个目标实例和 13 个连接参考库。案例涵盖 G0–G9 工程门禁、历史批量网格与焊点/胶粘建模实测，以及副车架求解闭环。整车 G2–G8 重建与整车求解验收仍待执行。

[案例说明与数据](showcase/biw-preprocessing/README.md) · [HTML 展示](showcase/biw-preprocessing/index.html) · [PDF 报告](showcase/biw-preprocessing/BIW-Preprocessing-Case.pdf)

![白车身 ANSA 输入几何](showcase/biw-preprocessing/img/01_all_ansa.png)

### 01 · 整车钣金件自动化前处理

从装配几何到独立零件的壳网格文件，支持批量执行、异常隔离及断点续跑。

```text
装配 STEP → 零件拆分与分类 → 中面抽取 → 网格与材料 → 导出回读检查
  ├─ 通过 → 交付 deck
  └─ 失败 → 隔离与人工复核
```

**整车批量测试 · 2026-12-13**

| 测试指标 | 结果 |
| :--- | ---: |
| 输入钣金件 | 389 |
| 通过检查并交付 | **374（96.1%）** |
| 抽中面失败 | 11 |
| 导出回读检查未通过 | 4 |
| 交付壳单元 | 1,560,823 |
| 总耗时（含补跑） | 61 min |
| 单件耗时中位数 | 17 s |
| 单件耗时 P90 | 87.7 s |
| 交付件单连通块 | 374 / 374 |
| 网格边长中位数统计 | 4.89 mm |
| 并行进程数 | 6 |

测试环境为 Windows 10、Xeon E5-2667 v3（8 核 16 线程）、约 64 GB RAM，ANSA 24.1.2。

- 支持项目专用 `.ansa_mpar` 与 `.ansa_qual` 文件。
- 导出前写入厚度及材料属性，并对生成的求解器输入文件进行回读。
- 检查通过后发布交付产物，失败件单独存放。
- 支持几何体积与壳网格等效体积的对照校验。
- 通过任务记录实现补跑和断点恢复。

真实整车 CAD 及项目许可不随仓库分发。以上为既有实测记录，公开合成算例的离线验证范围见 [benchmarks](benchmarks/README.md)。

[查看中面与网格 Skill →](skills/ansa-midsurface-mesh/SKILL.md)

### 02 · 白车身刚度优化工作流

面向 BIW 刚度与质量约束问题，先从料厚灵敏度结果筛选零件，再通过附加壳设计域定位局部加强区域。

```text
G0 基线确认（载荷 · 约束 · 测点 · 初始刚度）
  → G1 料厚灵敏度（单位增重收益 · 候选件排序）
    → G2 叠层壳拓扑（局部附加材料候选布局）
      ├─ 输出 HTML 优化报告
      └─ G3 独立加强板重构与连接复算（工程连接需确认）
```

| 阶段 | 工程输出 | 对应 Skill |
| :--- | :--- | :--- |
| G0 · 基线 | 工况及统一分析口径 | [Workflow](skills/biw-optimization-workflow/SKILL.md) |
| G1 · 筛选 | 料厚灵敏度排序、单位增重刚度收益 | [Thickness sensitivity](skills/biw-thickness-sensitivity/SKILL.md) |
| G2 · 布局 | 密度结果、阈值面积、增重估计 | [Overlay topology](skills/biw-overlay-topology/SKILL.md) |
| 报告 | 独立 HTML 报告、结构化结果 | [Stiffness report](skills/biw-stiffness-report/SKILL.md) |
| G3 · 验证 | 独立壳板、偏置、连接候选、离散连接研究 deck | [Reinforcement patch](skills/biw-reinforcement-patch/SKILL.md) |

G0–G2 工作流设有基线刚度一致性及优化收敛检查。根据 2026-12-17 的记录，叠层壳优化链路曾在 76 分钟内完成 6 轮迭代并收敛。

拓扑密度分布用于生成加强设计候选方案。G3 支持独立节点、法向偏置和离散 RBE2 / CBUSH 接点，并已完成 Class 5 副车架的卡片检查及 SOL 101 集成验证。项目实际接头、装配空间、质量预算与结构收益须逐案核对。

### 03 · 连接自动化建模

| 连接类型 | 有限元表示 | 文档 |
| :--- | :--- | :--- |
| 螺栓 | RBE2 + CBAR | [Bolt](skills/ansa-bolt-connection/SKILL.md) |
| 焊缝 | RBE2、CBAR、CHEXA + RBE3、壳单元 | [Seam weld](skills/ansa-seam-weld/SKILL.md) |
| 焊点 | ACM，CHEXA + RBE3 | [Spot weld](skills/ansa-spot-weld/SKILL.md) |
| 胶粘 | CHEXA + RBE3，依据板间隙处理胶厚 | [Adhesive](skills/ansa-adhesive-connection/SKILL.md) |
| 衬套 | CBUSH / PBUSH + RBE2 | [Bushing](skills/ansa-bushing-connection/SKILL.md) |

连接流程通过几何与网格拓扑信息确定连接位置和参与零件，并对生成的连接及求解器卡片执行相应核查。具体适用条件及工程参数详见各 Skill。


### 04 · 副车架全流程建模与扭转刚度（脱敏展示案例）

重新运行 25 个钣金实例的 5 mm 网格划分，完成焊缝及 21 个独立紧固件孔环接口。最终模型包含 66,214 个壳单元，在 OptiStruct 的 760 N·m 扭转工况中求得 **51,424 N·m/deg**。案例页包含 ANSA 原生几何、网格、连接截图，以及实际位移云图、边界条件和质量校验记录。

[工程案例与数据 →](showcase/subframe-torsion/README.md) ｜ [完整 HTML 展示页（本地浏览器打开）](showcase/subframe-torsion/index.html)

[复现提示词 · 简版与详细版](showcase/subframe-torsion/PROMPTS.md)

[真实案例复盘、修复与验证记录](docs/class5-retrospective-2026-12-26.md)

![副车架扭转位移云图](showcase/subframe-torsion/img/10-displacement.png)

案例页面已隐去零件号、项目代号及本地路径，原始 CAD 和求解文件保留在本地工作目录。

## 技术架构

```text
AI Agent（Codex · WorkBuddy · Claude Code · Cursor）
  ├─ MCP stdio ─▶ MCP Server（工具注册 · 调用管理 · 操作台账）
  │                 └─▶ ANSA IAP Connector ─ 本地 IAP ─▶ ANSA（Python API · 有限元数据库）
  └─ 直接运行 ──▶ 工程 Skills
                     ├─▶ ANSA（Python API · 有限元数据库）
                     └─▶ OptiStruct / 求解器输入文件

ANSA 模型 + 求解器输入文件 ─▶ 工程验证（快照 · 文件回读 · 阶段检查）─▶ 交付文件 · HTML 报告
```

- **Connector**：通过 ANSA 官方 IAP 远程控制协议执行 Python API；现有连接器为 ANSA。
- **Skill**：将可复用的工程方法、脚本、输入输出约定及验证规则组织成独立技能。
- **Verification**：记录操作状态，核对模型与导出结果，并对关键工程步骤建立检查规则。

## 工程验证机制

| 阶段 | 检查内容 |
| :--- | :--- |
| 模型操作 | 操作编号、结果状态、模型快照与差异 |
| 钣金件导出 | 壳单元、节点引用、属性、材料、厚度、边长与连通性 |
| 连接建模 | 连接实体及节点、属性材料关联、适用的几何检查 |
| 刚度优化 | 输入工况口径、基线一致性、响应映射、优化收敛 |
| 失败处理 | 记录异常，隔离未通过检查的产物，对结果未知的写操作进行复核 |

这些规则为工程判断提供依据。网格质量、材料与连接理想化、边界条件和最终求解结果仍需要根据实际项目要求进行验收。

## 工具与写操作安全

ANSA 连接器提供以下五组工具，共 22 个。

| 组 | 工具 |
| :--- | :--- |
| 环境与会话（4） | `ansa_status` · `ansa_launch` · `ansa_attach` · `ansa_shutdown` |
| 模型与文件（4） | `ansa_open` · `ansa_save` · `ansa_export` · `ansa_model_info` |
| 检查与差异（5） | `ansa_snapshot` · `ansa_diff` · `ansa_verify` · `ansa_list_entities` · `ansa_get_entity_values` |
| 网格与界面（4） | `ansa_mesh` · `ansa_screenshot` · `ansa_gui_state` · `ansa_gui_menu` |
| 执行与查询（5） | `ansa_run_python` · `ansa_run_async` · `ansa_job_status` · `ansa_step_history` · `ansa_api_search` |

写操作带 `operation_id` 幂等台账：已成功的操作重试时返回存档结果、不再执行；结果未知（`OUTCOME_UNKNOWN`）时拒绝重试、先回读模型；失败按 `TRANSPORT_FAILED` / `OUTCOME_UNKNOWN` / `SCRIPT_ERROR` 三类处理。每次返回附 `evidence:` 行区分 `transport` / `script` / `model` / `engineering` 四层证据，`engineering` 恒为 `unverified`。

## META 后处理连接器（caeweave-meta）

独立 stdio 服务，驱动本机可见的 **META 原生 GUI**（已验证 24.1.2 和 25.0.0），工程师可随时接管鼠标。10 个工具：`meta_session` / `meta_status` / `meta_open` / `meta_catalog` / `meta_select` / `meta_contour` / `meta_view` / `meta_query` / `meta_animate` / `meta_capture`。

- 首版 P0：OptiStruct OP2 静力/模态；位移（总/分量）/壳 von Mises 云图（`Top and Bottom` / `Top` / `Bottom`，图例、单位、层、平均口径回读）、变形倍率 0×/1×/20×（请求/回读分离，不可读时诚实标 `unverified`）、节点/单元聚焦与适配、极值标注、模态谐波振型 play/pause/stop（起播后采样防串阶）、原生 `Window.save_image` 截图（强制绑定 `model_id`/窗口/工况/结果类型，解码/非空/场景校验 + JSON 边车）。
- 真实回读 + revision + `operation_id` 幂等台账；旧现场请求返回 `STATE_CHANGED`；云图分量/应力面与查询必须一致，否则 `FIELD_MISMATCH`；关闭 MCP 服务后 META 窗口继续存活。
- 安装/注册/演示与逐项验收见 [docs/meta-mcp-validation.md](docs/meta-mcp-validation.md)，使用说明见 [USAGE.md](USAGE.md) §11，选工具规则见 [skills/meta-post/SKILL.md](skills/meta-post/SKILL.md)。
- META 25.0.0 实测：副车架 107 总位移 1.393080 mm @39486、X 分量 0.077460 mm @58236、全壳 Mises 底面 75.054749 MPa @23795（顶面 56.579319 MPa @28725）、66402 对照 51.786430 MPa、模态 108/7 71.11725 Hz 与 109/1 27.608 Hz；30 项交叉核验全过，126/126 输入哈希未变；同一最终代码连续两轮完整 5 场景演示通过（101/101 步、42/42 检查、11/11 截图组，录屏 69.67 s / 71.17 s），故障注入 `rc=1`。ODB 为 P1（当前仅探测，未验收）。

## 快速开始

### 环境要求

| 环境 | 用途 |
| :--- | :--- |
| Python | MCP 服务、脚本与离线测试 |
| Windows + ANSA | 实际前处理与 ANSA API 调用，目标版本为 ANSA 24 系列，实测 24.1.2；其他版本未验证 |
| Windows + META | OP2 静力与模态后处理，实测 24.1.2 和 25.0.0 |
| OptiStruct | 料厚灵敏度、叠层壳拓扑的实际求解 |
| 支持 MCP 的客户端（可选） | 自然语言驱动的工具与技能调用 |

ANSA 与 OptiStruct 需由使用者自行安装并取得相应许可。离线算例不需要商业软件许可。

### 1. 获取项目

```powershell
git clone https://github.com/supergalileo/CAEWeave.git
cd CAEWeave
python -m pip install -r requirements.txt
```

### 2. 体验离线算例

无需启动 ANSA 即可验证合成 mini BIW 示例的工况文件与灵敏度卡片生成。

```powershell
python benchmarks/run_benchmarks.py
python tools/run_offline_tests.py
```

首条命令生成示例求解器输入文件并执行断言，第二条命令运行离线测试套件。该算例不提交实际求解，不生成虚构的灵敏度或优化结果。

### 可选 · 体验本地工程知识库

V0.6 在已有阅读副本上增加公式 LaTeX、扫描表格与跨页续表、低置信度行的多模型对照。使用 `ocr-detail` 生成[本地复核页](docs/knowledge-base.md#公式与表格复核)，保留原始模型读数和原图。

V0.5 支持在本机 CPU 上比较 OCR 模型。先用已复核的材料手册运行 `ocr-test`，再用通过测试的模型运行 `ocr-scans`。打开个人库的 `processed/index.html` 可按章节或关键词查扫描书、核对原页并打开分章 Markdown。详见[本地 OCR 与扫描书阅读](docs/knowledge-base.md#本地-ocr-与扫描书阅读)。

用三个公开样例在本地建立独立的演示库，无需启动 CAE 软件。在仓库根目录运行以下 PowerShell 命令。

```powershell
python -m caeweave_kb --root out/kb-demo init --repo .
Get-ChildItem examples/knowledge/*.json | ForEach-Object { python -m caeweave_kb --root out/kb-demo import-card $_.FullName }
python -m caeweave_kb --root out/kb-demo search "ERROR #2452"
python -m caeweave_kb --root out/kb-demo search "副车架 扭转刚度"
```

示例卡只需导入一次。个人资料请另建库。安装 `python -m pip install ".[knowledge]"` 后可索引 PDF 文字层并检索相关段落。DOCX 可定位到段落和表格行。安装 `.[materials]` 后可单独识别指定手册的表格，按牌号检索并对照原图。`caeweave-kb-mcp` 提供 10 个只读工具，只返回显式授权的资料。详见[知识库配置、正文检索和 MCP 授权](docs/knowledge-base.md)。

### 3. 连接 ANSA 与 AI Agent

运行环境诊断工具，确认 ANSA 安装位置及配置。

```powershell
python ansa_doctor.py
```

按照 [USAGE.md](USAGE.md) 中的操作说明配置 MCP 客户端及 Skill。服务端入口为 [ansa_mcp_server.py](ansa_mcp_server.py)。

配置完成后，可向 Agent 描述任务，例如：

> 读取当前模型并统计壳属性、厚度及材料分布。仅进行只读检查，输出异常清单。

> 根据指定的网格尺寸和质量标准，对选定目录中的钣金件执行中面抽取与网格划分。导出后回读检查，单独汇总失败件。

涉及写入模型或启动任务时，应先确认工作目录、输入模型、工程参数及保存路径。

## 技能目录

| 类别 | Skill |
| :--- | :--- |
| 几何与网格 | [ANSA Midsurface Mesh](skills/ansa-midsurface-mesh/SKILL.md) |
| 白车身前处理编排 | [ANSA BIW Preprocess](skills/ansa-biw-preprocess/SKILL.md) · 实例清点、网格救援、连接集成与工程验收 |
| 连接 | [Bolt](skills/ansa-bolt-connection/SKILL.md) · [Bushing](skills/ansa-bushing-connection/SKILL.md) · [Seam Weld](skills/ansa-seam-weld/SKILL.md) · [Spot Weld](skills/ansa-spot-weld/SKILL.md) · [Adhesive](skills/ansa-adhesive-connection/SKILL.md) |
| 工况生成 | [BIW Stiffness Header](skills/biw-stiffness-header/SKILL.md) |
| 优化 | [Thickness Sensitivity](skills/biw-thickness-sensitivity/SKILL.md) · [Overlay Topology](skills/biw-overlay-topology/SKILL.md) · [Optimization Workflow](skills/biw-optimization-workflow/SKILL.md) · [Reinforcement Patch](skills/biw-reinforcement-patch/SKILL.md) |
| 报告 | [Stiffness Report](skills/biw-stiffness-report/SKILL.md) |
| 后处理 | [META Post](skills/meta-post/SKILL.md) · 驱动 META 原生 GUI 的云图/标注/振型/截图（连接器 `caeweave-meta`） |

## 测试与验证

- [GitHub Actions](https://github.com/supergalileo/CAEWeave/actions) 展示当前离线测试运行状态。
- [测试说明](tests/README.md) 介绍离线测试和实际 ANSA 实例测试的运行方式。
- [离线基准](benchmarks/README.md) 提供公开的合成模型及可复现的卡片生成检查。
- [变更记录](CHANGELOG.md) 记录功能、问题修复和真实环境测试情况。

真实 ANSA 和 OptiStruct 环境的测试需使用对应软件与授权模型。公开离线测试通过并不等同于完成整车工程验收。

## 项目结构

```text
CAEWeave/
├── ansa_mcp_server.py       # MCP 工具服务
├── ansa_iap.py              # ANSA IAP 协议连接
├── ansa_ledger.py           # 写操作状态台账
├── ansa_checks.py           # 模型快照、差异与检查
├── ansa_doctor.py           # 环境诊断
├── meta_mcp_server.py       # META 后处理 MCP 服务（10 个工具）
├── meta_session.py          # META 会话生命周期/任务队列/修订号
├── meta_bridge.py           # 远端控制协议/PNG 校验/窗口截图
├── meta_worker.py           # 运行在 META 内置 Python 的 worker
├── meta_doctor.py           # META 环境诊断
├── caeweave_kb/             # 本地知识库、索引与授权目录
├── kb_mcp_server.py         # 可选的知识库 MCP 服务（10 个只读工具）
├── skills/                  # 工程技能、脚本与参考文档
├── benchmarks/              # 合成模型与离线基准
├── tests/                   # 自动化测试
├── tools/                   # 辅助开发工具
└── docs/                    # 技术文档与实测记录
```

## 开发路线

- [x] ANSA 与 MCP 的软件集成
- [x] 批量前处理与常用连接建模
- [x] 刚度工况生成、料厚灵敏度与叠层壳拓扑优化
- [x] 阶段检查与优化报告
- [x] G3 独立加强板重构与副车架离散接点求解验证
- [ ] G3 整车真实连接方案及工程效果验证
- [ ] 完整的仿真结果自动提取及方案对比
- [ ] HyperMesh 连接器
- [ ] 扩展其他求解器的自动执行能力

计划中的功能尚不能作为现有能力使用。详见 [功能排期](docs/feature-backlog.md) 与 [开发交接说明](HANDOFF.md)。

## 相关文档

| 文档 | 内容 |
| :--- | :--- |
| [USAGE.md](USAGE.md) | 安装、客户端配置、工具使用方式及排障 |
| [HANDOFF.md](HANDOFF.md) | 当前开发状态、约定、限制与待办 |
| [CHANGELOG.md](CHANGELOG.md) | 版本更新、修复及验证记录 |
| [docs/](docs/) | 技术调研、实际工程案例与设计说明 |
| [benchmarks/](benchmarks/README.md) | 合成模型、基准运行及验证边界 |

## License

CAEWeave 采用 [MIT License](LICENSE)。

ANSA、OptiStruct 等第三方商业软件及其资料受各自授权条款约束。仓库不包含第三方商业软件许可或真实车型数据。

---

<div align="center">

**CAEWeave**

让 CAE 工程流程更高效、更可复现、更容易验证。

[GitHub](https://github.com/supergalileo/CAEWeave) · [Issues](https://github.com/supergalileo/CAEWeave/issues)

</div>
