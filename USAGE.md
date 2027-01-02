# 使用文档 · CAEWeave

CAEWeave（智能 CAE 工作流自动化工具集 / AI-Powered CAE Workflow Automation）的操作手册。
ANSA 连接器提供 22 个前处理工具，META 连接器提供 10 个后处理工具，本地工程知识库提供 10 个只读查询工具。三个服务独立运行，可按需要安装和配置。14 个技能说明了各类工程任务的执行与核查流程。

- 前处理使用 Windows 和 ANSA 24 系列，已验证 24.1.2。其他 ANSA 版本需单独验证。
- 后处理环境、安装和工具见第 11 节。
- 公式与表格复核、低置信度行多模型对照、本机 OCR 测试与扫描书阅读、按牌号查材料参数、PDF 页、DOCX 段落和表格行定位及 MCP 授权见[本地工程知识库指南](docs/knowledge-base.md)。
- 许可为 MIT。

---

## 0. 这套东西现在能做什么

| 层 | 覆盖 | 不覆盖 |
|---|---|---|
| MCP 工具 | 启停/连接、跑任意 ANSA Python、开存导出、网格、实体查询、异步长任务、截图、**模型快照与差异**、**结构自检** | 不替你做工程判断 |
| `ansa-midsurface-mesh` | 薄壁件抽中面 → 划壳网格 → 批处理 → 交付表 | 体网格 |
| `ansa-biw-preprocess` | 整车 CAD 实例清点、范围与位姿核对、网格异常分流、连接累计集成和验收编排 | 专用实体网格和自动工程定型 |
| `ansa-bolt-connection` | 螺栓实体 → 2 RBE2 + 1 CBAR(PBARL ROD) | 焊接螺母等组合件 |
| `ansa-bushing-connection` | 橡胶衬套 → 2 RBE2 + 1 CBUSH/PBUSH（零长度或真实长度，K1..K6 自动算） | 橡胶本体的超弹/频变特性 |
| `ansa-seam-weld` | 焊道管 → seam line → **RBE2 / CBAR / 实体 CHEXA+RBE3 / 四边形共节点** 四种表示 | 点焊、胶接、包边（尚未做） |
| `ansa-spot-weld` | 焊点库 → 每点实测层数（2T/3T/4T/5T）→ **ACM：CHEXA + RBE3**，建不出的点 RBE2 兜底 | 胶接、包边 |
| `ansa-adhesive-connection` | 胶带面 → 两侧选板 → **adhesive：CHEXA + RBE3**，胶厚 = shell gap，按胶型（结构胶/胶块/隔震胶）分 part | 胶的失效/内聚单元 |
| `biw-stiffness-header` | 白车身 bulk deck → VTD-DS-071 扭转 / 弯曲 / 模态三工况头文件（optistruct/nastran 两种格式），RBE2 座点自动抓取 + 俯视图确认 | 刚度值计算与评价（按规范 §4.1 自己做） |
| `biw-thickness-sensitivity` | OptiStruct SOL 200 DSA → `.sens` 排序、+10 %/−10 % 方案、Markdown 报告 | 不与 ANSA 交互（纯求解器侧） |
| `biw-overlay-topology` | 候选钣金件复制一层（共用原节点、T0=0）作附加材料设计域，体积分数约束下最小化柔度；`.dens` 出密度分布与 K 曲线 | 真实连接方案增益 |
| `biw-optimization-workflow` | `plan.json` 冻结工况、G1 选件、G2 出叠层配置、基线与收敛门禁 | FE 建模及求解执行 |
| `biw-reinforcement-patch` | G0/G2 及密度场 → 独立加强板网格、法向偏置、候选连接点、离散 RBE2 或已标定 CBUSH | 真实工艺与装配空间自动确认 |
| `biw-stiffness-report` | 前处理及 G0–G2 结构化产物 → 可追溯 HTML 报告 | 原始求解文件解析及工程性能验收 |
| `meta-post` | 在 META 中查看 OP2 结果、切换工况、查询极值、播放振型并截图 | ODB 验收与强度判定 |

14 个技能各自带 `SKILL.md`，部分还提供 `scripts/` 下的辅助脚本。
细节看技能目录，本文只讲怎么装、怎么验、怎么排错。

---

## 1. 先确认三件事

| 检查项 | 怎么查 | 期望 |
|---|---|---|
| ANSA 安装路径 | 资源管理器里找到 `ansa64.bat` 所在目录 | 形如 `<盘>:\Program Files\BETA_CAE_Systems\ansa_vXX.X.X` |
| Python | `python --version` | 3.10+（3.13 实测可用） |
| MCP 客户端 | WorkBuddy / Claude Code / Cursor 任一 | 支持 stdio 型 MCP 服务 |

下文用 `%ANSA_HOME%` 代指 ANSA 安装目录，`%REPO%` 代指本包解压目录，**替换成自己的实际路径**。

---

## 2. 装 MCP 服务

### 2.0 不知道 ANSA 装在哪：先跑 doctor

```bash
python ansa_doctor.py              # 人类可读报告 + 可粘贴配置
python ansa_doctor.py --json       # 机器可读
python ansa_doctor.py --local-only --root <目录>   # 只扫指定目录
```

它按 `ANSA_HOME` → 注册表 `BETA_CAE_Systems` → `PATH` → 各盘 `BETA_CAE_Systems\ansa*`
→ `mcp.json` 里 `ansa` 条目的 `ANSA_HOME` 的顺序找 `ansa64.bat`，列出所有版本（新版本在前，
缺 `ansa64.bat` 的标 BAD），再检查条目本身：命令、脚本路径、`ANSA_HOME` 是否有效。
`ANSA_HOME` 只在真的有 `ansa64.bat` 时才算数，所以指错的旧值不会让报告说「没装 ANSA」。
退出码 0 = 可直接用；1 = 找到 ANSA 但配置要改；2 = 没找到 ANSA。

它只读不写，不会改你的配置——打印出的片段要你自己粘。

### 2.1 建虚拟环境

```bat
cd /d %REPO%
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

`requirements.txt` 只有运行依赖：`mcp>=1.2.0,<3`；开发与 CI 使用 `pip install ".[dev]"`。
国内网络装不上时加镜像：`-i https://mirrors.aliyun.com/pypi/simple --trusted-host mirrors.aliyun.com`。

### 2.2 写 MCP 配置

WorkBuddy 在 `%USERPROFILE%\.workbuddy\mcp.json`（Claude Code 是 `.mcp.json`，Cursor 是 `%USERPROFILE%\.cursor\mcp.json`）。
合并进 `mcpServers`，**不要覆盖已有服务**：

```json
{
  "mcpServers": {
    "ansa": {
      "command": "%REPO%\\.venv\\Scripts\\python.exe",
      "args": ["%REPO%\\ansa_mcp_server.py"],
      "env": { "ANSA_HOME": "%ANSA_HOME%" }
    }
  }
}
```

`command` 必须是**绝对路径**并双反斜杠转义。

### 2.3 验证

让 agent 调 `ansa_status`：`connected: false` 是正常的（还没启动 ANSA）；
能返回版本号就说明协议层通了。再调 `ansa_launch`，通常 10–20 秒后 `connected: true`
（量级参考 README 的实测性能表：gui 12.8 s、batch 4.0 s）。

### 2.4 多版本切换

先做完 2.2（脚本是读改写已有的 `%USERPROFILE%\.workbuddy\mcp.json`，没有这个文件会报错），然后：

```bash
python tools\switch_ansa.py            # 只列出本机装了哪几个 ANSA
python tools\switch_ansa.py 24.1.2     # 按版本号切
python tools\switch_ansa.py 2          # 或按列表里的序号
```

它只改 `ansa` 服务的 `ANSA_HOME`，其他配置一律保留。用 Claude Code / Cursor 的得手动改
各自配置文件。改完**必须重开 MCP 会话**。

### 2.5 以包的形式安装（可选）

```bash
pip install .                       # 在 clone 目录里
caeweave-doctor                    # 控制台脚本（= ansa-mcp-doctor，两个名字都在）
caeweave                           # 启动 stdio 服务（= ansa-mcp）
```

`ansa-mcp` / `ansa-mcp-doctor` 是**兼容别名**，老配置和脚本不用改。

或直接从 Git 跑（不落地安装）：

```bash
uvx --from git+https://github.com/supergalileo/CAEWeave caeweave-doctor
```

包安装包含 Python 模块、技能、辅助工具和 API 索引。索引可通过环境变量覆盖或从仓库重建：

```bash
set ANSA_API_INDEX=<repo>\tools\ansa_api_index.json
python tools\build_api_index.py
```

---

## 3. 装 Skill

一条命令把 14 个技能同步到 agent 的 skill 目录（不指定就用 WorkBuddy 的技能目录）。包安装后使用 `caeweave-sync-skills --dest <agent目录>`，并用 `--check` 检测漂移。clone 方式如下：

```bat
python tools\sync_skills.py              :: 复制 + 清理仓库里已删除的旧文件
python tools\sync_skills.py --check      :: 只比对，有漂移返回 1
python tools\sync_skills.py --dest <其它 agent 的 skill 目录>
python tools\sync_skills.py --install-hook   :: 装 pre-push 钩子，推送前自动同步
```

目标目录也可以用环境变量 `ANSA_SKILLS_DIR` 指定，优先级：`--dest` > `ANSA_SKILLS_DIR` > WorkBuddy 默认。

| 技能 | 目录 |
|---|---|
| 中面网格 | `skills\ansa-midsurface-mesh\` |
| 白车身前处理编排 | `skills\ansa-biw-preprocess\` |
| 螺栓 | `skills\ansa-bolt-connection\` |
| 焊缝 | `skills\ansa-seam-weld\` |
| 焊点 | `skills\ansa-spot-weld\` |
| 胶粘 | `skills\ansa-adhesive-connection\` |
| 衬套 | `skills\ansa-bushing-connection\` |
| 刚度/模态工况头文件 | `skills\biw-stiffness-header\` |
| 料厚灵敏度 | `skills\biw-thickness-sensitivity\` |
| 叠层壳拓扑优化 | `skills\biw-overlay-topology\` |
| 刚度优化编排 | `skills\biw-optimization-workflow\` |
| G3 加强板重构 | `skills\biw-reinforcement-patch\` |
| 刚度优化报告 | `skills\biw-stiffness-report\` |

**别手工复制。** 12-08 的 class5 全链路跑在 `~/.workbuddy/skills/` 的旧快照上
（seam-weld 停在 11-21、midsurface 停在 12-05），把仓库 12-07 已修的两个 bug
重新发现了一遍，白丢一天。`sync_skills.py` 只处理仓库中的技能目录，其他技能不动；
`--check` 可以随时确认安装副本与仓库是否一致。

`SKILL.md` 的 `description` 会自动触发——说「抽中面划 5mm 网格」「建螺栓连接」「这几根焊缝连起来」「建一个衬套连接」时 agent 会加载对应技能。
装完**新开一次会话**才会出现在技能列表里。

---

## 4. 动手之前：先学会验模型

这三个工具是新增的核心，原因是过去每次改动都靠临时写循环去数，**漏过事**：
某个焊缝模式把 1 971 个板单元悄悄改挂到新属性上，单元总数一个没变，直到有人手写快照才发现。

| 工具 | 作用 | 实测 |
|---|---|---|
| `ansa_snapshot(name)` | 记下单元数、单元→属性、属性表 | 63 338 壳 + 2 252 RBE2，秒级 |
| `ansa_diff(name)` | 与快照比对：增/删/**改属性** | 故意改 3 个壳的属性，精确报出 3、增删均 0 |
| `ansa_verify(checks_wanted)` | 结构自检 | 见下 |

`ansa_verify` 的可选检查：

| 检查 | 内容 | 63 000 壳耗时 |
|---|---|---|
| `counts` | 实体普查（总是执行） | 瞬时 |
| `props` | 没被任何单元使用的属性 | 瞬时 |
| `mats` | 属性 MID 找不到 MAT1（求解器会拒） | 瞬时 |
| `rbe` | RBE2/RBE3 节点数 < 2（焊不上） | 瞬时 |
| `free` | 没被任何单元或刚体引用的节点 | **0.6 s**（65 446 节点，结果 0） |
| `quality` | 零面积壳、长宽比 > 10 | **1.5 s**（零面积 0，长宽比超标 7） |
| `native` | **ANSA 自带 Checks Manager 的 10 项（参考项）** | **2.4 s** |

`native` 跑的是 ANSA 自己定义的检查，按类别分三组，一次返回状态、问题数、出现最多的消息与错误码、涉及的实体 id：

- `general`：自由节点、**连接检查**、未定义材料/属性、重复单元、RBE3 定义
- `mesh`：网格质量、非流形节点
- `penetration`：干涉、**邻近度（零件间互相穿插）**

> **这一组是参考，不是门槛。** ANSA 的判据偏严：参考模型被判 283 个翘曲单元超标、
> 154 条连接问题，而模型一直正常在用。它的价值在于**指出该看哪里、以及拿什么去谈**，
> 不在于判模型能不能用。真正必须在任何口径下都成立的，是 `free` / `mats` / `rbe` 这三项。

连接检查逐条给原因和连接 id，比自己猜“为什么这条焊缝建不出”可靠：

| 错误码 | 消息 | 条数 |
|---|---|---|
| E3881 | Bad total thickness of connecting parts | 84 |
| E3877 | Bad maximum distance between outer parts 1 and 2 | 43 |
| E3880 | Bad connecting flanges angle | 25 |
| E3875 | Connection failed to project on part #1 / #2 | 2 |

网格质量与邻近度的粒度也够用：一项报告里同时给“warping 283 个超标、jacobian 8 个、skewness 15 个”，
邻近度直接指出“哪两个 PID 之间穿插”（E3966/E3967）。

推荐用法：**改之前 `snapshot`，改之后 `diff` + `verify("counts,native")`**。三步都只读，不占额外 license。

---

## 5. 常用技能的最短路径

如果需要从装配 STEP 一次完成中面网格、焊缝、螺栓接口、扭转刚度及展示报告，可直接使用 [副车架案例复现提示词（简版与详细版）](showcase/subframe-torsion/PROMPTS.md)。

下面五条是最常跑的前处理链路；焊点/胶粘/刚度工况/料厚灵敏度四条见各自目录的 `SKILL.md`（触发词、字段、坑表都写在那）。

### 5.1 抽中面 + 划网格

多实例 STEP 装配先按安装位置拆分，网格及紧固件流程各读一个实例文件：

```bash
python skills/ansa-midsurface-mesh/scripts/split_step.py --src <project>/assembly.stp --out <out>/split --separate-instances
```

批量网格会为每件复制 mpar 和 qual，保护项目原始预设。

```python
PARAMS = {
    "catpart": r"<project>/part.CATPart",
    "engine": "mesh",
    "mpar": r"<project>/5MM.ansa_mpar",
    "qual": r"<project>/5MM.ansa_qual",
    "max_thickness": 6.0,
    "save": r"<out>/part.ansa",
    "nas":  r"<out>/part.nas",
}
import os
exec(open(os.path.expandvars(r"%USERPROFILE%/.workbuddy/skills/ansa-midsurface-mesh/scripts/process_part.py"), encoding="utf-8").read(), globals())
RESULT
```

看三个数：`shells`、`thickness`、`edge_p50`。`edge_p50` 对不上目标尺寸说明 mpar 没生效。

要交付就再给三组参数：`out_dir`（失败件落在 `<out>/_failed/`）、
`min_edge_mm` / `max_edge_mm`（边长门禁）、`material_map`（件号 → E/NU/RHO）。
给了材料表，脚本会先把材料写进 MAT1 再导出，导出后回读比对；表里没有该件号直接拒跑。
详见该技能 `SKILL.md` 的 0g 节。

批量（几十件走单会话 `process_folder.py`，几百件走 `parallel_batch.py` 多进程），
交付表用 `make_summary.py`，详见该技能 `SKILL.md`。

目标尺寸不用手改 mpar：`parallel_batch.py --target 8` 会把 8 mm 一路透传到
`process_part.py`（`SetMeshParamTargetLength` 收的是 defaults 键名，不是数字）。

**交付前必须过体积门**——中面网格面积 × 板厚要等于几何体积，否则单元数和
边长全对也可能是中面丢了面：

```bash
# 1) ANSA 内：对原始面划 2.5 mm 面网格，散度定理算封闭实体体积
#    exec(open(r"<skill>/scripts/volume_geom.py", encoding="utf-8").read(), globals())
#    RESULT = run({"src": ..., "out_json": ..., "mpar": ...})
# 2) 纯 Python：比对每个 .nas，超差 exit 1，无基准的件单列一张表
python scripts/volume_check.py --parts <out> --geom <out>/_volume_geom.json --out <out>
python scripts/make_summary.py --out <out> --target 5.0 --geom <out>/_volume_geom.json
```

偏差 -2% ~ +1% 正常；< -5% 怀疑中面丢面或厚度偏薄；> +5% 怀疑厚度偏厚或
重复单元。没有几何基准的件进 `体积无法校验清单.csv`，不能算通过。

### 5.2 螺栓连接

```python
PARAMS.update({
    "stage": "all",
    "bolts": [r"<bolts>"],                # 螺栓 CATPart 目录（或文件清单）
    "structure": r"<out>/structure.nas",  # 结构网格模型，stage="all" 必需
    "work_dir": r"<out>/bolt",
})
exec(open(r".../ansa-bolt-connection/scripts/bolt_connection.py", encoding="utf-8").read(), globals())
```

PARAMS 沿用 5.1 那段。`stage="all"` 会先打开螺栓件、再重新导入 `structure`；
不给 `structure` 会直接抛 `RuntimeError`，`bolts` 也同样必填。

每个螺栓出 2 个 RBE2 + 1 根 CBAR。注意 `PBARL` 的 DIM1 在导入和导出时都会丢，脚本两处都补。

### 5.3 焊缝连接

四种表示，按用途选：

| 表示 | FE 类型 | 用途 | 参考模型建成率 |
|---|---|---|---|
| `RBE2` | 2 节点刚性链接 | 只求整体刚度/模态 | 133 / 133 |
| `CBAR` | `PBARL ROD` 弹性杆 | 想要一点柔性 | 133 / 133（后处理） |
| `RBE3-HEXA-RBE3` | CHEXA 实体砖 + 两侧 RBE3 | 要传力、要看焊缝附近应力 | 132 / 133 |
| `OVERLAP-SHELL` | 共节点 CQUAD4 | 要像真焊缝的四边形连接 | 111 + 22（回退）= 133 |

前提：当前模型里已有 `SeamLine_Type` 连接——先按 SKILL.md §1–§2 跑
`seam_extract.py` → `seam_build.py`；本步只把已有连接改成四边形表示，
模型里没有连接会返回 `connections: 0`（`shell_rep.py` 不建连接）。
脚本默认操作当前已打开的模型；要传 `model` 只能给 `.ansa`/CAD 文件，`base.Open` 不吃 `.nas`。

```python
exec(open(r".../ansa-seam-weld/scripts/shell_rep.py", encoding="utf-8").read(), globals())
PARAMS = {"width": 4.0, "root_shells": "Single Row",
          "restore_properties": True}
run(PARAMS)
```

脚本会自动：设宽度 → 布焊点 → 转单元 → 统计重划/改属性 → 还原板属性 → 列出失败焊缝。

刚性焊缝装配导出后、加载工况前运行离线预检：

```bash
python skills/ansa-seam-weld/scripts/seam_solver_prep.py <out>/seam_welded.nas --report <out>/rigid_audit.json
```

若工程上明确采用全六自由度刚性焊接，可使用 `--rigid-6dof --repair-slivers --out <out>/seam_prepared.nas` 生成独立修复版。涉及已有载荷、其他连接或不满足安全短边条件的缺陷，先按实际工况处理。详见焊缝 Skill 的离线求解预检查章节。

### 5.4 衬套连接

```python
exec(open(r".../ansa-bushing-connection/scripts/bushing_connection.py", encoding="utf-8").read(), globals())
RESULT = run({
    "stage": "all",
    "rubber": [r"<parts>/06_nonmetal"],   # 橡胶件目录（或文件清单）
    "structure": r"<out>/structure.nas",  # 结构网格模型，stage="all" 必需
    "mode": "point",                       # "point"（默认，零长度）| "spanning"（真实长度）
    "k_rad": 1000.0,                       # 径向刚度占位值 N/mm，按橡胶硬度改
    "work_dir": r"<out>/bush",
    "export_nas": r"<out>/class5_bush.nas",
})
```

同轴的多段橡胶件（胶套 + 轴承）会自动合并成一只衬套。板位、孔缘环、跨距都从网格量，
不用手输；`origin`/`span` 只用于初始搜索。

### 5.5 焊点连接（ACM）

三步，前两步不占 license：

```bash
python .../ansa-spot-weld/scripts/spot_audit.py --conn _connections.json \
    --nas-dir <out>/mesh --radius 6 --out _spot_audit.json
```

```python
# 1) 扫连接库（ANSA 内）
PARAMS = {"folder": r"<refs>", "pattern": r"R\d+_.*_WELD\.CATPart",
          "out_json": r"<out>/_connections.json"}
exec(open(r".../ansa-spot-weld/scripts/spot_extract.py", encoding="utf-8").read(), globals())

# 2) 建模（ANSA 内）：层数由 ANSA 投影实测，不是球半径
PARAMS = {
    "nas_dir": r"<out>/mesh", "spots_json": r"<out>/_spot_audit.json",
    "probe_xml": r"<out>/_conns.xml",
    "rep": "RBE3-HEXA-RBE3", "fallback_rep": "RBE2",
    "distance": 5.0, "retry_distance": 8.0, "n_max": 5,
    "export_nas": r"<out>/spot_ACM.nas", "out_json": r"<out>/_build.json",
}
exec(open(r".../ansa-spot-weld/scripts/spot_build.py", encoding="utf-8").read(), globals())
```

```bash
python .../ansa-spot-weld/scripts/spot_verify.py <out>/spot_ACM.nas
```

每颗焊点按实测层数挂 2/3/4 块板，出「每个板间隙一块 CHEXA + 每块板一片 RBE3」；
ACM 建不出的点自动降 RBE2 并逐个列出。`SOLID-NUGGET` 在本版本是同一套实现。

两种模式**刚度等价**（class5 上解出 165.6 / 9913.9 N/mm，五位数字一致）：
`spanning` 只是把元件拉长到真实板距、网格落在板中面。除非有非得看全长元件的交付规范，
否则用 `point`。

---

## 6. 什么算合格

| 技能 | 门槛 |
|---|---|
| 中面网格 | 单元数接近 `面积/边长²`；`edge_p50` 与目标差 ~6%；`T=1.0` 的 PSHELL 为 0；`MAT1` 存在；无游离小块；**`A_mesh × T` 与几何体积偏差 ≤10%** |
| 螺栓 | 每螺栓 2 RBE2 + 1 CBAR；CBAR 两端节点有效；`PBARL` 的 `DIM1` 在 deck 里非空 |
| 焊缝 | 连接数量对得上焊道数；每条连接至少两个零件；自由节点 0；RBE2 节点数 ≥ 2；导出的属性材料闭环 |
| 衬套 | 每衬套 2 RBE2 + 1 CBUSH；`PBUSH` 的 K1..K6 回读非零且顺序为 轴向/径向/径向/扭转/摇摆/摇摆；`point` 与 `spanning` 两种建法解出的位移一致 |

**汇报时把三件事分开说**：连接存在、单元真的生成了、接头工程有效——第三件没有任何自动步骤能断言。

---

## 7. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| `ModuleNotFoundError: mcp` | 用了系统 Python | `command` 指向 `.venv\Scripts\python.exe` |
| `ModuleNotFoundError: mcp.server.fastmcp` | 服务端是旧版（只认 1.x），而环境里是 mcp 2.x | 更新到最新代码；本版同时支持 1.x `FastMCP` 与 2.x `MCPServer` |
| `ansa_status` 找不到 ANSA | `ANSA_HOME` 没设或指错 | 先跑 `python ansa_doctor.py`：服务端与 doctor 用同一套发现逻辑，设了错值也会自动落到能用的安装上 |
| `ansa_launch` 报 `ansa64.bat not found` | 自动发现也没扫到（装在网络盘/非标准目录） | 把 `ANSA_HOME` 指到含 `ansa64.bat` 的目录，再跑一次 doctor 确认 |
| 启动就崩 / 中文路径 | ANSA 读不了非 ASCII 路径 | 模型和输出都放纯英文目录 |
| `RealizeConnections` 报成功但没元素 | 它不校验 FE 名称，未知名字静默回落 RBE2 | 看元素计数，不看返回值 |
| 焊缝实体模式返回 0 | 连接卡 `W`（宽度）默认 0 | 先设 `W = 焊道直径` |
| 两次相同的运行结果不同 | `SetDefault` 是会话级，`session.New` 不清 | 显式设值，或用 `""` 清空 |
| 扫多个模式数字越来越大 | `EraseConnectionFeRep` 不回滚重建的母材壳 | 一模式一会话 |
| 焊缝属性把板单元改了 | 模式会把焊缝区板单元改挂到新属性 | `snapshot` 后 `restore_properties=True` |
| 复开 `.ansa` 后 `CollectEntities(..., "SHELL")` 返回 0 | 复开后关联丢失 | 改从单元卡 `PID` 反查 |
| 批量跑一半 worker 全死 | 输出目录旧文件被批量删除撞上删除守护 | 换新目录，`os.replace` 回填 |

更多一手记录见各技能 `references/`。

---

## 8. 自检

```bash
python tools\run_offline_tests.py        # 一键全部离线套件（38 个，自动发现；CI 同入口）
python benchmarks\run_benchmarks.py      # 合成 mini BIW 离线卡生成基准
.venv\Scripts\python.exe tests\test_ledger.py      # 离线 47 项
.venv\Scripts\python.exe tests\test_checks.py      # 离线 25 项，快照/差异/自检的代码契约
.venv\Scripts\python.exe tests\test_baseline.py    # 离线 7 项；给 out_dir 可断言真实运行结果
.venv\Scripts\python.exe tests\test_mcp.py         # MCP stdio 契约
.venv\Scripts\python.exe tests\test_server.py batch     # 会启动 ANSA（batch），占 license
.venv\Scripts\python.exe tests\test_gui_tools.py        # 会启动 ANSA（gui），占 license
```

除后两条会启动 ANSA 外都不占 license；`tools\run_offline_tests.py` 是 CI 的同一入口
（可用词过滤，如 `run_offline_tests.py bushing bolt`）。后两条各自启动一个实例，跑完自动退出。

技能的离线套件（纯标准库，不启动 ANSA）：

```bash
python skills\ansa-midsurface-mesh\tests\test_nas_checks.py
python skills\ansa-midsurface-mesh\tests\test_material_binding.py
python skills\ansa-midsurface-mesh\tests\test_delivery_io.py
python skills\ansa-midsurface-mesh\tests\test_process_part_glue.py
python skills\ansa-midsurface-mesh\tests\test_split_instances.py
python skills\ansa-midsurface-mesh\tests\test_split_classes.py
python skills\ansa-midsurface-mesh\tests\test_parallel_batch_reset.py
python skills\ansa-midsurface-mesh\tests\test_volume_check.py        # 体积门 13 项
python skills\ansa-midsurface-mesh\tests\test_target_length.py       # --target 7 项
python skills\ansa-seam-weld\tests\test_seam_final_export.py
python skills\ansa-seam-weld\tests\test_connection_fixes.py         # 连接侧 10 项
python skills\ansa-bolt-connection\tests\test_bolt_files.py          # 螺栓输入 4 项
python skills\ansa-bolt-connection\tests\test_bolt_logic.py          # 螺栓几何/卡片 9 项
python skills\ansa-bushing-connection\tests\test_bushing_logic.py    # 衬套刚度/PBUSH 15 项
python skills\ansa-spot-weld\tests\test_spot_audit.py
python skills\ansa-adhesive-connection\tests\test_adh_audit.py
python skills\biw-stiffness-header\tests\test_build_cases.py     # VTD-DS-071 三工况 72 项
python skills\biw-thickness-sensitivity\tests\test_build_deck.py # DSA deck/parse 78 项
python skills\biw-overlay-topology\tests\test_overlay.py         # 叠层设计域 + .dens 83 项
python skills\biw-optimization-workflow\tests\test_workflow.py   # 编排门禁 68 项
python skills\biw-stiffness-report\tests\test_report.py         # HTML 报告口径 53 项
```

`volume_geom.run()` 需要真 ANSA；只有它的 `shell_volume()` 用 fake 实体离线测过。

---

## 9. 边界

**不做**：四面体/体网格、已有壳网格重划、求解与结果评估。

**连接做了五类**：螺栓（2 RBE2 + CBAR）、缝焊（RBE2 / CBAR / 实体 CHEXA / 四边形共节点）、
点焊（ACM：CHEXA + RBE3，按实测层数分组）、胶粘（adhesive：CHEXA + RBE3，胶厚按 shell gap）、
衬套（2 RBE2 + CBUSH）。包边（`Hemming_Type`）尚未实现。

**`ansa_api_search`** 依赖 `tools\ansa_api_index.json`。仓库里已附带一份（按 ANSA 23.1.1 文档生成，
5 689 条函数，约 6 MB），克隆下来即可搜索；装的不是这个版本就重建，索引不匹配时搜出来的签名会骗人：

```bash
python tools\build_api_index.py                          # 自动找本机 ANSA 安装
python tools\build_api_index.py --ansa-home "%ANSA_HOME%"
```

重建会改写这个文件，按需提交。索引也可以放在别处，用环境变量 `ANSA_API_INDEX` 指向它。

---

## 10. 版本与变更

版本号就是日期，以 `CHANGELOG.md` 顶部为准；构建时自动转换成 PEP 440 版本。README / USAGE 不自带版本号，避免三处对不上。

## 11. META 后处理连接器（caeweave-meta）

与 ANSA 连接器并列的独立 stdio MCP 服务，用自然语言驱动本机可见的 **META GUI** 做后处理；同一会话持续运行，工程师可随时接管鼠标。首版 P0 支持 OptiStruct OP2 静力/模态；Abaqus ODB 为 P1（已预留结构，待验收）。

### 11.1 环境与安装

- Windows 交互桌面 + BETA CAE META 完整版（`meta_post64.bat`，已验证 24.1.2 和 25.0.0）+ 可用许可。
- 外部 Python 3.10+ 且装有 `mcp>=1.2.0,<3`（打包入口同样只需此依赖；Pillow 可选，仅用于增强 PNG 空白校验）。
- 可通过 `META_POST_HOME` 指定包含 `meta_post64.bat` 的目录。未指定时检查 `META_HOME` 和各盘的常见安装目录。显式指定版本优先，找不到该版本会报错。

在项目根目录用 PowerShell 安装。

```powershell
python -m venv .venv
.\.venv\Scripts\python.exe -m pip install -e .
.\.venv\Scripts\caeweave-meta-doctor.exe
```

诊断程序列出安装候选和 WorkBuddy 或 Cursor 的配置。退出码 1 表示需要检查客户端配置，2 表示未找到 META 或 MCP SDK。

### 11.2 配置 MCP 客户端

将 `<venv>` 和 `<META_POST_HOME>` 替换为本机绝对路径。WorkBuddy 用户可将下列服务合入现有的 `mcpServers`。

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

在 Codex 的 `config.toml` 中可使用以下配置。

```toml
[mcp_servers.caeweave-meta]
command = "<venv>/Scripts/caeweave-meta.exe"
args = []
startup_timeout_sec = 45
tool_timeout_sec = 180

[mcp_servers.caeweave-meta.env]
META_POST_HOME = "<META_POST_HOME>"
```

重新加载客户端，调用 `meta_status` 核对选中的安装路径。Codex 还可运行 `codex mcp get caeweave-meta` 查看注册状态。多个客户端不要同时控制一个 META 会话。

### 11.3 十个工具与最短路径

`meta_session(launch|attach|detach|close)` → `meta_status` → `meta_open(result_path, units="mm,MPa")` → `meta_catalog(cases/steps/frames/fields/parts)` → `meta_select(case_id, mode?)` → `meta_contour(displacement|stress|off, component, position, section, averaging, range)` → `meta_view(orientation/fit/deformation_scale/edges/focus/visibility)` → `meta_query(probe|min|max, entity, annotate)` → `meta_animate(play|pause|stop, speed)` → `meta_capture(viewport|window, name, allow_window_fallback)`。

- 会改现场的调用带 `operation_id`；同 ID 同参重放不重复执行，异参 `ID_CONFLICT`，未确认结果 `OUTCOME_UNKNOWN`。
- 依赖现场的调用带 `expected_revision`；被手动改工况后返回 `STATE_CHANGED` 与当前现场，先 `meta_status` 再同步。
- 长操作返回 `running + job_id`，用 `meta_status(job_id=...)` 取最终结果。异步打开文件时，最终返回的 `model_id` 和 `data.nodes` 等字段与同步打开一致。截图异步完成时 `meta_status(job_id)` 仍会完成 PNG 校验、发布、边车与台账收尾。
- 云图口径：位移=节点三平移分量（`magnitude|x|y|z`）；应力=`Stresses,Von Mises,Top and Bottom`（默认，顶/底两面取较大并记 `layer`）或独立单面标签 `Stresses,Von Mises,Top` / `Bottom`；元素质心、单元间无平均；模态仅显示归一化振型 + 频率（P0）。
- 查询跟随显示：`meta_query` 默认使用当前云图显示的分量与应力面；显式 `component/section` 与显示不一致返回 `FIELD_MISMATCH`（先切换 `meta_contour`）；`scope=visible` 过滤失败返回 `SCOPE_UNAVAILABLE`，不退回全模型；未传 `model_id` 时解析活动窗口唯一模型，歧义则结构化报错。
- 变形倍率：返回 `deformation_scale_requested` 与真实回读 `deformation_scale`（+ `source/raw/readback_ok/deformation_display/deformation_state`）；META 变量返回 `Varies` 时 `deformation_scale=null` 且 `evidence.display="unverified"`，不用请求值填充；倍率变化会递增 `revision`。
- 截图：`target="viewport"` 用 META `Window.save_image` 原生 PNG；显式 `model_id` 时强制绑定目标模型所在窗口并等待其为活动页，写入前后校验模型/工况/模态/结果标签（失配 `CAPTURE_TARGET_MISMATCH`）；校验签名/CRC/解压/尺寸/非空/场景未变，输出 `<out>/meta/captures/<session>/<name>.png` + 同名 `.json`（sha256、`model_id`/`window`/`scene`/`scene_check`、方式、尺寸、校验）；仅 `allow_window_fallback=true` 时降级为绑定窗口截图。

### 11.4 演示、验证与离线测试

```bash
# 完整 5 场景演示 + 连续录屏（通过真实 MCP stdio，可用打包入口）
<venv>/Scripts/python.exe <repo>/tools/meta_demo.py --case-root <case>/caseModel/SubFrame/out     --server-exe <venv>/Scripts/caeweave-meta.exe
# 故障注入：故意让一次截图失败，整体必须 FAIL 且非零退出
<venv>/Scripts/python.exe <repo>/tools/meta_demo.py --no-video --inject-capture-failure     --server-exe <venv>/Scripts/caeweave-meta.exe
# 数值交叉核验（PCH 双面应力/位移模长/X 分量 + results_summary + modal_frequencies）
<venv>/Scripts/python.exe <repo>/tools/meta_crosscheck.py --demo <out>/meta/demo_<stamp>
# 实机附加验收 A05/A07/A08 + P0 回归 9 项（结束后恢复最终展示姿态）
<venv>/Scripts/python.exe <repo>/tools/meta_acceptance_live.py
# 离线测试（合成数据，无 META）
<venv>/Scripts/python.exe <repo>/tests/test_meta_mcp.py
<venv>/Scripts/python.exe <repo>/tests/test_meta_rework.py
```

- 演示脚本只有所有步骤 `ok`、42 项检查通过、11 组 PNG+JSON 独立校验通过、MP4 整片解码且分辨率/时长有效时 `all_passed=true`、`rc=0`；任一失败即 `rc=1`。`run.json` 分别记录 `script_duration_s` 与 `video_duration_s`（视频实际解码时长）。
- 输出全部在 `<repo>/out/meta/`（已忽略）：`demo_*/`（`run.json`、`numeric_results.json`、11 张 screenshot、`meta_demo_recording.mp4`）、`captures/`、`validation/`、`odb_probe/`。完整 API 实测清单、A01–A10/B01 逐项结果、数值对照表与已知问题见 [docs/meta-mcp-validation.md](docs/meta-mcp-validation.md)。

### 11.5 常见问题

- 启动卡住/端口不监听：先看 `%USERPROFILE%/.beta/META/version_25.0.0/default/gui/META.xml` 是否异常膨胀（曾实测被 META 写成 348 MB 导致启动内存暴涨）；备份该目录后让 META 重建默认配置。
- `META_NOT_FOUND` / `LICENSE_UNAVAILABLE`：核对 `META_POST_HOME`、`%LOCALAPPDATA%` 许可与启动日志 `out/meta/_runtime/<sid>/logs/meta_gui_stdout.log`。
- 端口只应监听 `127.0.0.1`；`meta_status` 返回 `listen_scope`。
- 不要用两个控制进程并发连同一 META 监听端口（META 单控制流）；顺序使用即可。
- 模态切换时保留静力现场：`meta_open` 会自动新建第二个 3D 窗口；跨窗口操作会自动激活目标窗口与模型。
