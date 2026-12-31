# META MCP 轻量级后处理连接器 · 开发与验收报告（P0 整改版）

> 版本：2026-12-30（第二轮，针对独立验收报告 8 项整改后复验）
> 适用：Windows 交互桌面 + 外部 Python 3.10+ + BETA CAE META 25.0.0 完整版 GUI
> 交付代码：`meta_mcp_server.py` / `meta_session.py` / `meta_bridge.py` / `meta_worker.py` / `meta_doctor.py`、`skills/meta-post/`、`tests/test_meta_mcp.py`、`tests/test_meta_rework.py`、`tools/meta_demo.py`、`tools/meta_crosscheck.py`、`tools/meta_acceptance_live.py`

## 追加验证 · META 24.1.2（2026-12-31）

在 Windows 和 Python 3.11.9 下，使用独立虚拟环境中的 `caeweave-meta` 入口运行副车架静力与模态 OP2。首轮发现文件打开耗时超过两秒时，轮询结果中的模型编号多嵌套了一层。修正返回格式和操作台账后，重新启动测试会话并通过五个场景的复测。

| 项目 | 实机复测结果 |
| --- | --- |
| 会话与读取 | 回环监听。模型包含 70,589 个节点、70,692 个单元，静力与模态模型分别保留在两个窗口。 |
| 流程核验 | 101 步、42 项检查和 11 组视口截图全部通过。使用 `--no-video`，桌面录制帧数为 0。 |
| 数值复核 | 30 项均通过。107 工况总位移峰值 1.393080 mm，节点 39486。全壳底面 von Mises 峰值 75.054749 MPa，单元 23795。 |
| 模态 | 108 工况第 7 阶为 71.117249 Hz，109 工况第 1 阶为 27.608000 Hz。 |

下文保留 2026-12-30 的 META 25.0.0 验收记录。录屏与故障注入数据仅适用于该轮验证。

## 0. 结论摘要

| 范围 | 结果 |
| --- | --- |
| M0 连通性 | 通过。外部 Python 启动可见 META GUI（官方 `meta_post64.bat -nolauncher -listenport <port>`，`script execute` + 请求/响应文件），端口仅监听回环；官方 `Window.save_image` 生成真实 PNG |
| M1 会话与数据 | 通过。`meta_session/status/open/catalog/select` + 幂等台账 + revision；70589 节点 / 68164 壳单元（总单元 70692）/ 101–107 工况与 108–109 模态（19 阶）目录 |
| M2 GUI 展示 | 通过。位移总/分量云图、应力 `Top and Bottom` / `Top` / `Bottom` 三种口径、变形倍率 0/1/20、聚焦（节点/单元）、极值标注、模态第 7/1 阶与谐波振型动画（play/pause/resume/stop），云图分量/分层与查询严格一致 |
| M3 P0 交付 | 通过。打包入口 `caeweave-meta.exe` **同一最终代码连续两轮**执行完整 5 场景演示：`demo_20261230_230501`、`demo_20261230_230922`，均 **101/101 步骤 ok、42/42 检查通过、11/11 截图组（PNG+JSON）验证通过、0 失败**；故障注入运行 `demo_20261230_230707` 明确 FAIL（`rc=1`）；关闭 MCP 客户端后 META 窗口仍存活可手动操作 |
| 数值核验 | **30 项**交叉核验全部通过：PCH 独立解析 101–107 位移模长与 X 分量、68,164 壳上/下表面 von Mises（顶面峰值 56.579311 @28725、底面 75.054742 @23795、66402 顶/底面）、`results_summary.json`、`modal_frequencies.csv`；位置 ID 全部一致 |
| 输入保护 | `delivery_sha256.json` 126/126 文件 SHA-256 一致，未修改任何算例/结果 |
| 实机附加验收 | A05/A07/A08 + P0-stress / P0-component / P0-focus / P0-capture-binding / P0-animation / P0-scale-evidence **9/9 通过**（`out/meta/validation/acceptance_extra.json`） |
| 离线测试 | 全仓 `tools/run_offline_tests.py` → **48 suites passed / 0 failed**；`tests/test_meta_mcp.py` 40 checks；`tests/test_meta_rework.py` **31 checks**；`tools/check_shadowing.py` 302 files / 0 hit（已含 `out/` 运行时 worker 副本，仅跳过虚拟环境/缓存目录）；`tests/test_no_abs_paths.py` 6/6 |
| 录屏 | `demo_20261230_230501` MP4 实际解码 **69.67 s**；`demo_20261230_230922` **71.17 s**；1280×720 / 12 fps / H.264 / 整片解码通过（脚本运行时间约 108–109 s，**不再把脚本时间当录屏时长**） |
| P1 ODB | **P0 探测完成、P1 未验收**。本机有 Abaqus 2020 与 META 内置 11 个 `abaqusodb2meta_*.exe`（6.14–6.24），但 META 直接打开有效与失败样例均未返回模型/结果，列为待验证；数据结构已预留 |

## 0.1 针对独立验收报告的整改（P0-1 ～ P0-8）

| 编号 | 缺陷（独立验收） | 整改实现 | 复验证据 |
| --- | --- | --- | --- |
| P0-1 | 应力查询 `NameError: constants`；节点/单元聚焦 `utils` 未定义；`meta_query(kind='max')` 无 `model_id` 时报 `rec` 未赋值 | 统一修复 `meta_worker.py` 模块别名（`mconst/mutils`）；恢复被裁剪的 `_elem_coords/_node_coords/_make_annotation`；`meta_query` 未传 `model_id` 时由服务端解析活动窗口唯一模型，无法唯一解析返回结构化 `FIELD_MISSING`（列出候选）并必填校验 | `P0-stress`、`P0-focus` 实机通过；`test_meta_rework.py` 覆盖焦点/无 `model_id` 解析与歧义报错 |
| P0-2 | 指定 `m0` 截图却抓到活动窗口 `m1`（109/1），仍返回 `verified` | `meta_capture` 强制绑定：`model_id` → 所属窗口；等待该窗口成为活动页后，调用该窗口对象 `win.save_image`；写入前校验窗口/模型/工况/模态/结果标签，写入后再校验未变；失配返回 `CAPTURE_TARGET_MISMATCH`，不发布；边车 `model_id/window/scene/scene_check` 记录实测绑定 | `P0-capture-binding`：活动窗口为模态时抓 `m0` → `model_id=m0/window=MetaPost/subcase=107`，与 `m1` 截图哈希不同；`test_meta_rework.py` 覆盖非活动窗口拒绝与预期状态失配 |
| P0-3 | X 分量云图可见时默认查询返回总位移；`section=top` 仍显示 `Top and Bottom`；可见范围过滤异常时退回全模型 | 查询默认从当前 resultset 的 `function_data_label` 推导分量/应力面；显式分量或分层与当前显示不一致返回 `FIELD_MISMATCH`；应力按面加载独立标签 `Stresses,VonMises,Top/Bottom/TopandBottom`，分层读取；`scope=visible` 过滤异常返回 `SCOPE_UNAVAILABLE` 不再退回全模型 | `P0-component`：X 云图默认查询 = 0.07746039 mm @58236（与 PCH 一致），显式 `component=magnitude` 被拒；`P0-stress`：`Top` 云图默认查询 56.579319 MPa @28725，`section=max_top_bottom` 被拒 |
| P0-4 | 静力操作后对 `m1` 直接 `play` 出现串阶（109/6、108/7、暂停 108/9） | `meta_animate(play)` 非续播路径先 `animation off` + `states unlock all`，显式重选原始基态 resultset 并核对 id，再 `states lock current`；服务端起播后连续 4 次采样（0.12 s 间隔）校验目标模型工况/阶次，漂移即停止、解锁、复位并返回 `ANIMATION_DRIFT`；`pause` 偏离预期也停止复位；`stop` 校验恢复到基态 id | 演示 `scene5: cross-window play without re-select re-locks base 108/7 and never drifts` 及 108/7、109/1 稳定性采样检查全部通过；`test_meta_rework.py` 注入 109→109/6 漂移确认会停止并报错 |
| P0-5 | 1×/20×/0× 均报 `verified`，但 `meta_status` 倍率为 `null`、revision 不变 | 倍率请求与回读分开：`deformation_scale_requested` / `deformation_scale`（仅真实回读）/ `deformation_scale_source` / `deformation_scale_raw` / `deformation_scale_readback_ok` / `deformation_display` / `deformation_state`；回读不可用时 `deformation_scale=null` 且 `evidence.display="unverified"` + `evidence_notes`，不再用请求值填充；场景签名纳入 `deformation_scale_requested`，倍率变化必 bump revision；演示额外对比 1×/20× 未标注截图像素哈希证明倍率实际生效 | `P0-scale-evidence` 与 `A08-view-retain` 通过（可读时数值=20 verified；`Varies` 时 null + unverified）；演示 `scale change bumps revision`、`unannotated 20x viewport differs from 1x viewport` 通过；离线 `test_meta_rework.py` 覆盖不可读路径 |
| P0-6 | 演示脚本只汇总显式检查，截图 `LEDGER_ERROR` 仍判通过；录屏时长误报为脚本运行时间 | `tools/meta_demo.py` 重写失败汇总：任何非 `ok` 步骤、检查、产物校验、异常均判整体 FAIL（`rc=1`）；独立校验 11 组 PNG+JSON（可解码、SHA-256 与边车一致、`model_id/requested_model_id` 绑定、`scene_check` 匹配、窗口非空）、MP4 用 ffprobe/ffmpeg 全片解码并记录真实时长/分辨率/fps（不再使用脚本时间）；新增 `--inject-capture-failure` | 注入运行 `demo_20261230_230707`：`rc=1`，`overall: FAIL`，102 步中 1 步失败（`meta_capture` → `MODEL_NOT_FOUND`），尽管 42 检查全过；同一最终代码两轮完整演示 B/C 均 PASS；`test_meta_rework.py` 校验失败汇总逻辑 |
| P0-7 | 需用最终代码连续完成两轮完整演示 | 最终代码未再修改后依次执行 B（`230501`）与 C（`230922`）两轮完整 5 场景 + 录屏 | 两轮均 101 步骤 0 失败、42/42 检查、11/11 产物、30/30 交叉核验；见各 `run.json` |
| P0-8 | 异步任务（截图）进入 `running` 后可能跳过 PNG 校验、发布与台账完成；测试排除项需复核 | `meta_capture` 慢任务登记 `capture_ctx`，`meta_status(job_id)` 对完成的任务执行同一 `_capture_postprocess`（校验/发布/边车/台账）并缓存最终响应；`check_shadowing.py` 取消 `out` 排除（只跳过 VCS/虚拟环境/缓存），`tests/test_no_abs_paths.py` 仅保留需求书记录的显式豁免并断言豁免清单 | 离线 `test_server_capture_async_finalization`：running → `meta_status(job_id)` 发布 PNG+边车、哈希一致、台账 `success`、重复查询不重复发布；`check_shadowing` 302 files / 0 hit；`test_no_abs_paths` 6/6 |

## 1. 架构与文件

```
MCP 客户端（WorkBuddy 等）
  └─ stdio ─ caeweave-meta（meta_mcp_server.py：参数校验 / 台账 / revision / 证据）
               └─ meta_session.py：META 安装发现、GUI 生命周期、单飞任务队列、状态持久化
                    └─ meta_bridge.py：远端控制 socket（长度字节+循环读足）、请求/响应文件、PNG 校验、窗口截图
                         └─ script execute "<runtime>/meta_worker.py::run()" → 同一个可见 META GUI
                              ├─ 官方 meta.* Python API（模型/结果/云图/标注/动画）
                              └─ 会话命令（view / disp scale / grstyle / animation / states lock）
```

- `meta_worker.py` 在 META 内置 Python 3.11.9 中运行，仅用标准库 + `meta`，不 import 仓库代码；每个请求独立目录 `request.json` / `response.json`（`.tmp` + `os.replace` 原子发布），拒绝 `request_id` 不匹配的迟到结果。
- 响应统一为 `status`（`ok/running/error`）+ `session_id/model_id/revision/operation_id/job_id` + `data` + `evidence`（`transport/state/display/engineering`）。`engineering` 永远 `unverified`；`display` 仅在回读可证实时为 `verified`。
- 耗时操作（打开/加载/截图）可先返回 `running + job_id`，用 `meta_status(job_id=...)` 取最终结果；截图异步完成时由 `meta_status` 执行完整校验/发布/台账收尾。
- 启动在带 Job Object 的 MCP 宿主中会通过 Explorer 外的 cmd 包装脚本拉起 META，使其脱离宿主 Job；子进程 stdin 固定 `DEVNULL`。MCP 服务退出仅关闭 stdio 连接，不杀 META。

## 2. META API 实测能力清单（META 25.0.0 / 内置 Python 3.11.9 / Windows 桌面）

| 能力 | 实测接口 / 命令 | 状态与备注 |
| --- | --- | --- |
| 启动可见 GUI | `meta_post64.bat -nolauncher -listenport <port>` | 通过；监听 `127.0.0.1`（scope=loopback） |
| 远端脚本执行 | `script execute "<file>::run()"`；换行发送，1 字节长度再循环读足 | 通过；ack 是无载荷 `0x00`，阻塞到脚本返回；结果只信响应文件 |
| 应用信息 | `meta.session.ApplicationInformation()` | v25.0.0 / 64-bit sn / AMD RX560 / OpenGL 4.6 |
| 模型加载 | `models.LoadModel(win, path, "NASTRAN", "failed", "off")`、`read geom Nastran "<path>"` | 通过；OP2 自带几何 70,589 节点 / 70,692 单元 |
| 多窗口 | `windows.Create3DWindow(name)`、`win.activate()`、`m.activate()`、`win.get_models("all")` | 通过；第二结果开独立 3D 窗口；跨窗口需同时激活窗口与模型；`win.save_image` 必须作用于活动页（非活动页缺云图图例） |
| 结果类型扫描 | `results.DeformationTypesList / ScalarTypesList(..., "read_results_expression")` | 静力：`Displacements,Translational`、`Stresses,VonMises,TopandBottom/Top/Bottom`、`Displacements,Translational,Magnitude/Direction-X/Y/Z`；模态：`Eigenvectors,Translational` |
| 读结果 | `results.LoadDeformations / LoadScalar(model_id, file, deck, "all", expr, "failed", True)` | 通过；**每个状态同时只保留一个标量标签**（新 `LoadScalar` 替换旧标量，形变标签保留）；按需重新加载 |
| 状态列表与切换 | `m.get_resultsets(exclude_generated=True)`、`win.set_current_resultset(m, rs)`、`m.get_current_resultset()` | 通过；必须排除生成态（谐波生成 resultset id） |
| 位移取值 | `m.get_deformations(rs, "all")` / `node.get_deformations(rs)`（`.x/.y/.z/.total`） | 通过；`total` 与 PCH 模长一致，`x` 与 PCH 分量一致 |
| 应力取值（双面） | `Stresses,VonMises,TopandBottom` + `get_centroid_scalar(rs,"all",layer=top/bottom)` | 通过；壳类型 1(TRIA3)/3(QUAD4) 共 68,164；上/下表面分层取值 |
| 应力取值（单面） | `Stresses,VonMises,Top` / `Bottom` + `get_centroid_scalar(rs,"all")` | 通过；单层 resultset（`layers=["one"]`），Top 峰值 56.579319 / 28725，Bottom 峰值 75.054749 / 23795 |
| 云图显示 | `grstyle scalarfringe enable/disable`、`win.show_fringe("scalar")` | 通过；必须显式 enable |
| 云图样式/图例 | `win.get_scalar_limit("min"/"max")`、`win.get_fringe_settings("scalar")`、`win.set_scalar_limits([a,b])` | 通过；命令异步生效，需下一轮 `script execute` 回读 |
| 变形倍率 | `"<model_id>:disp scale <value>"`；回读 `utils.MetaGetVariable("CUR_DEF_SCALE_FACTOR")` | 值可读时返回数值（如 `2.000000E+01`）；多窗口/生成态后可能返回 `Varies`——此时返回 `null` 并标 `unverified`，不伪造 |
| 视角/聚焦 | `view default ...`、`view center`、`view save/delete`、`view set cam,ref,up,ref,front,back,angle,persp`、`get_view_reference_position` | 通过；`_focus_view` 设置后重新读取参考点，误差 ≤1.2e-4（`verified=true`） |
| 标注 | `annotations.CreateEmptyAnnotation(win, text, id)`、`AnnotationById`、`set_node/set_element`、`set_settings`、`DeleteAnnotation` | 通过；按窗口跟踪并清理本工具创建的 id |
| 模式动画 | `animation off` + `states unlock all` → 重选基态并核对 → `states lock current` → `animation forward`；暂停 `animation off`；停止解锁并重选基态 | 通过；起播后 4 次采样阶次/工况保持不变；漂移自动停止复位并报 `ANIMATION_DRIFT` |
| 原生截图 | `win.save_image(path)`（PNG，默认 current_size，白色背景） | 通过；最终演示 2490×1114；PNG 结构校验 + Pillow 二次校验 + 场景/绑定校验 |
| 模态频率 | `Result.frequency`、`mode`、`subcase`、`name` | 通过；108/7 = 71.117249 Hz，109/1 = 27.608000 Hz |
| ODB 读取 | `models.LoadModel(win, "*.odb", "ABAQUS", ...)`、`results.*Types(path, "ABAQUS")` | **未验证**：有效/失败样例均空；见 §6 |

会话命令发现方式：官方示例 + `meta_post.exe` 字符串资源检索命令模板 + 运行时逐条实测；未在文档中猜测参数。

## 3. 副车架真实算例结果（P0）

### 3.1 数值交叉核验

核验脚本：`python tools/meta_crosscheck.py --demo <out>/meta/demo_<stamp>`。
独立参考：直接流式解析 `result/class5_static.pch` 的 `$DISPLACEMENTS`（按 subcase 取三分量模长最大与 X 分量最大）与 CQUAD4/CTRIA3 应力记录（每单元两纤维层 8 值，按平面应力公式 `sqrt(sx² - sx·sy + sy² + 3·sxy²)` 独立计算上/下表面 von Mises），另参考 `results_summary.json`、`modal_frequencies.csv`。
判据：`|META - ref| <= max(abs_tol, |ref| × 0.001)`，位移 0.0001 mm / 应力 0.01 MPa / 频率 0.001 Hz；极值位置要求节点/单元 ID 一致。**30 行全部通过**（`out/meta/validation/crosscheck_demo_20261230_230922.md/.json`），摘要：

| 项 | META 实测 | 独立参考 | 绝对误差 | 位置 | 结果 |
| --- | ---: | ---: | ---: | --- | --- |
| 107 总位移最大 | 1.393080354 mm | 1.393080380 mm (PCH) | 2.6e-8 | 节点 39486 | PASS |
| 101 总位移最大 | 36.791370392 mm | 36.791374 mm (PCH) | 3.2e-6 | 节点 28954 | PASS |
| 102–107 总位移最大 | 见交叉表 | PCH / summary | ≤ 3.2e-6 | 节点逐一一致 | PASS |
| 107 X 分量最大 | 0.077460393 mm | 0.07746039 mm (PCH) | 3e-9 | 节点 58236 | PASS |
| 107 全壳 von Mises 底面峰值 | 75.054748535 MPa | 75.054741909 MPa | 6.6e-6 | 单元 23795（bottom；top 8.408575） | PASS |
| 107 全壳 von Mises 顶面峰值 | 56.579319000 MPa | 56.579311168 MPa | 7.8e-6 | 单元 28725（top） | PASS |
| 66402 单元上/下表面（仅按 ID 探针，对照口径） | 35.567527771 / 51.786430359 MPa | 35.567528 / 51.786433 MPa | 6.7e-7 / 3.0e-6 | 单元 66402 | PASS |
| 108 模态 7 频率 | 71.117248537 Hz | 71.117250 Hz | 1.5e-6 | — | PASS |
| 109 模态 1 频率 | 27.607999802 Hz | 27.608000 Hz | 2.0e-7 | — | PASS |

> 口径说明：应力为元素质心（`position="centroid"`）、单元间无平均（`averaging="none"`）；`section=max_top_bottom` 表示上/下两面分别求值后取较大者并记录 `layer`，`section=top/bottom` 使用 META 独立单面标量标签显示并查询，查询必须与当前显示面一致。**原始全壳峰值 75.05 MPa / 23795 与"排除刚性连接邻接壳"后的 51.786 MPa / 66402 是两种统计口径**；P0 默认返回原始全壳口径，筛选口径仅以显式单元 ID 探针做交叉核验，不冒充自动筛选字段。

### 3.2 性能（`out/meta/demo_20261230_230922/run.json`）

| 操作 | 次数 | 中位 | 最大 | 说明 |
| --- | ---: | ---: | ---: | --- |
| 冷启动 GUI（Explorer 包装，打包入口） | 2（B/C） | ~10 s | ~21 s | ≤ 90 s ✓ |
| `meta_open` 静力/模态 OP2 | 2 | 1.0–1.2 s | 1.2 s | ≤ 300 s ✓ |
| `meta_select` 热切换 | 11 | ≤ 0.5 s | — | 含后续云图+查询合计 < 1 s |
| `meta_contour`（含按需加载/切换面） | 26 | ~0.4–0.6 s | < 1 s | — |
| `meta_query` | 16 | ~0.15–0.3 s | < 0.5 s | — |
| `meta_capture` 原生 PNG | 12（含 1 张临时倍率对照） | ~0.4 s | < 0.6 s | 单次 ≤ 5 s ✓ |
| 脚本总时长 | 2 | 108–109 s | — | 5 场景 + 全部查询/截图/聚焦，含演示停顿 |
| 录屏 MP4 实际解码时长 | 2 | 69.67 / 71.17 s | — | 与脚本时长分别记录，不再混用 |

### 3.3 截图与录屏（最终两轮演示）

- 演示 B `out/meta/demo_20261230_230501/`：`run.json` 101/101 步骤、42/42 检查、11/11 产物、`all_passed=true`；MP4 **69.67 s**（1280×720、12 fps、H.264、整片解码通过，2,500,902 B）。
- 演示 C `out/meta/demo_20261230_230922/`：`run.json` 101/101 步骤、42/42 检查、11/11 产物、`all_passed=true`；MP4 **71.17 s**（1280×720、12 fps、H.264、整片解码通过，2,457,912 B）。
- 注入运行 `out/meta/demo_20261230_230707/`：`--inject-capture-failure` 故意让一次截图请求 `m999` 失败，**整体 FAIL、`rc=1`**（102 步 1 失败），证明失败判定有效。
- 11 张原生截图（2490×1114）+ 同名 `.json` 边车：全部通过 PNG 结构/CRC/解压/尺寸/非空、SHA-256 与响应/边车一致、`model_id/requested_model_id` 一致、`scene_check.matched/state_unchanged=true`、窗口非空。边车记录 `scene.model_id/window/target(subcase,mode,function_label,scalar_labels,deformation_labels,layers)/scalar_limits/fringe_style` 与 `scene_check.expected/captured_*`。
- 演示覆盖：`Top and Bottom` 全壳峰值与标注（23795/75.0547）、`Top` 单面峰值（28725/56.5793）、66402 双面探针、X 分量默认查询（58236/0.077460）、节点 39486 与单元 23795 聚焦及 `verified` 相机参考点、1×/20× 未标注截图差异、20× 标注、101–107 图例/数值/标注清理、108/7 与 109/1 动画稳定性、跨窗口直接 `play` 自动重新锁定基态无串阶、暂停/继续/停止复位。
- 最终窗口保留：演示与附加验收后 META 以可见最大化窗口停在模态 109 第 1 阶暂停姿态（会话 `s19`），静力窗口 `MetaPost`（107 工况）仍在；服务进程退出后 META 仍存活可继续手动操作。
- 历史问题说明：首次交付的 `demo_20261230_220155` 中截图 `LEDGER_ERROR` 漏判、旧报告把脚本运行时间 86 s 当作录屏时长（实际 56 s）——这两项已按 P0-5/P0-6 整改并重做，旧演示结论不再作为验收依据。

## 4. WorkBuddy / MCP 验收清单（A01–A10 / B01）

| 项 | 结果 | 证据与说明 |
| --- | --- | --- |
| A01 启动/重复启动/状态 | **通过（实机）** | 打包入口 launch：`owner=owned`、`version=25.0.0`、loopback、window_id/最大化；`meta_status` 返回窗口/模型/工况/倍率来源/标注/revision；重复 launch 复用；B/C 均冷启动成功 |
| A02 OP2 加载与目录 | **通过（实机）** | `class5_static.op2` 自带几何：70,589 节点 / 68,164 壳 / 总单元 70,692；101–107 与 108（10 阶）/109（9 阶）目录；输入 SHA-256 126/126 一致 |
| A03 107 总位移 1×/20×/聚焦 | **通过（实机）** | 1×/20× 均 1.393080354 mm @39486；X 分量 0.077460393 @58236；倍率请求/回读分离（可读时 20.0 verified，不可读时 null + unverified）；1×/20× 未标注截图哈希不同；节点/单元聚焦参考点误差 ≤1.2e-4 且 `verified=true`，可 `fit` 恢复全景 |
| A04 全壳 Mises 与分层 | **通过（实机）** | 默认（Top and Bottom）峰值 75.054749 MPa @23795 bottom（top 8.408575）；探针 66402 = 51.786430（top 35.567528 / bottom 51.786430）；切换 `section=top` 显示 `Stresses,Von Mises,Top`，默认查询 56.579319 @28725；错层/错分量查询 `FIELD_MISMATCH` |
| A05 切 101 再手动回 107 + 旧版本查询 | **通过（实机）** | 101 总位移 36.791370 mm @28954；绕过 MCP 切回 107 后旧 `expected_revision` 返回 `STATE_CHANGED`，重新 `meta_status` 后读数正确 |
| A06 模态与动画 | **通过（实机）** | 109/1 = 27.608000 Hz，108/7 = 71.117249 Hz；独立窗口保留静力；108/7、109/1 play 后 4 次采样阶次/工况不变；静力操作后跨窗口直接 play 自动重新锁定基态（不串阶）；暂停/继续/停止复位通过 |
| A07 截图有效性/失败注入/错场 | **通过（实机+离线）** | 两轮 22 张原生 PNG（11×2）全部通过校验；`model_id=m0` 在模态窗口活动时截图绑定 `m0/MetaPost/107`，与 `m1` 截图哈希不同；`target=window` 路径通过；离线注入假成功、纯黑、截断、错格式、缺失、过小、场景变化、错场状态失配全部拒绝且保留历史图；异步截图经 `meta_status(job_id)` 仍完成校验与发布 |
| A08 相机/状态证据/断连/幂等/外部分离 | **通过（实机+离线）** | 查询不改变视角（截图哈希一致）；`verified` 仅在真实回读满足时给出（倍率不可读时 `unverified` + notes；旧版本仍拦 `STATE_CHANGED`）；同 `operation_id` 重放不触达 META、异参 `ID_CONFLICT`；外部 attach/detach 后 META 存活（`attach_detach.json`）；`meta_query` 无 `model_id` 可靠解析活动模型，歧义时结构化报错 |
| A09 打包安装、两个 MCP、两次连续完整演示、关闭后仍可操作 | **通过（实机）** | venv 安装生成 `out/meta-venv/Scripts/caeweave-meta.exe`（editable 指向源码）；**同一最终代码**连续两轮完整 5 场景：B `230501`、C `230922` 均 101 步/42 检查/11 产物全过；注入运行 `230707` 正确判 FAIL（rc=1）；两次客户端退出后 META 均保持运行；并发两个 MCP 连接同一端口仍为已知单控制流限制（顺序使用正常） |
| A10 P0 ODB 探测 | **通过（探测结论）** | `out/meta/odb_probe/`：META v25 识别 11 个转换器 6.14–6.24；有效完成样例 `Job-1.odb`（120,466,000 B）与失败样例 `std_inst.odb`（160,664 B）均 `read geom Abaqus`/类型扫描/LoadModel 为空；`meta_open('.odb')` 返回 `ODB_READER_MISSING`，未宣称 ODB 支持 |
| B01 P1 ODB 完整验收 | **未开展（P1）** | 待可读 ODB 样例或修复转换器/读取环境；预留字段与接口见 §6 |

实机附加验收（`tools/meta_acceptance_live.py`，9 项全过，见 `out/meta/validation/acceptance_extra.json`）：A05、A07-window、A08-view-retain、P0-stress、P0-component、P0-focus、P0-capture-binding、P0-animation、P0-scale-evidence。

## 5. 测试

- `tests/test_meta_mcp.py` → **40 checks / 0 failed**（协议/桥接/PNG/假成功/台账/修订签名/清洗）。
- `tests/test_meta_rework.py` → **31 checks / 0 failed**（无 META，用 fake `meta.*` 与 fake manager）：
  - worker：标签解析与字段映射、显示分量跟随、错分量/错分层拒绝、双面/单面应力取值、焦点相机回读、截图窗口绑定与错场拒绝、`Varies` 倍率回读不可用；
  - server：无 `model_id` 解析与歧义结构化报错、倍率不可读 → `unverified` 且不回填请求值、异步截图任务收尾（校验/发布/边车/台账/缓存）、动画漂移检测与清理；
  - 演示：失败步骤汇总、截图组缺失判定。
- 全仓回归：`tools/run_offline_tests.py` → **48 passed / 0 failed**（40.5 s）。
- 遮蔽检查：`tools/check_shadowing.py` → **302 files / 0 hit**（**已取消 `out` 排除**，包含运行期 `out/meta/_runtime/*/meta_worker.py`；仅跳过 `.git/venv/__pycache__/build/dist` 与带 `pyvenv.cfg` 的虚拟环境）。
- 绝对路径守卫：`tests/test_no_abs_paths.py` → **6/6**（需求设计书作为人工提供的原始输入记录显式豁免并断言清单）。
- 输入哈希：`out/meta/validation/input_sha256_check.json` → 126/126 match。

## 6. Abaqus ODB 调查与 P1 预留

- 本机发现：META 25.0.0 `external/win64/abaqusodb2meta_6.14-0 … 6.24-1_x86_64.exe` 共 11 个；Abaqus 2020 已安装；`<local-abaqus-dir>/` 下多个已完成算例可作样例（`shaper-strainrate/Job-1.odb`、`tc/*` 等），`std_inst.odb` 对应输入处理失败（`.log` 与 `.dat`）。
- 实测：`read geom Abaqus "<work>/Job-1.odb"` 返回 0 且不新增模型；`results.DeformationTypes/ScalarTypes/VectorTypes(path,"ABAQUS")` 返回 `[]`；`models.LoadModel(...,"ABAQUS",...)` 返回 `None`。失败样例同样为空。转换器 exe 在 Git Bash 下缺 CRT DLL，经 cwd/系统加载可运行但无公开命令行帮助，需进一步确认 META 调用约定/环境变量——列为 P1 待验证，不作为 P0 阻塞。
- 服务行为：`meta_open` 对 `.odb` 明确返回 `ODB_READER_MISSING`；不使用历史截图/参考表伪造结果。
- 数据结构预留（catalog 已按 step/frame/case/mode/frequency/time 输出；P1 将补充）：
  - `instance`（部件实例 ID/名，重复节点号按实例消歧）、`domain`（NODAL/ELEMENT）、`position`（NODAL/CENTROID/INTEGRATION_POINT/CORNER）、`section_point`（壳截面点 1..N）、`integration_point`、坐标系、`step_name`、`frame`、`time/frequency`。
  - 错误码：`ODB_READER_MISSING` / `ODB_VERSION_UNSUPPORTED` / `RESULTS_INCOMPLETE`；转换只写独立工作目录，不改源文件。
- P1 验收（B01）需：至少两步多帧 + 多实例 + 壳截面点应力，与 `odbAccess`/Viewer 参考值逐项对照；当前无已验证可读 ODB，**不签收**。

## 7. 已知问题与后续规划

1. **本机 META 用户配置膨胀（已现场处置）**：`%USERPROFILE%/.beta/META/version_25.0.0/default/gui/META.xml` 曾膨胀到 348 MB（183,070 个 `<VRSettings/>`），导致启动内存暴涨不监听；已备份到 `%USERPROFILE%/.beta/META/backup_corrupt_20261230/` 并由 META 重建默认配置。后续若启动卡死先查该文件大小。
2. **META 单个远端控制流**：同一监听端口同一时刻只稳定服务一个控制连接；两个 MCP 进程并发连接会有一方失败（顺序启动/单控制器正常）。
3. **Job Object 宿主**：MCP 客户端把 server 放进 Job；server 通过 Explorer 包装脚本拉起 META 脱离 Job。
4. **变形倍率回读**：`CUR_DEF_SCALE_FACTOR` 在干净单窗口会话中可读数值（如 20 → `20.0`），多窗口/谐波生成态/多次切换后可能返回 `Varies`；此时接口返回 `deformation_scale=null`、`deformation_scale_source="unavailable"`、`evidence.display="unverified"`，请求值只记在 `deformation_scale_requested`，不冒充回读。倍率实际生效由 1×/20× 截图像素差异与 revision 变化佐证。
5. **云图标量替换语义**：META 每个状态只保留一个标量标签；切换位移分量/应力面会在 META 侧重新 `LoadScalar`（约 0.2–0.5 s），这是 META 原生行为。
6. **图例与查询极值差异**：104–106 工况 META 自动图例最大值与节点查询峰值相差 0.0012–0.0079 mm（<0.1%，在需求容差内，PCH 独立复核以查询峰值为准）；跨软件结论仍以 `meta_query` 极值与 PCH 对照为准。
7. **模态标量云图**：P0 模态只显示归一化振型 + 频率，不叠加标量云图。
8. **标注位置启发式**：相对指针像素偏移（默认左侧 260 px，靠近左缘自动翻到右侧），极端缩放/边角可能需手动拖动。
9. **刚性邻接筛选应力**：未自动实现邻接壳筛选口径，仅显式单元 ID 探针核对 66402；正式强度结论仍需工程评审。
10. **ODB**：P1 待做（见 §6）。
11. **单位**：来自 `meta_open(units="mm,MPa")` 显式声明；不解析求解器文件单位，未知返回 `unspecified`。
12. **外部实例**：`attach` 仅握手显式端口；`close` 拒绝外部实例；`detach` 断开保留窗口（已实测）。
13. **动画采样范围**：漂移判定只针对目标模型工况/阶次（避免其他窗口 META 瞬时状态刷新造成误报）；目标模型连续 4 次采样偏离即停止、解锁、复位并报 `ANIMATION_DRIFT`。
14. **窗口捕获**：`target=window` 捕获整个 META 窗口，需目标模型所在页为活动页；若 `model_id` 指定而活动页不匹配则拒绝（`CAPTURE_TARGET_MISMATCH`）。

## 8. 复现命令（`<repo>` / `<venv>` / `<case>` / `<out>` 为占位符）

```bash
# 1) 安装（含 caeweave-meta 入口）
python -m venv <venv>
<venv>/Scripts/python.exe -m pip install -e <repo> Pillow
<venv>/Scripts/python.exe <repo>/meta_doctor.py          # 0=可用
<venv>/Scripts/python.exe <repo>/tests/test_meta_mcp.py
<venv>/Scripts/python.exe <repo>/tests/test_meta_rework.py

# 2) 完整 5 场景演示 + 录屏（真实 MCP stdio，打包入口）
<venv>/Scripts/python.exe <repo>/tools/meta_demo.py \
    --case-root <case>/caseModel/SubFrame/out \
    --server-exe <venv>/Scripts/caeweave-meta.exe

# 3) 故障注入：故意失败一次截图，整体必须 FAIL 且 rc=1
<venv>/Scripts/python.exe <repo>/tools/meta_demo.py --no-video --inject-capture-failure \
    --server-exe <venv>/Scripts/caeweave-meta.exe

# 4) 数值交叉核验（PCH 双面应力/位移模长/X 分量 + results_summary + modal_frequencies.csv）
<venv>/Scripts/python.exe <repo>/tools/meta_crosscheck.py --demo <out>/meta/demo_<stamp>

# 5) 实机附加验收（A05/A07/A08 + P0 回归 9 项，并恢复最终展示姿态）
<venv>/Scripts/python.exe <repo>/tools/meta_acceptance_live.py

# 6) 全仓回归 / 静态检查
<venv>/Scripts/python.exe <repo>/tools/run_offline_tests.py
<venv>/Scripts/python.exe <repo>/tools/check_shadowing.py
<venv>/Scripts/python.exe <repo>/tests/test_no_abs_paths.py
```

WorkBuddy MCP 注册（键名 `caeweave-meta`；已在本机 `%USERPROFILE%/.workbuddy/mcp.json` 注册并备份原文件）：

```json
{
  "mcpServers": {
    "caeweave-meta": {
      "command": "<venv>/Scripts/caeweave-meta.exe",
      "args": [],
      "env": { "META_POST_HOME": "<META_POST_HOME>" }
    }
  }
}
```

最终本机现场：会话 `s19`，META 25.0.0 可见最大化窗口，活动窗口 `MetaPost_1` 停在模态 `SUBCASE 109 MODE 1`（27.608 Hz）暂停姿态；`MetaPost` 窗口保留静力 `SUBCASE 107` 位移云图（`Displacements,Translational,Magnitude`，倍率请求 0=未变形显示）；两轮演示与截图边车见 `out/meta/demo_20261230_230501/` 与 `out/meta/demo_20261230_230922/`，运行状态/日志在 `out/meta/_runtime/` 与 `logs/meta_server.log`。
