# 副车架 CAE 案例复现提示词

这两套提示词用于在 Codex、WorkBuddy 或其他具备本地文件、终端和 MCP 调用能力的 Agent 中复现 [副车架自动建模与扭转刚度分析](README.md)。简版适合已经熟悉 CAEWeave 的模型；详细版逐步指定工具、输入输出、工程检查和异常处理，适合首次运行或工具使用能力较弱的模型。

替换提示词中的三个路径后，直接将完整代码块交给 Agent。需提供 STEP 装配文件，并在本机安装 ANSA 和 OptiStruct。可以用已有的 `class5.stp`，原始 CAD 和商业软件许可由用户提供。优先使用仓库当前版本的 MCP 和 Skill。

| 占位符 | 含义 | 示例（项目相对路径） |
|---|---|---|
| `<仓库目录>` | CAEWeave 本地仓库 | 当前仓库 |
| `<STEP文件>` | 原始装配 STEP 绝对路径 | 用户提供的 `class5.stp` |
| `<输出目录>` | 本次独立运行目录 | `out/subframe-replay-01` |

## 1. 简版提示词

```text
请使用本地 CAEWeave 项目，真实复现一个副车架从 STEP 到扭转刚度分析的完整工程展示案例。

仓库：<仓库目录>
输入：<STEP文件>
输出：<输出目录>（使用全新目录，保留原始模型和阶段产物）

请先阅读 HANDOFF.md、相关 Skill 和 showcase/subframe-torsion/README.md，检查 ANSA MCP、ANSA 和 OptiStruct 是否可用。按装配实例拆分零件，以 5 mm 目标尺寸抽中面和划分壳网格，验证厚度、材料和导出 deck；从实际 CAD 提取焊缝中心线与螺栓轴线，并建立有效连接。焊缝采用全自由度刚性表示作为演示假设；有真实两侧对偶板时建立 RBE2 + CBAR 螺栓，只有单侧安装孔时建立 RBE2 孔环接口。检查刚性节点重复从属、链式依赖及单元质量。

采用 mm–N–t 单位制，若未提供材料表，按演示钢材 E=210000 MPa、ν=0.30、ρ=7.85E-9 t/mm³ 显式赋予材料。对于 class5，使用已验证的四个安装孔全约束和四个摆臂孔反向 ±500 N 垂向力工况（760 N·m）；其他模型先确认实际安装孔和施力点。用 OptiStruct 运行 SOL 101，读取本次求解位移和支反力，计算扭转角、扭转刚度、最大位移与力矩平衡。

请完成可复现的分析文件、真实求解日志、结构化校验数据和完整 HTML 展示报告。几何、网格、焊缝和螺栓细节优先用 ANSA 原生截图，结果云图从真实求解结果生成。每阶段记录实际成功数量、失败项和工程假设，出现问题先定位原因并安全修复，再继续后续阶段。只在真正取得且核验交付物后报告完成。
```

## 2. 详细版提示词

```text
你是一名负责完整交付的 CAE 自动化工程师。使用用户提供的 STEP 和本地 CAEWeave 仓库完成副车架壳网格、焊缝、螺栓接口、线性扭转刚度分析及可视化报告。务必真实执行工具、读取生成文件及记录求解结果。由你负责完成可执行的阶段工作、诊断和必要复试。

一、输入和分析口径

1. 仓库：<仓库目录>；STEP：<STEP文件>；输出：<输出目录>。
2. 将所有占位路径解析为实际绝对路径，再传给 MCP 或 ANSA 进程；终端命令在仓库根目录运行。在全新输出目录建立 split/、mesh/、connections/、solver/、img/、data/。保存过程 JSON、CSV、日志和可重新打开的阶段模型。商业 CAD、原始 deck 及求解结果留在本地输出目录。
3. 目标网格 5 mm，单位 mm–N–t–s。优先使用用户提供的材料表、质量标准和分析规范。若仅为 class5 演示且未给材料表，显式采用线弹性钢材 E=210000 MPa、ν=0.30、ρ=7.85E-9 t/mm³；项目真实材料牌号未知，报告注明假设。源材料、板厚、载荷和轴向以实际数据为准。
4. 本提示的演示焊缝采用全自由度刚性 RBE2。真实螺栓通过两侧板件时采用两组 RBE2 + CBAR；缺少外部对偶结构时采用单侧孔环 RBE2 接口。单侧、共轴复用和通过螺栓分别记录。

二、环境与工具准备

1. 先阅读 HANDOFF.md、docs/class5-retrospective-2026-12-26.md、以下仓库 Skill：
   - skills/ansa-midsurface-mesh/SKILL.md
   - skills/ansa-seam-weld/SKILL.md
   - skills/ansa-bolt-connection/SKILL.md
   - skills/biw-stiffness-header/SKILL.md（了解工况和 RBE2 核验；具体副车架使用本提示的工况）
   - skills/biw-thickness-sensitivity/examples/01-副车架扭转刚度与料厚优化-class5.md（其中工况定义可作 class5 参考）
2. 执行 python ansa_doctor.py --json，确认 Python、ANSA 与 MCP 环境；检查本机 OptiStruct 可执行程序。调用 ansa_status，明确 MCP 可调用与 ANSA 软件进程是否已连接。需要新建 GUI ANSA 时调用 ansa_launch(mode="gui")。长任务由 ansa_run_async 或独立批处理运行，通过 ansa_job_status 或日志持续检查至真实完成。记录 job_id 和工具支持的 operation_id；遇到 OUTCOME_UNKNOWN 先读取模型状态，确定是否已执行再采取后续操作。
3. CAD 读取可能替换当前数据库，先保存阶段模型或使用独立空 ANSA 会话。仅修改本次工作目录和模型，保留用户已有的工作会话及输入文件。每阶段完成时立即保存当时的 ANSA 模型、关键截图及检查结果，尤其在下一次模型导入前保留 CAD、无连接网格等视图。

三、STEP 拆分和钣金网格

1. 在仓库根目录执行：
   python skills/ansa-midsurface-mesh/scripts/split_step.py --src <STEP文件> --out <输出目录>/split --separate-instances
   检查 _parts.csv、_split.json，确认每个输出 STEP 对应实际安装位置。只将 01_sheet 送入钣金中面网格；区分焊缝、焊点、紧固件、衬套、实体和非金属。实际 class5 输入参考量为 25 个钣金、159 个焊缝和 31 个紧固件实例。其他模型以实际清单为准。
2. 根据每个钣金输出的实际 part_code 生成材料映射 JSON。材料表必须覆盖全部待网格钣金实例；有项目材料时逐件匹配，只有演示时可为每件填写已声明的统一材料。采用仓库 skills/ansa-midsurface-mesh/presets/ 下的 5MM.ansa_mpar、5MM.ansa_qual 或用户给定的参数。
3. 示例批处理命令（替换实际路径，worker 数根据许可和内存选择）：
   python skills/ansa-midsurface-mesh/scripts/parallel_batch.py --src <输出目录>/split/01_sheet --out <输出目录>/mesh --mpar <mpar文件> --qual <qual文件> --workers 3 --target 5 --nas 1 --min-edge 1.0 --max-edge 10.0 --materials <材料映射JSON> --require-materials
   1–10 mm 是本演示的宽松单件边长验收范围，用户质量规范优先。保留默认的 ANSA 几何质量参数和独立 NAS 读回检查。对每个失败件单独排查，使用 Skill 规定的修复或 Casting 兜底方法，记录是否成功及质量限制。
4. 运行导出读回检查：
   python skills/ansa-midsurface-mesh/scripts/make_summary.py --out <输出目录>/mesh --target 5 --p50-tol 0.06 --min-edge 1.0 --max-edge 10.0 --materials <材料映射JSON> --connectivity
   生成汇总、交付清单、未解决清单、校验不通过清单。检查壳单元、板厚、材料、缺失引用、零面积、折皱、碎块及边长统计。只将通过门槛的最终 NAS 用于装配。记录未完成钣金实例及潜在影响。条件允许时补做几何体积与壳等效体积校核。

四、焊缝和紧固件提取、焊缝连接

1. 在 ANSA 中分开提取焊缝中心线和紧固件轴线，因为读取单个 CAD 文件会替换数据库；先完成几何提取，再组装壳网格。
   - skills/ansa-seam-weld/scripts/seam_extract.py：PARAMS.folder 指向 03_weld_seam，out_json 指向 connections/seam_lines.json。
   - skills/ansa-bolt-connection/scripts/bolt_connection.py：run({"stage":"extract", "bolts":r"<实际紧固件目录>", "work_dir":r"<输出目录>/connections"})，保存 bolt_geo.json 和跳过记录。目录内的 STEP 一文件一实例。
   每个 ANSA 脚本用独立命名空间或按照对应 Skill 的 PARAMS、autorun 约定执行，避免不同脚本的 run 函数被覆盖。
2. 对提取的焊缝中心线先运行：
   python skills/ansa-seam-weld/scripts/seam_audit.py --nas-dir <输出目录>/mesh --seams <输出目录>/connections/seam_lines.json --radius 3 --csv <输出目录>/connections/seam_audit.csv
   检查焊缝与实际壳网格上不同零件的邻近关系。记录零个/单个/多个候选零件；不明确的三层搭接、偏置和缺件保留为待复核项。
3. 用 seam_build.py 将已交付的零件 NAS 组装并建立焊缝。需要单独保存无焊缝网格时，设 _SEAM_AUTORUN=False 加载该脚本，先调用 assemble({"nas_dir":r"<输出目录>/mesh"})，保存模型与截图，再以 assemble=False 执行 run(PARAMS)。PARAMS 的 nas_dir=<输出目录>/mesh、seams_json=<输出目录>/connections/seam_lines.json、fe_type="RBE2"、out_json=<输出目录>/connections/seam_build.json、xml_out=<输出目录>/connections/connections.xml。保存实际 RBE2 焊缝模型及记录。初次未定位的中心线，读取 seam_build.json 的 unresolved ID，写入 connections/bad_ids.json，再按 seam_chunks.py 分段补充：bad_json 指向该 ID 文件，probe_xml=connections/chunk_probe.xml，fe_type="RBE2"，delete_originals=False，out_json=connections/seam_chunks.json。最后用 seam_final.py 设置 nas=connections/seam_welded.nas、probe_xml=connections/final_probe.xml、out_json=connections/seam_final.json、delete_unused=False、delete_no_fe=False（所有路径先转绝对路径）。查看实际 n_conn_realized、无 FE 连接和 RBE2 数量，保留未实现原线与分段诊断。
4. 在添加后续刚性孔环、载荷和约束之前，对裸壳/焊缝 deck 执行只读预检：
   python skills/ansa-seam-weld/scripts/seam_solver_prep.py <输出目录>/connections/seam_welded.nas --report <输出目录>/connections/rigid_audit.json
   如果采用本提示指定的全六自由度刚性焊接，执行：
   python skills/ansa-seam-weld/scripts/seam_solver_prep.py <输出目录>/connections/seam_welded.nas --rigid-6dof --repair-slivers --out <输出目录>/connections/seam_prepared.nas --report <输出目录>/connections/seam_prep.json
   说明 CM=123 升级为 CM=123456 的工程假设。检查修复后重复从属 DOF、master/dependent 交叠、缺失 GRID 和低于 3° 的狭长三角形为零。仅使用脚本允许的受限局部修复，其他异常通过局部重新划分解决。保留原始 deck。

五、紧固件、安装接口与边界条件

1. 把经过预检的装配模型导入独立 ANSA 会话。读取实际 bolt_geo.json 和孔环位置；通过 bolt_connection.py 的 run({"stage":"build", "work_dir":r"<输出目录>/connections", "single_side":<实际单侧紧固件前缀列表>, "max_gap_deg":45, "export_nas":r"<输出目录>/connections/connected.nas", "save_ansa":r"<输出目录>/connections/connected.ansa", "report":r"<输出目录>/connections/bolt_report.json"}) 建立可证明的连接。single_side 依据本模型几何和紧固件功能选择；class5 缺少外部对偶结构，采用单侧接口。逐个记录轴线偏差、孔环节点数、周向覆盖、成功、共享和冲突。核对 plan_diagnostics.json。仅对确实存在两侧板件的通过螺栓创建 CBAR，并复核 PBARL ROD 真实杆径。
2. 如果普通连接管理器无法获得准确孔环，可利用 nas_checks.py 的 read_deck 读取 GRID、CQUAD4、CTRIA3：按 PSHELL 统计无向边出现次数，由只出现一次的边构造闭合边界环；基于实际 CAD 轴线的径向距离与轴向位置匹配孔环，优先完整环及其一层相邻壳网格节点。圆心投影到真实轴线上，默认轴线偏差门槛 3 mm。完整节点覆盖仍需以角向间隔核验。匹配到同一物理孔环的共轴紧固件共享接口。
3. 遇到刚性焊缝域与孔环重合，先诊断重叠节点；可证明是同一刚性接口时复用已有 master。对全六自由度刚性域，若一组与指定孔环属于同一物理连接，可把相交域归并为一个 RBE2 蜘蛛，并优先保留已指定的载荷或接口中心作为主节点。不同物理接口、不同支座或不同加载点不得自动合并；部分重叠而无法证明等价时保留冲突记录，进行工程复核。最终读取 deck 检查重复从属、主从链、未引用 GRID、非法卡片和孤立结构。所有新 GRID/EID/PID 依据现有模型分配。
4. class5 专用演示工况（坐标为原始装配全局 mm 坐标，仅在实际匹配到对应孔环时使用）：
   四个车身安装孔中心，SPC 123456：(-480,+538,1.4)、(-480,-538,1.4)、(501,+470,-128.0)、(501,-470,-128.0)。
   左侧两个摆臂孔中心，Fz=+500 N： (238.5,+375,-77.4)、(318.4,+385,-78.8)。
   右侧两个摆臂孔中心，Fz=-500 N： (238.5,-375,-77.4)、(318.4,-385,-78.8)。
   四个安装孔采用上下两道孔环共同的中心蜘蛛，四个摆臂孔采用真实双层孔环中心蜘蛛。保存带安装孔和载荷位置标记的俯视图，确认坐标、孔径、轴向和实际节点集合与装配一致后才使用。
5. 如果输入并非上述 class5，按新模型实际安装孔、施力位置和单位设置工况；将候选位置、数量和方向图交用户确认。完成不依赖这些参数的工作，再继续最终求解。

六、OptiStruct 求解、校核与异常处理

1. 生成新 SOL 101 完整 FEM，包含有效 GRID、壳单元、PSHELL、MAT1、RBE2、必要连接卡片，以及 SPC、FORCE。请求 DISPLACEMENT(PUNCH)=ALL、SPCFORCE(PUNCH)=ALL、DISPLACEMENT(H3D)=ALL 和 STRESS(H3D)=ALL。保存最终分析 FEM 与输入清单。
2. 查找本机 OptiStruct，运行 optistruct.bat <分析FEM> -nt <线程数>，持续日志检查至实际结束。标准单元质量检查必须启用。检查 .out 中 ANALYSIS COMPLETED、无 fatal/error、输出 PCH/H3D/OP2 确由本次运行生成且非空。若求解中止，定位具体失效单元或依赖关系，保存失败日志并修复，再用新求解文件重跑。
3. 从本次求解的 PCH 位移读取左右加载点平均 Uz。class5 的有效力臂 b=760 mm，扭矩根据实际力求和 T=Σ(y×Fz−z×Fy)/1000 N·m，参考 760 N·m。
   θ_deg = degrees(atan2(Uz_left − Uz_right, b))
   K = abs(T_Nm / θ_deg)，单位 N·m/deg
   记录左右每个加载点位移、最大位移模量、扭转角、刚度；核查支反力合力和支反力矩与施加载荷闭合，残差应变能比及质量警告。建议力矩相对平衡误差小于 1e-4（用户工程规范优先），非预期结果先检查方向、单位、点位与连接。
4. 相同 class5、5 mm 网格、上述刚性边界与材料口径的既有参考结果约为 51,424 N·m/deg，最大位移 0.1172 mm。仅在实际复现条件一致时用于偏差分析；实际结果以本次求解文件为准，不用历史参考数字填充缺失结果。

七、截图、HTML 展示及交付

1. 在 ANSA GUI 用 ansa_screenshot 或软件原生 SnapShot 获取实际 CAD 装配、全局网格（等轴/俯视）、焊缝全局和局部、紧固件孔环细节、最终装配及加载边界等至少 6 种有效视图。保证本次对应模型、正确视角、主体完整、局部细节清晰；逐个确认图片文件真实生成且非空，并检查其显示内容。
2. 优先在 META 或相应后处理软件加载本次 H3D/OP2，生成位移/应力云图及明确的单位、色标与变形放大比例。若软件截图导出失败，允许用本次 PCH/OP2 实际结果与最终有限元网格绘制位移云图，说明来源和方法。所有图像与数值来自本次模型或明确标注的工程示意。
3. 输出可直接在本地浏览器打开的 index.html，按几何与网格、焊缝、紧固件、工况、求解结果、工程验证六节组织；提供关键数字、局部特写、图注、色标、计算公式、结果核查与限制。图片采用相对路径，交付 data/summary.json 及各阶段表格。
4. 最终交付包括各阶段模型、最终 ANSA 与 FEM、实际求解结果、.out 和阶段日志、读回报告、失败清单、截图和 HTML。核查所有链接和文件实际存在。说明实际采用的材料及边界、连接简化、未实现焊缝、覆盖超限及单元质量告警。未达到工程门槛的阶段明确标为待修复，报告中区分完成内容与剩余限制。

请从环境检查开始直接执行，维护阶段进度与证据，继续完成能独立执行的步骤。只有缺少决定实际工程边界、材料或不可逆操作授权时向用户确认。
```

## 3. 如何使用

- 首次运行建议使用详细版。将输入、输出、材料和工况替换为实际项目值；原案例数值只适用于上述 class5 演示假设。
- 对已经成功复现过该流程的 Agent，可改用简版，由对应 Skill 补充具体操作。遇到质量或求解异常时把实际日志、失败清单和具体目标发送给 Agent 继续处理，不需要从 CAD 重新开始。
- 完整参考成果、验证范围和已修复问题分别见 [案例页面](README.md) 与 [真实案例复盘](../../docs/class5-retrospective-2026-12-26.md)。
