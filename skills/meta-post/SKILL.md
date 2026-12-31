---
name: meta-post
description: 用自然语言驱动 BETA CAE META 原生 GUI 做 CAE 后处理（MCP 连接器 caeweave-meta）。当用户要"打开 META 看结果、显示位移/应力云图、切换工况、标注极值、播放模态振型、保存 META 截图、现场演示后处理"时使用。首版 P0 支持 OptiStruct OP2 静力/模态；ODB 为 P1。
---

# meta-post · META 后处理演示与查询

> 连接器：`caeweave-meta`（stdio MCP，10 个工具）。META 必须是可见 GUI 会话（`meta_post64.bat` 全装版，非 Viewer），同一会话持续运行，工程师可随时接管鼠标。

## 0. 一句话流程

```
meta_session(launch) → meta_open(op2[, units]) → meta_catalog(cases) → meta_select(case)
→ meta_contour(位移/应力) → meta_view(等轴测/适配/倍率/聚焦/零件隔离)
→ meta_query(probe|min|max[, annotate]) → meta_animate(play/pause/stop) → meta_capture
```

- 每个会改变现场的调用给稳定 `operation_id`（同 ID 同参数重放，不重复执行；参数不同报 `ID_CONFLICT`）。
- 依赖当前现场的调用传 `expected_revision`；现场被手动切换后返回 `STATE_CHANGED` + 当前现场，先 `meta_status` 重新同步再继续。
- 自动返回 `status=running + job_id` 的操作（如打开大文件）用 `meta_status(job_id=...)` 取最终结果，不要重复提交。
- 所有数值来自 META 实时回读，`evidence.engineering` 永远是 `unverified`（只证明数据传递，不做强度结论）。

## 1. 工具速查

| 工具 | 关键参数 | 用途 |
|---|---|---|
| `meta_session` | `action=launch\|attach\|detach\|close`, `version`, `port` | 启动/连接/断开/关闭 GUI 会话；close 只允许关闭本服务启动的实例 |
| `meta_status` | `session_id`, `job_id` | 查安装/能力（未连接）或现场：窗口、模型、工况、云图范围、变形倍率、标注、revision |
| `meta_open` | `result_path`, `model_path?`, `units` | 加载 OP2（静力/模态），新文件自动开新 3D 窗口并保留旧模型；重复打开复用 |
| `meta_catalog` | `model_id`, `kind=cases\|steps\|frames\|fields\|parts`, `case_id?`, `cursor/limit` | 列真实工况、模态/帧（频率）、可用字段、零件 |
| `meta_select` | `model_id`, `case_id`, `mode?`（模态）, `field_id?` | 切工况/模态；清理本工具旧标注 |
| `meta_contour` | `field_id=displacement\|stress\|off`, `component`, `position`, `section`, `averaging`, `range` | 位移（magnitude/x/y/z，nodal）或壳 Mises（centroid，top/bottom，取大面，无跨单元平均）；返回图例范围 |
| `meta_view` | `orientation`, `fit`, `deformation_scale`, `edges`, `focus`, `visibility` | 视角/适配/变形倍率（0=未变形）/网格线/聚焦（`node:ID`、`element:ID`）/零件隔离与恢复 |
| `meta_query` | `kind=probe\|min\|max`, `scope`, `entity`, `annotate`, `field_id?`, `component?`, `section?` | 当前场取值/极值；默认跟随当前云图显示的分量/应力面，显式不一致报 `FIELD_MISMATCH`；`annotate=true` 生成带引线标注 |
| `meta_animate` | `action=play\|pause\|stop`, `speed` | 模态振型谐波摆动；pause 定格，play 继续，stop 回参考态 |
| `meta_capture` | `target=viewport\|window`, `name`, `model_id?`, `allow_window_fallback` | 保存真实 META PNG；显式 `model_id` 强制绑定该模型所属窗口与当前工况/结果类型（失配拒绝）；校验解码/非空/场景未变，附 JSON 边车+sha256 |

## 2. 演示节奏（默认连续，约 1.5 s / 热点 3 s）

1. **开场**：`meta_session(launch)` → `meta_open(静力 op2, units="mm,MPa")` → `meta_catalog(kind="cases")` → `meta_view(orientation="isometric", fit=true, edges=false)` → `meta_capture(name="01_model")`。
2. **位移**：`meta_select(case_id="107", field_id="displacement")` → `meta_contour(displacement, magnitude)` → `meta_query(max)` → `meta_view(deformation_scale=1)` 截图 → `meta_view(deformation_scale=20)` → `meta_query(max)` 再核对数值不变 → `meta_query(max, annotate=true)` → `meta_capture` → `meta_view(focus="node:<id>")` 截图 → `meta_view(fit=true)`。
3. **应力**：`meta_view(deformation_scale=0)` → `meta_contour(stress, component="von_mises", position="centroid", section="max_top_bottom", averaging="none")` → `meta_query(max, annotate=true)` → 可 `meta_query(probe, entity="element:<id>")` 核对独立口径参考点 → `meta_view(focus="element:<id>")` 截图 → `fit`。
4. **多工况**：`meta_select 101..107`；每个工况 `meta_contour` 位移 + 应力，必要时 `meta_query(max)`；切工况后 `meta_status` 确认旧标注已清空。
5. **模态**：`meta_open(模态 op2)`（自动新窗口，保留静力窗口）→ `meta_catalog(cases, frames)` → `meta_select(109, mode=1)` → `meta_view(isometric, fit, deformation_scale=10)` → `meta_animate(play, speed=25)` → 约 1.5 s → `pause` 截图 → `play` 约 1 s → `pause` 截图（姿态应不同）→ `stop`（回参考态）→ 换 108/7 同样展示。结束时保留暂停姿态与窗口即可。

- 每步确认 `status=ok` 再继续；`capture` 失败不展示假图。
- **暂停演示**：停止下发后续工具调用并对正在播放的振型调用 `meta_animate(pause)`；**继续**：先 `meta_status` 读现场再继续；**结束**：保留窗口，不调用 close。
- 单独调用工具不需要人为延时；演示脚本只在确认画面更新后停留（约 1.5 s，热点约 3 s，振型至少 2 个周期）。

## 3. 典型对话（可直接照说）

- 看结果：
  > 用 META 打开副车架静力结果，切到 107 工况看总位移，变形放大 20 倍，标出最大位移节点，再保存全景图。
- 应力：
  > 恢复未变形，显示壳单元未平均的 von Mises 应力云图，定位峰值单元并标注，聚焦后回到全景保存截图。
- 模态：
  > 打开模态结果，切到约束模态第 1 阶，播放振型，暂停定格并截图。
- 切换验证：
  > 在 101 到 107 工况之间切换一遍，确认图例数值和工况名同步更新、旧标注消失。

## 4. 口径与约束（P0）

- **位移模长**：三平移分量平方和开方（节点，单位来自 `meta_open units`，未声明时为 `unspecified`）；显示倍率只改绘制坐标，不改数值。
- **应力**：`section=max_top_bottom`（默认）显示 `Stresses,Von Mises,Top and Bottom`（元素质心，CQUAD4/CTRIA3；顶/底各一值，取较大者并记 `layer`）；`section=top|bottom` 显示对应的单面标签。`meta_query` 默认查当前显示面；错层/错分量报 `FIELD_MISMATCH`，先切云图。单元间无平均（`averaging="none"`）。全壳原始峰值与"排除刚性连接邻接壳"峰值是不同统计口径，后者需按独立验收清单/ID 核对，不由本连接器自动筛选。
- **模态**：振型为归一化量（`normalized form`），不得解释为静力位移；频率单位 Hz。当前只显示振型（不叠加标量云图）。
- **单位**：由 `meta_open(units="mm,MPa")` 明确声明并写入模型记录；未知时返回 `unspecified`，禁止按后缀猜。
- **多窗口**：每个结果模型独立 3D 窗口；`meta_select`/`meta_view` 会自动把目标模型/窗口设为活动对象。用户手动旋转的视角在数值查询后保持不变；只有显式 `fit`/`focus`/`orientation` 才改相机。
- **接管与冲突**：用户手动切换工况后，用旧 `expected_revision` 的请求返回 `STATE_CHANGED`，不会把新工况数据和旧标注混用；重新 `meta_status` 取新 revision 即可。
- **截图**：`target="viewport"` 用 META `Window.save_image` 原生 PNG；传 `model_id` 时先等待该模型窗口成为活动页，再按窗口对象截图，写入前后校验 `model_id/window/subcase/mode/function_label`，不符返回 `CAPTURE_TARGET_MISMATCH`；边车 `scene_check` 记录期望/实际。校验签名/CRC/解压/尺寸/非纯色/场景未变；低于 1280×720 标 `low_resolution`。仅 `allow_window_fallback=true` 才降级为窗口截图（`target_actual="window"`）。
- **变形倍率**：`meta_view(deformation_scale=N)` 返回 `requested` 与真实回读；若 META 报 `Varies` 则 `deformation_scale=null`、`evidence.display="unverified"`，不得把请求值当回读；用 1×/20× 实图差异或 `deformation_scale_readback_ok` 判断。
- **动画**：`meta_animate(play)` 会重新选择并锁定原始基态 resultset，随后连续采样校验工况/阶次；偏离即停止复位并报 `ANIMATION_DRIFT`。pause 冻结姿态，play 继续；stop 解锁并复位基态。
- **ODB/其他求解器**：P0 仅对 `.odb` 返回 `ODB_READER_MISSING`（P1 范围）；结果目录/字段结构已为 `instance/step/frame/domain/time/frequency/position/section_point/integration_point` 预留。

## 5. 错误与处理

| code | 含义与动作 |
|---|---|
| `NOT_CONNECTED` / `SESSION_LOST` | 先 `meta_session(launch)` 或重新 `attach`；不要盲目重放写操作 |
| `STATE_CHANGED` | 现场被改（含手动切工况/模型）；读取 `error.details.current_revision` 与现场后显式重选 |
| `FIELD_MISSING` / `POSITION_UNSUPPORTED` | 当前工况无该字段/位置/层不支持；看 `details` 里的候选项，先 `meta_contour(...off)` 或改字段；`model_id` 缺失且无法唯一解析也会报此码 |
| `FIELD_MISMATCH` | 查询的分量/应力面与当前显示的云图不一致；先 `meta_contour` 切到对应分量/面 |
| `SCOPE_UNAVAILABLE` | `scope=visible` 过滤失败（不会退回全模型）；改用 `scope=all` 或修复视图 |
| `CAPTURE_TARGET_MISMATCH` | 指定模型/窗口/工况/结果类型与捕获时现场不符；先 `meta_status` 核对并用 `meta_view`/`meta_select` 恢复后再截 |
| `ANIMATION_DRIFT` | 动画期间工况/阶次偏离目标；已自动停止并复位基态，重新 `meta_select` 后重试 |
| `MODEL_NOT_FOUND` / `MODEL_MISMATCH` | 模型已被关或与结果不匹配；重新 `meta_open` |
| `ID_CONFLICT` / `OUTCOME_UNKNOWN` | 同 `operation_id` 参数不同/结果未知；先 `meta_status` 核实现场再换新 ID |
| `CAPTURE_FAILED` | 返回失败环节与诊断（含 PNG 校验/场景变化/未写文件）；不展示旧图，先确认现场再重试 |
| `ODB_READER_MISSING` / `RESULTS_INCOMPLETE` | P1 待验收；检查转换器与文件完整性，不要改写源文件 |
| `LICENSE_UNAVAILABLE` / `GUI_UNAVAILABLE` / `DIALOG_BLOCKED` | 报告启动日志摘要，恢复桌面/许可后再 `meta_session(launch)` |

## 6. 环境与排障

- 安装：`pip install -e <repo>` 后生成 `caeweave-meta.exe`；或用 `<venv>/Scripts/python.exe <repo>/meta_mcp_server.py`。
- 诊断：`python meta_doctor.py`（找 META 安装、ODB 转换器、MCP SDK、本地配置；0=可用 1=配置要改 2=未找到）。
- WorkBuddy 注册片段见 `USAGE.md` 的 META 章节（键名 `caeweave-meta`）。
- 输出都落在 `<repo>/out/meta/`（运行状态、截图 `captures/`、演示 `demo_*/`、验证 `validation/`），属于本地忽略目录。
