---  
name: ansa-midsurface-mesh  
description: 在 ANSA 中从薄壁 CAD 几何抽取中面，并按给定的目标单元尺寸生成壳网格，同时把实测壁厚写入 PSHELL 属性。涵盖两套网格引擎——`mesh.Mesh`（Shell Mesh > Mesh）与批处理网格（Batch Mesh）会话——由用户的 `.ansa_mpar` / `.ansa_qual` 文件驱动，外加让 `base.Skin` 能够成功的几何修复，以及对 Skin 拒绝的零件所做的 Casting 第二遍处理。当用户提出"抽中面并划 5mm 网格"、"钣金件抽中面并赋予正确厚度"、"用批处理/批处理网格划网格"、"midsurface + shell mesh for the sheet metal parts"、"把 CAD 面模型变成壳网格并导出求解文件"之类的请求时，或者凡有一个塞满封闭薄壁面的 ANSA 数据库必须变成求解器就绪壳网格的场合，都应使用本技能。当本技能建出的网格被判为比在 ANSA 中手工建出的更差，或用户质疑其 mpar/qual 文件是否被遵守时，同样使用本技能。  
agent_created: true  
---

# ANSA 中面抽取 + 壳网格

把一份封闭的薄壁 CAD 描述变成求解器就绪的壳网格：从每个钣金件里抽出一张  
中面，按目标单元尺寸为它划网格，  
再把实测壁厚写进 PSHELL。

## 适用范围：能划什么，不能划什么

**本流水线只针对钣金件（sheet metal）和少量等厚注塑件
（constant-wall injection mouldings）。** 别无其他。

| 输入 | 是否支持 | 原因 |
|---|---|---|
| 钣金件——封闭、薄壁、只有一个主导料厚 | **是** | 这正是中面抽取所假设的对象 |
| 等厚注塑件——只有一种壁厚的塑料面板 / 支架 | **是**，同一条流水线 | 壁厚判定是几何判定（`DetectSolidDescription(estimate_thickness=True)` + `max_sheet_thickness`），不是材料判定 |
| 变厚度注塑件——加强筋、凸台、壁厚沿零件变化 | **否** | 一个 PSHELL `T` 描述不了它；抽取返回的厚度是错的却没有任何提示 |
| 厚铸件 / 锻件——任何需要**体**网格的对象 | **否** | 会被 `max_sheet_thickness` 拒绝；`Skin` 在它们上失败。名称已识别的预先归到 `11_solid` |
| 玻璃 / 泡沫 / 密封条 / 橡胶件 | **否** | 不是钣金；归 `05_glass` / `06_nonmetal` 类，绝不在这里划网格 |
| 螺栓 / 衬套 / 焊点小球 / 焊缝圆管 / 粘胶几何 | **否** | 它们是*连接*，不是板件——各有自己的技能，而且即使焊道是薄壁的，把焊道当壳来划也是错的 |

最后一行正是**分类必须先于任何网格划分**的原因：一个混进 `01_sheet` 的紧固件，
要么让 `Skin` 失败（白跑一次，还在异常清单里添噪声），
要么更糟——它成功了，把一颗螺栓变成 0.8 mm 的壳面板。

## 划网格前先分类：每个家族一个文件夹

对于完整的混合 BIW 装配，从 `../ansa-biw-preprocess/SKILL.md` 开始。
如果交付物带有权威的 CATIA 实例索引，请先用它的盘点结果
和装配变换来摆放网格候选件。基于名称/尺寸给出的
`hardware` 或 `not_sheet_metal` 结论是一次路由决策：焊接螺柱、
刚性嵌件、铸件或小加强件，在装配后的
FE 模型里仍可能是必需的。要把它的处置状态和接口依赖保留在
装配台账里。显式给出的 mpar/qual 路径必须存在；缺少所给的预设，
现在会在打开 CAD 或启动 worker 之前就失败。

`split_step.py` 把每个 product 写进各自的分类文件夹，而且**只有
`01_sheet` 会送入网格流水线**：

| 文件夹 | 内容 | 处理者 |
|---|---|---|
| `01_sheet` | 钣金件 + 等厚注塑件 | 本技能 |
| `02_fastener` | 紧固件：螺母 / 垫圈 / 卡扣 / 铆钉 / 堵盖 | 通常只做接口，不划网格 |
| `03_weld_seam` | 焊缝圆管（回转体） | `ansa-seam-weld` |
| `04_weld_spot` | 焊点小球（≤15 mm 回转体） | `ansa-spot-weld` |
| `05_glass` | 玻璃 | 在 BIW 壳模型中不划网格 |
| `06_nonmetal` | 塑料 / 泡沫 / 密封条 | 声学 / 密封件 |
| `07_adhesive` | 粘胶几何：胶带 / 胶条 / 结构胶 | `ansa-adhesive-connection` |
| `08_bolt` | 螺栓 / 螺钉 / 螺柱 | `ansa-bolt-connection` |
| `09_bushing` | 衬套 / 导套 | `ansa-bushing-connection` |
| `10_unknown` | 没有 bbox 或判不出来 | 看 `_parts.csv` 后人工决定 |
| `11_solid` | 需要实体网格：铸件 / 锻件 / 厚壁件 | 体网格划分，**不在本仓库内** |

分类**先看名称**（CAD 的实体名里通常就写着 螺栓 / 衬套 / 焊点 /
焊缝 / 胶 / 铸件），再看几何：回转体 → 焊接家族，
紧凑块体 ≤60 mm → 紧固件，其余全部 → 钣金。`_parts.csv` 里带着
分类、依据（reason）和 bbox，好让每个决定都能被审计、
被推翻。

对于带 BOM 的混合装配，在提取任何缝焊之前，先把基于几何得到的焊缝队列
与 BOM 对一遍账。一根结构钢套筒或弯曲隔套，
圆柱面特征可能与焊道一模一样。要把那个
实例路由到结构件网格划分，并保留这次分类改写（override）及其
接口证据。像 橡胶轴承 和 橡胶胶套 这样的复合橡胶支座名称
属于衬套家族。Casting 批处理入口和文件夹入口
同时接受 CATPart 与 STEP 文件。Casting 运行请使用复制出来的网格预设与质量预设。

**`11_solid` 是故意只看名称的。** 包围盒分不清一块 1 mm 深的
拉延面板（100 × 80 × 60）和同样盒子尺寸的 60 mm 铸件，所以
在这里用几何规则会把每个冲压盒体都归错档。真正的检验是 ANSA 内部的壁厚
估计：主导壁厚超过 `max_sheet_thickness` 的零件，
会由 `process_part.py` 以 `status=not_sheet_metal` 返回，而这些行
恰好就是体网格的候选件。所以：名称可识别的铸件一开始就进 `11_solid`，
没有名称的则浮现在运行汇总的 `06_非钣金_未纳入` 表里——
在移交之前把这些 STEP 移进 `11_solid`。两组中的任何一组都不要
悄悄当壳来划网格。

## 结果必须包含什么

- 每种料厚一个壳属性，`T` 等于**实测**厚度
- 单元数与中面面积及目标尺寸相符
- 已抽成壳的零件不残留实体面
- 求解 deck 的截面厚度与模型一致

## 何时使用

一份必须变成壳网格的封闭薄壁实体描述（存在 `FACE`/`CONS`，`SOLID` 与 `SHELL`  
均为零）。

不适用于四面体/体网格划分，不适用于给已有的壳模型重新划网格，也不  
适用于连接与焊缝——零件是各自独立划网格的，因此不共享  
节点；把它们装配成一个 deck 是另一个问题，有自己的输入和  
自己的验收测试。

**如果输入是一个装配 STEP（一个文件、多个零件），先把它拆开**——见下文  
*一个文件，多个零件*。之后的全部内容都假设一个文件一个零件。

**只有两套引擎可以产出单元：`mesh.Mesh` 或批处理网格（Batch Mesh）会话。**  
除此之外的任何东西——包括 `MidSurfAuto` 自带的网格器——都是第三种算法，  
项目的 `.ansa_mpar` / `.ansa_qual` 管不到它。面可以来自  
`base.Skin` 或 Casting；单元只能来自那两套引擎。

**唯一被认可的例外是 0e 里的 `autosurf`。** 当 Casting 产不出一张  
*连续*的面（周边配对率低于约 40%）时，只能在  
5 个不连通块里的参数精确网格与来自第三方  
网格器的缝合网格之间二选一。选缝合网格，并在报告里说明是哪个引擎做的。

**`base.Skin` 拒绝的零件并不自动就是实体。** Skin 失败与零件  
壁太厚，返回的都是同一个 `0`。要把这次失败当作*未知*：修复  
几何，如果它仍然拒绝，再跑 Casting 第二遍处理（`casting_midsurf.py`，  
见下文）。绝不要只凭 Skin 的判决就宣布某个零件无法抽壳。

## 前置条件

- `ansa_status` 报告 `connected: true`，或者用 `ansa64.bat
  -nogui -nolauncher -exec "load_script: '<file>'"` 来驱动脚本（见 *批处理模式*）。`-execscript
  "file.py|main()"` 会失败：`cmd.exe` 会把 `|` 吃掉。路径里不要有空格，并且  
  从 PowerShell 启动那个 bat。
- 目标单元尺寸，以及项目的 `.ansa_mpar` / `.ansa_qual`。
  `presets/` 里附带两份通用 5 mm 预设（`5MM.ansa_mpar`、`5MM.ansa_qual`，
  ANSA 24.1.2），所以下面的示例可以照抄就能跑。它们只是起点，
  不是标准：真正说话的是 `.ansa_qual` 里的质量范围，
  你敲的 `--min-edge` / `--max-edge` 必须与它一致（这两个文件都是纯
  ASCII、不含项目数据，所以项目自带预设时可以放心地
  diff）。
- `max_thickness` 是**硬过滤器，不是截断值**——壁厚超过它就会  
  让 Skin 返回 0，零件于是和一块实体长得一模一样。汽车料厚能到  
  3.5 mm，所以对白车身模型 3.0 太紧了：用 4.0-6.0。
- 验证环境是 ANSA 24.1.2 + NASTRAN deck。换到其他版本时，先重新验证，  
  再信任其余内容。

## 两套引擎

两者都已在 `scripts/mesh_engine.py` 里准备好：把 `PARAMS["engine"]` 设为 `"mesh"` 或  
`"batchmesh"`。两者都读取传进来的 mpar/qual；`mesh.Mesh` 还额外需要  
每次运行都设置 `change_option`（它是 ANSA 的默认设置，不在 `.ansa` 里）。

|                   | `mesh.Mesh`                   | 批处理网格（Batch Mesh）会话                            |
| ----------------- | ----------------------------- | ------------------------------------------------------- |
| 调用              | `mesh.Mesh(faces)`            | `GetNewSession` + `ReadSession*` + `RunMeshingScenario` |
| 特征处理          | 完整，含改变几何的处理        | 按配置执行，无 change option                            |
| 规模              | 一次一个数据库                | 多零件、并行、可重复                                    |

`change_option` 取值：`macro perimeters`（周边可被连接/释放，  
全部特征处理，包括圆角锐化）、`perimeter grids`（只调整周边节点  
分布，不做改变几何的处理）、`mesh`（周边不动，不做  
特征处理）。

**不要把质量差异解读成引擎选择的结果。** 它们中任何一个的第一遍  
都会重写周边节点分布，所以第二遍量到的是  
第二遍自己。只比较“新鲜 Skin 的第一遍网格”的数字，并且说明这个  
数字来自哪一遍（`references/field-notes.md`）。

## 一个文件，多个零件：先拆分，再做别的

供应商给的 STEP 通常是一整副装配，而不是一个零件。有一个 51 MB 的文件里装着 45 个  
`PRODUCT`、177 个 `MANIFOLD_SOLID_BREP`，以及同一个尾门的 79 个装配实例。  
下文的一切都假设一个文件一个零件，而 `process_part.py`
强制这一点：一个文件如果导入成两个实体，会直接报错并点名两者，
而不是去划 ANSA 列在前面的那一个。

```
python scripts/split_step.py --src tailgate.stp --out out/00_split --separate-instances
python scripts/split_step.py --src tailgate.stp --out out/00_split --dry-run
```

纯 Python——不需要 ANSA、不需要 license、不需要 CAD 内核；51 MB 用时 24 s。已对照  
ANSA 自己导入该模型的结果验证过：33 个零件、7 800 个面，**面数与源文件  
完全一致**，每个零件都坐在它的装配位置上。

它给每个 product 写一个 STEP 到 `<out>/<class>/`，另外写出 `_parts.csv`  
（件号/分类/依据/面数/实例数/导出实例/bbox/step）和 `_split.json`：

| 文件夹           | 内容                                                     |
| ---------------- | ------------------------------------------------------------ |
| `01_sheet`       | 钣金件 / 等厚注塑件——中面流水线唯一的输入 |
| `02_fastener`    | 紧固件——60 mm 以下的块状体                          |
| `03_weld_seam`   | 焊缝 / 圆管——回转体                            |
| `04_weld_spot`   | 焊点——15 mm 以下的回转体                                  |
| `05_glass` / `06_nonmetal` | 玻璃 / 塑料 · 泡沫 · 密封条                          |
| `07_adhesive`    | 粘胶几何——胶带 / 胶条 / 结构胶                               |
| `08_bolt`        | 螺栓 / 螺钉 / 螺柱                                            |
| `09_bushing`     | 衬套 / 导套                                                   |
| `10_unknown`     | 完全没有 bbox，或者没有任何规则能判定它                         |
| `11_solid`       | 铸件 / 锻件 / 厚壁件——需要体网格，只按名称识别 |

**一个 product 用在 N 个装配位置时，它的文件里会保留 N 份几何副本。**
源 STEP 只给该 product 带一份 BREP 表示，外加 N 条
`CONTEXT_DEPENDENT_SHAPE_REPRESENTATION`；所以把该表示只写一次
（只烘焙一个变换），就会悄悄丢掉其他所有位置：
在 class5 上，16 条焊道各有 2 个实例，结果生成 16 个只装着
一半几何的文件；31 个紧固件实例则只出来 5 个文件。
多出来的副本要拿到新的实体 id，把它们各自的 BREP 表示追加到
该 product 的 `SHAPE_REPRESENTATION` items 里，**并且各自带上
`SHAPE_REPRESENTATION_RELATIONSHIP`**——在 class5 上实测：一个列在
`items` 里却没有被 relationship 桥接的副本，导入后等于什么都没有（文件里有 2 个 `MANIFOLD_SOLID_BREP`，
ANSA 里只有 1 个 PSHELL / 6 个面；加上 relationship 后变成 2 个 PSHELL /
12 个面）。随后每个副本用各自的变换烘焙。CSV 列
做逐零件网格划分和紧固件轴线提取时用 `--separate-instances`。
它为每个装配出现位置写一个独立摆放的 STEP，额外实例带 `__i02`、
`__i03`、… 后缀。两份清单都描述每一个
输出文件；CSV 保留源 product 名、源实例数和
实例序号。分组导出仍然可用，供 CAD 检查。在
class5 模型上，分离模式产出 25 个钣金件、159 个焊缝件和 31 个紧固件文件。

**导出实例** 才是真正写进每个文件的份数——它等于 装配实例，除非某个
摆放位置无法解析，此时该行会被标记出来。

**钣金与焊接管混在一起的零件默认会被拆开。** 有一根
尾门横梁来时是一个 PRODUCT、装着 128 个实体：一块 646 个面的
面板，加上 127 根在 CATIA 树里名为 `welding` 的管。整体
当一个实体交给 `Skin` 会整件失败。`--split-solids` 拆分每个 product；`--no-split-mixed`
把混合零件保留在一个文件里。在那个模型上，默认处理把 33 个文件变成了
176 个：55 块面板、18 个紧固件、**103 个焊接体**。

### 识别焊缝 / 圆管

**先解码实体名。** CATIA 把非拉丁名称写成
`\X2\<hex>\X0\`（UTF-16BE），而这些名称就是设计树：一根
横梁里装着 **127 个字面名为 `welding` 的实体**，每一个冲压件的
名字都是 `N#板`。权威顺序：**解码后的实体名 > product 名 >
回转体 > 包围盒**。

名称优先于几何，有个很具体的理由：一个 66 mm 六角橡胶衬套
圆柱面占了 61%，被归成焊缝，直到渲染出来
才发现是个衬套。`803`（橡胶轴承）和 `851`（橡胶衬套）都
正走向 `weld_seam`，会被从网格里丢掉。

名称什么都没说时，几何仍然有帮助——圆管的两种表达：

1. **解析面**——`CYLINDRICAL_SURFACE` 面占主导（≥40%），没有 b-spline，
   众数半径 1.5-50 mm。
2. **B-spline**——参数范围首尾相接：节点
   `(0, 12.5663706144)` 恰好等于 `2π`，整整一圈。这种情形
   就藏在面板里面；一个实际上 Ø14 × 25 mm 销钉的 4 面体，
   在任何按圆柱面数量统计的方法眼里都像一块平板补片。

这个 2π 判定的容差必须收紧：同一张面的线性方向是
`(0, 25)`，而 `25 / 2π = 3.979`——离 4 足够近，宽松的检查会放它过去，
把每块面板都变成焊缝。

1 mm 半径是钣金圆角，不是圆管；下限是 1.5 mm。

然后把手上的分类文件夹交给常规流水线——`parallel_batch.py` 接受  
`base.Open` 能读的任何格式（`.catpart`、`.stp`、`.step`、`.igs`、`.x_t`、`.jt`）。
路径要写绝对的：worker 的当前目录是它自己那份切片文件夹，启动它的 shell
也是同一份切片，所以 `--out out` 只因你恰好在某个地方运行驱动才碰巧可行。
驱动在构建任何东西之前会对 `--src`、`--out`、
`--mpar`、`--qual` 和 `--ana-bat` 调用 `abspath`，但示例仍然写成
绝对路径，因为被复制的命令必须在任何当前目录下含义相同：

```
python scripts/parallel_batch.py --src <out>/00_split/01_sheet --out <out> \
    --mpar <project>/5MM.ansa_mpar --qual <project>/5MM.ansa_qual --workers 4
```

**`_parts.csv` 里的分类只是初判，不是判决。** 拆分器没有  
表面积——那需要内核——所以它只凭名称和顶点  
bbox 来决定。`process_part.py` 会用 `DetectSolidDescription` 和  
实测面积重新判定；被拆分器叫作 `sheet` 却被流水线拒绝的零件会落到  
异常清单里，而它本来就该在那里。危险的是另一个方向：  
一块真面板被叫作 `fastener` 就被**悄悄**丢掉。所以  
拆分器宁可偏向 `sheet`，而紧固件必须是*块状*实体  
（`min/max ≥ 0.15`、`mid/max ≥ 0.35`），不能只是小——一张 1 × 23 × 55 mm 的  
垫片是面板，不是螺栓。

四个坑，每个都代价一次崩溃或一次静默的空导入：

- **`VECTOR` 不是坐标载体。** 它的参数是  
  `(name, #direction, magnitude)`。把它改写成坐标会让 ANSA 在导入到约 40% 时  
  以 `0xC0000005` 死掉。
- **`SHAPE_REPRESENTATION_RELATIONSHIP` 的入度为 0。** 没有任何东西指向它，  
  但它是从 product 的壳表示通往 BREP 表示的唯一桥梁。丢掉  
  它，导入器返回的就是一个有名字、**0 个面且不报错**的 product。
- **`APPLICATION_PROTOCOL_DEFINITION` 的入度为 0**，而且是必需的。
- **裁剪过的表示必须保留它的 context。** 从多实体的  
  `ADVANCED_BREP_SHAPE_REPRESENTATION` 里切出一个实体时，该表示的  
  `GEOMETRIC_REPRESENTATION_CONTEXT` 只能*通过*你刚刚删掉的几何才能到达。  
  把它删掉，除了指名 context 的那两条引用以外全部都能解析——导入器的回答是  
  `no geometry imported`。

**包围盒必须排除 `AXIS2_PLACEMENT_3D` 原点。** 每个摆放都会
把它自己的原点拖进来，位置就在基准定义的那里：在一个 15 mm 焊接
螺母上，原始点云能伸到 (0, 0, 0) 和 (280, 532, 69)——给一个 15 × 12 × 16 mm 的体
算出 783 × 82 × 138 mm 的盒子，误差 53 倍。排除后得到 14.9 × 12.4 × 15.6。

问题的另一半：**圆柱的直径不在任何顶点上。** 一根
24 × 23 × 55 mm 的圆管径向量出来只有 1.0 mm，因为每一个
`VERTEX_POINT` 都落在接缝平面上。任何短于众数圆柱半径两倍的
轴向尺寸都会被展宽到该值。

装着多个实体的 product 仍然是**一个**零件——记录在 CSV 的 `n_solids` 里。一块  
带 128 个实体的门内板是一个冲压件，不是 128 个零件；再往下拆  
就等于猜设计打算把边界放在哪里。例外是上面说过的混合
情形，那里的实体明摆着是不同种类的体。

位置是烘焙进去的：累积的 `ITEM_DEFINED_TRANSFORMATION` 链被  
折进每一个 `CARTESIAN_POINT`/`DIRECTION`，所以导出的零件就坐在它  
在车上的位置。`--keep-local` 则写出局部坐标（仅用于调试——  
它会让所有零件堆在原点）。

## 工作流

`scripts/process_part.py` 为一个零件跑完整条链——分类、修复、  
Skin、命名属性、划网格、保存——并返回一个 `RESULT`：

```python
PARAMS = {"catpart": r"<project>/B####_A##########.CATPart", "engine": "mesh",
          "mpar": r"<project>/5MM.ansa_mpar", "qual": r"<project>/5MM.ansa_qual",
          "max_thickness": 6.0, "hardware_area": 4000.0,
          "out_dir": r"<out>", "min_edge_mm": 2.5, "max_edge_mm": 7.5,
          "material_map": r"<project>/materials.json",
          "save": r"<out>/A##########.ansa", "nas": r"<out>/A##########.nas"}
exec(open(r"<skill>/scripts/process_part.py", encoding="utf-8").read(), globals())
RESULT
```

`out_dir` 决定 `_failed/` 落在哪里；`min_edge_mm` / `max_edge_mm` /
`max_components` / `expected_components` / `strict_unused_nodes` / `allow_debris`
是导出门禁；`materials`（内联 dict）或 `material_map`（JSON）提供
项目材料，它对 `.nas` 是**必需**的（`require_materials`
默认为 True）。各项作用见 0g。

一个导入成多个带 FACE 的 ANSAPART 的输入文件是**硬
错误**，不是“拿第一个就行”：被丢掉的零件过去会悄悄
消失，而 deck 照样通过，因为门禁只看得见
被导出的东西。请先拆分文件，或传 `first_part_only=True` 表示你知情——
此时日志会在 `dropped_parts` 下列出被丢掉的内容。

`scripts/process_folder.py` 遍历文件夹，用 `limit` 给这次运行分块，从  
`_progress.jsonl` 续跑，并返回带 `by_status` 和  
`issues` 的 `RESULT["summary"]`。参数相同，另加 `folder` / `out_dir`。

超过几百个零件时，改用 `scripts/parallel_batch.py` 来驱动，  
而不是反复调用 `process_folder`——它跑在 MCP 服务器之外，所以一  
次崩溃的代价是一个零件，而不是重连（`references/field-notes.md` 解释了  
为什么连接器扛不住这件事）：

```
python scripts/parallel_batch.py --src <project>/parts --out <out> \
    --mpar <project>/5MM.ansa_mpar --qual <project>/5MM.ansa_qual --workers 4
```

`--target 8` 不用改 mpar 就能设置单元长度（mm）：它会被
传给 `process_folder.py`，再传给 `process_part.mpar_with_target()`，后者
复制 mpar 并改写其中的 `target_element_length` 行。**不要**尝试
`mesh.SetMeshParamTargetLength(8)`——那个调用接收的是 ANSA 默认设置的*标签*，
不是数字。缺少 `--mpar` / `--qual` 时现在会打印 WARNING，而不是
静默回退到 ANSA 默认值。

`process_part.py` 每次操作都会为两份预设各做私有副本。
曾观察到 ANSA 24.1.2 把归一化后的质量准则回写到它读取的
那个文件名里；并发 worker 过去在目标尺寸相同时还会共用同一个临时
mpar 文件名。私有临时文件同时阻止了
源文件被改写和跨 worker 干扰。零件处理完后这些副本会被删除，
包括失败的运行。

在内存或许可席位耗尽之前，worker 大致线性扩展：16 核 / 64 GB 上  
6 个 worker 用约 30 min 处理了 540 个零件（每个 worker ≈0.4-0.9 GB）。重跑  
同一条命令即可续跑——已完成的零件从进度文件里读取。

**2026-12-13 实测，整车，5 mm，Xeon E5-2667 v3（8 核 / 16 线程，  
63.8 GB）：** 389 个 `01_钣金件` 零件，用项目的 `5MM.ansa_mpar` / `.ansa_qual`，  
6 个 worker → **墙钟 61 min**（主跑 52 min + 重跑五个落后件 9 min），  
**6.4 件/min**。单 worker 时间合计 14 026 s = 3.9 h，所以加速比是  
6 worker 下 3.8 倍（效率 63%——80k-100k 单元面板的尾巴支配着  
运行末段）。单件：中位数 **17.0 s**，p90 87.7 s，最大 341 s；共交付  
374 个 deck、1 560 823 个单元（中位数 1 576，最大 99 917）。单元尺寸控制  
很紧：目标 5.0 下 `edge_p50` 中位数 **4.89 mm**，p05-p95 = 4.69-5.05。

**那次运行也把卡死看门狗定了下来。** 它旧的默认值 `--stall 240`  
杀掉了*健康*的工作：五个需要 143-341 s 的零件在静默 240 s 后被杀，  
重试三次然后报告 `gave up`。只用 `--workers 2 --stall 900` 重跑这  
五个，全部完成，没有一项过不了门禁。  
默认值现在是 **600 s**；5 mm 整车运行把它调到 900，或者在  
机器只有 8 个物理核时把 `--workers` 限在 4——同一个零件  
单独跑要 143 s，六个 worker 抢的时候会 >240 s。

续跑状态存在**两个**地方：`_progress.jsonl`（合并后）和  
`_driver/wN.jsonl`（每个 worker）。只删合并文件仍然会报  
`already recorded N, todo 0`，因为每个 worker 自己的日志里记着它的零件  
已完成。加上 `--reset` 可以同时清掉两者，并重新处理整个文件夹：

```
python scripts/parallel_batch.py --src ... --out ... --reset
```

它会写出 `_progress.jsonl`；最后用一次 `limit=0` 的 `process_folder` 调用  
生成汇总。

它还会写出 `_driver/stems.json`——在整个 `--src` 上决定的输出文件名主干映射——并  
把它交给每个 worker。这不是可选项：一个 worker 只看得见  
自己那份切片，所以出现在多个装配位置的件号在每个切片里都得到  
同一个光代码，文件互相覆盖。在那个 540 件的  
白车身模型上，44 个件号位于 2-4 个位置：第一次运行交付了 452 个 `.ansa`  
给 540 个零件，382 个壳只交付了 361 个 `.nas`，**而且到处都没有报错**。

`ansa64.bat` 在导入时解析：先是 `$ANSA_BAT`，再是 `$ANSA_HOME`，再是  
常规的 BETA 安装根目录，新文件夹优先。机器上装了多个版本时用 `--ana-bat` 覆盖——  
运行质量只取决于 ANSA 构建版本，所以
每批检查一次。24.1.2 里没有 `base.Version`（实测：`dir(base)`
只有 `SetPartVersion` / `UnitConversion`）；版本号就是 `version:  24.1.2,
compiled: ...` 这一行，位于每个 worker 的 `_driver/wN.out` 靠顶部。

批处理跑完后**就不再有 ANSA 进程了**，而  
`process_folder` 无法在 ANSA 之外运行（`base` 在模块级就被导入）。  
用 `scripts/make_summary.py` 写交付表——纯 Python，读取  
`_progress.jsonl`，套用 0f 的门禁，并写出 `汇总.csv` / `交付清单.csv` /  
`未解决清单.csv` / `校验不通过.csv`：

```
python scripts/make_summary.py --out <out> --target 5.0 [--connectivity]
```

### 0. 动任何东西之前先分类

`base.DetectSolidDescription(estimate_thickness=True)` 一次调用同时完成  
钣金判定与料厚估计：一个列表，第一个元素是  
`{thickness: area_fraction}`；某一项占主导就意味着薄壁体。

- **不要**把 `estimate_thickness=True` 与 `return_percentage=True` 一起用——会  
  抛出 "can not be both True"。
- 保持 `separate_connectivity` 打开；在 `return_percentage=False` 且 connectivity  
  关闭时它只返回一个裸的 `1`/`0`，那不是可用的判决。
- 结果 `<= 0` 是一个**否定哨兵值**（“没有一致的偏置面对”），不是  
  “太厚”——仍要去尝试 Skin。
- 一个主导壁厚还不够：判决里要保留 `max_sheet_thickness`（默认 4.0 mm），  
  否则一个 7.45 mm 的焊枪体会被读成 100% 薄壁。

### 0b. 标准件靠名称判定，不靠测量

在分类**之前**先跑这一步。两个信号，按顺序：

1. **件号段**——`standard_code_pattern`（默认 `S\d{6}$`）。在一个  
   553 件的白车身模型上，`A007S` 段有 118 个零件，每一个都是标准  
   件。
2. **CATIA Nomenclature**——CATPart 把它的中文名存成  
   `_Nomenclature` + 一个长度字节 + UTF-8（`read_nomenclature`；ANSA 只  
   暴露文件主名）。关键词：螺母/螺栓/螺柱/垫圈/螺钉/铆钉/卡扣，  
   衬套/导套/螺套，堵塞/堵盖。
3. **表面积**只作为无名零件的兜底：`hardware_area`  
   （默认 4 000 mm2）。标准件实测 360-3 412 mm2，最小的真实  
   面板 4 739 mm2。

名称对结构件**不是**判决——托架 和 板 既可能是 1 mm 冲压件  
也可能是厚铸件，所以是否钣金仍是几何决定。一颗螺栓不该花掉  
一次 `DetectSolidDescription` 调用或三次 Skin 尝试。

**有一种按名称的判决*是*终局的：非金属。** `name_kind` 对
塑料 / 泡沫 / NVH / 绝缘 / 贴条 / 密封 / 橡胶 回答 `nonmetal`，对 玻璃 回答 `glass`（除非名称
里还带着 立柱/托架/板/梁/柱，这样 后三角窗玻璃立柱 仍然算立柱）。`run()`
在任何几何处理之前就拒绝这些，并写入 `status = not_sheet_metal`。
这不是多此一举：在 2026-12-13 的整车运行中，有八条 NVH
隔音条通过了薄壁测试，其中四条被当作钢壳交付，只有 142-169 个单元，
原因就是规则存在，却没有任何东西去执行它。
阻尼条没有膜刚度，所以它的壳 deck 是个错误数字，
而不是保守的数字。`force=True` 仍能覆盖——名称是证据，
不是证明。

### 0c. 属性命名

```
B####_A##########.CATPart   -> code A##########
  original solid PSHELL     -> A##########_origin
  middle-surface PSHELL     -> A##########_T171      (1.709 mm)
```

料厚后缀 = 实测壁厚，单位 0.01 mm，**四舍五入（half up）**：`floor(T*100 + 0.5)`，  
不是 `round()`，这样 1.705 不会掉到偶数值上。在 Skin 之后（那时  
属性还不存在）、划网格之前重命名，让导出的 ELSET/截面名  
带上代码。属性名里不能有空格或分号——它们会破坏 Abaqus 的  
`ELSET`。

### 0d. 每一批都以异常清单收尾

只汇报成功的那些零件是不可接受的：被跳过的零件在成功计数里  
是看不见的。

| 状态            | 含义                                                              | 必须告知用户的内容                                                            |
| ----------------- | -------------------------------------------------------------------- | ------------------------------------------------------------------------------------- |
| `done`            | 壳网格已写出                                                   | 单元数、料厚、edge p50                                                        |
| `hardware`        | 标准件（0b）                                                   | **无需处理**；单独报告数量（`n_hardware`），它**不是**问题 |
| `not_sheet_metal` | 壁厚低于面积阈值，或厚于 `max_sheet_thickness` | 实测壁厚，以及它为什么被拒                                             |
| `skin_failed`     | Skin 没有产出面，尚未尝试 Casting                        | 在称之为失败之前先跑 `casting_midsurf.py`                                  |
| `geometry_only`   | 请求了网格，却什么都没产出                                     | 同上                                                                         |
| `crash`           | ANSA 在这个零件上死了 `max_attempts` 次                           | 手工打开它；它是被跳过的，不是被处理的                                        |
| `error`           | 异常                                                            | 异常文本                                                                    |

失败的零件仍须保存为几何，好让用户能打开它、看到  
缺了什么。

一次 289 件的运行暴露出的四个缺陷（细节见 `references/field-notes.md`）：

- `Skin` 返回三个桶——`skinned`、`check`、`failed`。`check` 组  
  已经有它的中面；只数 `skinned` 会把好零件勾销掉。
- 每次重试都会留下一个 part（`new_part=True`），所以只保留最后一次  
  尝试的 parts，否则网格会落在叠起来的面上。
- `DetectSolidDescription` 对“无法估计”返回 `-1.0`（见 0）。
- 输出名不得依赖处理顺序：从**按名称排序**的完整列表里一次算出  
  这份 stem 映射，并把同一份映射交给每个 worker。


文件名不是件号：`R###_A##########_WELD` -> `A##########`，即  
第二个下划线分段。像 `[A-Za-z]\d{7,10}` 这样的数字正则还会把  
整个 `A007S######` 家族扔掉。重复项会得到一个 `__<letter+digits>` 后缀，而那个  
后缀正则必须接受任意字母前缀，不只是 `B`。

### 0e. 对 Skin 拒绝的零件做第二遍处理

`scripts/casting_midsurf.py` 有两条路径。**默认是 `autosurf`**，它  
在 2026-11-09 改过默认值，切换回去之前值得读一读原因。

```python
PARAMS = {"folder": ..., "out_dir": ..., "nas": True}          # autosurf is the default
exec(open(r"<skill>/scripts/casting_midsurf.py", encoding="utf-8").read(), globals())
```

**`autosurf`——`base.MidSurfAuto`，一张连续补片。** 它抽出面，  
为它划网格，并在一次调用里缝合。在一个后碰撞吸能盒上（203 个面，  
3.9 mm 壁厚），它返回了**一张连通的补片、24 117 个壳、65 s**，而  
旧路径返回的是**5 个不连通块**。

最容易读错的一个参数是 `thick`——GUI 里的 **Minimum  
Thickness**。它是一个*搜索下界*，所以它是**速度旋钮，不是质量  
旋钮**。在测试零件上扫过一遍（壁厚 2.5-5.4 mm）：

| thick   | 1.0    | 2.0    | 3.0    | 3.5    | 4.0    | 4.5    |
| ------- | ------ | ------ | ------ | ------ | ------ | ------ |
| 秒      | 133    | 91     | 74     | 68     | 65     | 59     |
| 壳数    | 23 923 | 24 178 | 23 859 | 24 281 | 24 516 | 24 195 |

从 1.0 到 4.5 时间减半；单元数只动 ±3%（噪声）。`thick` 偏小  
不算错，只是慢——它会放宽算法愿意尝试的面配对范围。  
它的值可从 `DetectSolidDescription(estimate_thickness=True)` 取；主导  
分箱（测试零件上 3.5，占 19% 面积）与最快的有用值  
相差只有零点几。

`connect_weldings` 在测试零件上没有改变块数（两种情况都是 1）。  
块数*并非*完全确定：`thick=3.5` 在相同设置下，一次运行给出 2 块，  
另一次给出 1 块——所以在把 2 块的结果当作缺陷之前，  
先重跑一次。

**`middle`——`MiddleGeometry` + 你自己的引擎**，用 `"casting": "middle"` 选用。  
更快（8 s），并且每个单元都来自由传入的 `.ansa_mpar` / `.ansa_qual` 驱动的  
`mesh.Mesh` / 批处理网格。但面是**离散的**：在同一个  
零件上 `perimeters_success_rate` 是 24.8%，面从未真正接上，  
网格裂成了 5 块。事后缝合让情况更糟——`RebuildTopology`  
给出 10 块，而在 Casting *之前*重建拓扑把周边  
配对率降到 19.5%。`thickness_tolerance` 取 1.0/3.0/5.0/8.0 得到 20/33/37/22%，所以它怎么  
设都修不好。

在 553 个参考件的 BIW 运行中（11 个 `skin_failed` 零件），其中一个的  
结果翻了盘：支架 `A0072601098`（354 个面）让 `MiddleGeometry` 产出 124 个面，  
而 `middle` 用 **4.5 s 在一个块里划出 2 930 个壳**，`autosurf` 却再也没  
返回——12 min 没有输出，CPU 处于停歇，也就是说它挂住了而不是  
失败。所以 `autosurf` 可能在一个不是封闭体的零件上挂死，批处理  
运行器需要单件超时；它真挂住时，`"casting": "middle"` 就是  
逃生门，块数上的惩罚也不是定律。同一批里另外两个零件  
（`A0072600115`、`A0072600120`）从 `autosurf` 返回时厚度分散达 51%  
（0.91-1.84 mm）——在信任中位厚度之前先检查 `spread`。

所以取舍是**连通性对控制力**：MidSurfAuto 只输出 `SHELL`  
（没有 `FACE`），用自带的算法划网格，只暴露 `length`——你的  
`.ansa_mpar` / `.ansa_qual` 驱动不了它。一块连通的网格比  
一份参数精确却装不起来的网格更有价值，所以 `autosurf` 是默认值。  
只有当 mpar/qual 必须能被证明遵守时才选 `middle`。

Casting 在构建时顺便量壁厚，而且 `GetShellThickness` 在刚划完网格  
时有效——不用调 `mesh.CalculateThickness`（它还要吃第三个位置参数  
`maximum_thickness`）。把中位数手工写进 PSHELL，当 p2-p98 分散度超过中位数的 15% 时  
重命名为 `*_suspect`。MidSurfAuto 会把  
源实体留在 deck 里：保存前删掉它们，否则保存下来的数据库  
会在网格上盖一层灰色几何，体积也差不多翻倍。

当这一批是抢救清单、而不只是几根支架时，**第二遍处理要一个零件一个进程地跑**：  
`scripts/casting_batch.py` 为每个零件启动一个 `ansa64.bat`，  
带硬超时。能走到这一遍的，是 Skin 没能压成中面的  
所有东西——那些面没有可用偏置对的支架和梁——再加上任何  
**挂住**而不是失败的东西；在单个会话里，第一个挂住的会吃掉  
队列里剩下的全部。

泡沫罩盖和 NVH 条**不是**第二遍处理的料：0b 里的名称否决
在任何测量之前就把它们拒为 `not_sheet_metal`，因为给阻尼条
出壳 deck 是个错误数字，而不是保守的数字。（本段更早的
版本把它们列在这里；那与 0b 矛盾。）

```
python scripts/casting_batch.py --src <hard_parts> --out <out>/casting \
    --mpar 5MM.ansa_mpar --qual 5MM.ansa_qual --tol 2.0 --timeout 360
```

`autosurf` 的预算按**每件 70 s**（`middle` 是 8 s）。单件超时  
只需覆盖慢的 `thick`，不用覆盖挂死：即使 `thick=1.0` 也在 133 s 内  
跑完了一个 203 面的零件，所以 300 s 很宽裕。

**2026-12-13 实测，389 件运行中的七个 Skin 失败件：** 5 个在
5-193 s 内被救回（755-21 713 个壳，每个各一块，料厚分散 ≤0.7%），1 个很快被拒
（`thick=-1.00`，没有壳），1 个超过 360 s 被放弃。所以诚实的预算
是“多数是几秒，有一个是几分钟，并且要假设每份抢救清单都会有一个
挂住”——这就是为什么超时是按零件算、队列是每项一个进程。

Casting **不写材料**：它的 deck 保留 CAD 导入时的占位符，所以它们
只是几何，直到套用 0g 的映射。`nas_checks` 仍会给它们过门禁（边长、
材料闭环、孤岛），而一个没过门禁的救回 deck **不**
计入已交付——`make_summary` 会把它移到 未解决清单，即使它的
状态写着 `rescued`。

### 0f. 汇报之前先校验

以下各项必须全部成立，否则结果不算完成：

| 门禁                      | 期望                                                                                                     |
| ------------------------- | --------------------------------------------------------------------------------------------------------------- |
| 壳单元数               | 非零，且接近 `area / target^2`                                                                         |
| `edge_p50`                | 在目标的 ~6% 以内；20% 以上说明目标尺寸从未生效                                                |
| 单件的 `T`              | 等于实测值，并且均匀                                                                       |
| `elements_without_T`      | **可交付 deck 为 0**，从 PSHELL 状态读出                                                        |
| `placeholder_gauge`       | 一个零件**整个**坐在 `T = 1.0` 上就失败，除非独立的厚度估计确认约 1.0 mm；在其他料厚当中出现一个 1.0 只记为提示（多料厚零件确实会含一个） |
| **不共享输出路径** | 两行写同一个 `.ansa` = 有一个文件被悄悄丢掉                                                      |
| 自由漂浮孤岛     | **默认开启**：单元数 <=20 或面积 <1% 的分量是无约束体；它会让刚度矩阵奇异。大块不会被判失败——见下文 |
| 四边形比例                | 1000+ 单元的 deck 上为 0.8-0.95；低于这个规模就忽略它，那里由周边/数量之比主导            |
| 残留的面                | 只针对从未抽成壳的零件                                                                      |
| **体积**                | `A_mesh x T` 与封闭 CAD 体的差在 10% 以内——见 0f-bis                                                |

孤岛门禁取代了一个更粗糙的想法：把块数上限定为 1。那个上限
被否决，是因为下面的扫描发现了一个合法的 4 块零件，所以**由尺寸
决定，而不是由块数决定**。当一个零件真的是一组自由面板时，`allow_debris=True`（或 `--allow-debris`）
会把孤岛门禁降级为一条提示。

**两个边长门禁要从项目的 `.ansa_qual` 取，不要用上面的数字。**
它们是手敲在命令行上的，很容易设得比实际约束网格的准则
更紧。在 2026-12-13 的运行中，2.5 / 7.5 mm 的门禁让 9 个试跑零件中的 9 个都失败
——边长 2.00-2.02 mm，网格器把圆角压到它自己的下限，而项目准则是允许的——
而 0.5 / 15.0 让 389 个中的 374 个通过。比 `.ansa_qual` 更严的门禁
会让网格器看起来像坏了，其实它只是在
遵守给它的那个文件。

`scripts/deck_stats.py` 不用 ANSA 就能从一个 `.nas` 上量出最后三项：  
四边形比例、每 1k 单元的自由边，以及用 `--blocks` 量各分量的面积和  
bbox。在把多分量的中面叫作“碎片化”之前先用 `--blocks`：在  
一个 4 块的吸能盒上，各块是 60 000-341 000 mm2 的壁板（内壁、外  
壁、隔板），那是正常的车身件，而同一次扫描在别处发现了**三个  
2-16 单元的孤岛**，那才是真正的碎屑。

`scripts/make_summary.py` 是在交付文件上、而不是在内存记录上
重做这些门禁：`--min-edge` / `--max-edge` / `--max-components` /
`--strict-unused-nodes` / `--allow-debris` / `--materials` 会把每个 `.nas` 读回，
把原因写进 `校验`，加上 `边长范围` 与 `材料` 两列，并写出
`_summary_gate.json` 留作审计线索。某一行可以写着 `done` 却仍在这里
失败——这正是重点。

### 0f-bis. 体积门禁：网格还重得像不像这个零件

上面每一个门禁都可以通过，而中面却是错的。丢了一个面、壁厚
量在了错误的一对面、网格对圆角来说太粗——这些
都会让单元数、边长和属性名原封不动。
唯一能抓住它们的量测，是要求网格重现
零件的体积：

```
V_geom = closed CAD body           (volume_geom.py, inside ANSA)
V_mesh = A_mesh x T                (volume_check.py, no ANSA)
```

两个脚本，因为参考值需要几何内核，而比对
不需要内核：

```bash
# 1. inside ANSA - one throwaway facet mesh per body, ~40 s for a 300-face stamping
exec(open(r"<skill>/scripts/volume_geom.py", encoding="utf-8").read(), globals())
RESULT = run({"src": r"<parts>", "out_json": r"<out>/_volume_geom.json",
              "mpar": r"<project>/2P5MM.ansa_mpar"})

# 2. anywhere - reads the .nas decks, no license, exit 1 on any part outside tolerance
python scripts/volume_check.py --parts out --geom out/_volume_geom.json --out out --tol 10
```

`mpar` 决定面片尺寸：先往里面写 `target_element_length = 2.5`。
`mesh.SetMeshParamTargetLength` **不是**捷径——它接收的是一个 ANSA
默认设置的标签，不是数字。`process_part.mpar_with_target()`（以及批处理的
`--target` 开关）展示了生成这种文件的可靠做法。

`make_summary.py --geom out/_volume_geom.json` 把这些数字合进
`汇总.csv`（列：体积判定 / 体积偏差% / 几何体积mm3 / 网格体积mm3），并写出
`体积校验.csv`，这样门禁就跟着交付物一起走，而不是躺在一个
没人打开的旁路文件里。

**为什么要用网格来做参考值。** `base.CalcSolidVolume` 只对
VOLUME 或 SOLID 实体作答，而 STEP 导入产生的是 FACE（NURBS）；没有 CAD
体积可读，`DefineVolumeFrom` 也不接受面列表。所以把体
划一次网格，再用散度定理积分，
`V = sum dot(p0, (p1-p0) x (p2-p0)) / 6`。在一个 306 个面、2.2 mm 的冲压件上，
2.5 mm 的面片网格给出 366 691 mm3，而 `area/2 x t` 给出 373 918 mm3；
1.9% 的亏空是圆角上的多边形化损失，不是体本身有错。

**怎么读这个偏差。**

| 偏差 | 解读 |
| --- | --- |
| -2% .. +1% | 正常。网格内接于曲面，所以 `V_mesh` 会略偏低；一个尾门上的 25 个零件落在 -0.90% .. -0.09%，均值 -0.44% |
| < -5% | 中面丢了一个面，`T` 比真实壁厚薄，或者网格太粗 |
| > +5% | `T` 太厚，中面向外偏，或者有重复单元 |
| 无参考 | 该体导入或划网格失败——`体积无法校验清单.csv` 会列出它，**绝不要悄悄丢掉** |

这道门禁看不到的一件事，是厚度*在两个面上朝同一方向*偏：
`T` 同时进入 `V_mesh` 和 CAD 体的壁厚，所以系统性偏移会
相互抵消。它能抓住配错的面对，抓不住用错的卡尺。

### 0g. 导出，再把 deck 读回来

`base.OutputNastran(filename=...)` **只在材料的 `DEFINED` 标志是 `YES` 时**才写出 `MAT1`，  
而 CATPart 导入创建的是一个 `DEFINED = NO` 的占位符——于是 deck  
里 `PSHELL` 指着 `MID 1` 却没有 `MAT1`，而且没有任何警告。  
`process_part.py` 在导出前把这个标志翻过来。

查 `grep '^MAT1' file.nas`，而不是查返回码。新建一个 MAT1 并把  
`PSHELL.MID1` 指向它没有用：新实体同样是  
`DEFINED = NO`。

**求解 deck 必须有项目材料。** 把零件的材料值给它，
这些值会被写进 PSHELL 已经指向的那个 MAT1 里，然后在 ANSA 内部
读回来：

```python
PARAMS["materials"] = {"A0071800068": {"name": "DP780", "E": 210000,
                                       "NU": 0.29, "RHO": 7.85e-9}}
# or the same map in a file:
PARAMS["material_map"] = r"<project>/materials.json"
```

`require_materials` **默认为 True**：在没有 `materials` /
`material_map` 的情况下索要 `.nas` 就是错误，零件会被停放在 `_failed/`，
而不是带着 CAD 导入占位符导出。没有条目的零件
同样被拒——没有兜底，而这正是它堵住的 bug：在
B004 试点里，占位符带着 `NU = 0.30`，而材料表上写的是
`0.29`。绑定器还会拒绝 PSHELL 引用零个或
多个 MAT1 实体的零件，清掉多余的 `G`（否则它会在某些
求解器里覆盖 E/NU），并把 `E/NU/RHO/Name` 读回来。

只做前处理、停在 `.ansa` 的运行可以不带材料，
但那次运行**不是求解器就绪**的，日志里也这么说
（`material_proved: false`、`solver_ready: false`）。`require_materials=False` 是
导出材料未获证明的 deck 的唯一办法；它会记录
`material_unverified`，而不是悄悄放行。Casting / MidSurfAuto
的抢救路径不绑定任何材料，也不跑任何回读门禁，所以它们的 `.nas`
永远标记为 `solver_ready: false`。

**读求解器将要读的那个文件。** `scripts/nas_checks.py` 只用标准库
解析导出的 deck：

```
python scripts/nas_checks.py out/A001.nas --min-edge 2.5 --max-edge 7.5
```

它会因以下情况失败：没有壳；壳指向不存在的 PSHELL 或 GRID；PSHELL 的
MID 解析不到 MAT1；引用了多个 MAT1；`T` 不是有限值
或不为正；零件整个坐在 `T=1.0` 占位符上却没有
独立估计为它作证；零面积或折叠的壳；边超出
两个门禁；**游离孤岛**（<=20 个单元或面积 <1%）；并且当设置了上限时，
分量数超过 `--max-components`。以下情况它只记提示（不
判失败）：未使用的节点、各分量尺寸、以及夹在其他
料厚当中的那个 `1.0`。

`--thickness-estimate 1.0` 才能让一块实打实的 1 mm 面板通过：没有这个
估计，检查器分不清它和没被替换的占位符，就会判它失败。
`process_part.py` 调用门禁时会自动传入 `DetectSolidDescription` 的
估计值，所以真正的 1 mm 冲压件不会被自己的料厚误伤。
`--allow-debris` 把孤岛门禁变成提示。

`process_part.py` 每次导出都会自动跑这道门禁。失败会设置
`status = verify_failed`，把产物移到 `<out>/_failed/`，并让
交付路径保持不动。

**发布，不覆盖。** 保存与导出先写到
`A001.__stage_<run>.ansa` / `.nas`，只有门禁通过后才用 `os.replace`
挪到正式位置（`scripts/delivery_io.py`）。因此崩溃或被拒的运行
既不会在求解器期待成品 deck 的地方留下写了一半的文件，
也不会替换掉早先运行的好 deck。

### 0h. 移交之前先整理输出

跑完一批会在一个平铺目录里留下 900+ 个文件——540 个 `.ansa`、400 个 `.nas`，  
外加驱动日志。过一周谁也分不清哪个是成功、哪个是救回的。运行：

```
python scripts/organize_output.py --out <out>            # dry run, prints the plan
python scripts/organize_output.py --out <out> --apply    # move + write lists
```

它按 `汇总.csv` 的 `状态` 列分拣到各阶段文件夹，给每个文件夹写一份  
`_清单.csv`，并在根目录生成 `README.md`：

| 文件夹           | 来源                                               | 内容                                                           |
| ---------------- | ------------------------------------------------ | ------------------------------------------------------------------ |
| `00_总表`         | `汇总.csv` + 报告                         | 四份汇总 CSV，先读这些                            |
| `01_紧固件`         | `hardware`                                       | 标准件，只有 `.ansa`，没有网格                              |
| `02_Skin成功`      | `done`（干净）                                   | `.ansa` + `.nas`                                                   |
| `03_Skin失败`      | 所有非 `done`                                   | **只有处理记录**——一份带 `去向` 列的表，没有产物   |
| `04_Casting成功`   | `rescued`、`rescued_var`                         | `.ansa` + `.nas`                                                   |
| `05_最终失败`        | `timeout`、`casting_partial`、`casting_failed`   | `.ansa`（供调试）+ 原因                                   |
| `06_非钣金_未纳入`      | `not_sheet_metal`                                | 玻璃 / 泡沫 / 厚件，不计入交付            |
| `07_有疑问_需复核`      | `done` 但 >1 个分量，或有检查不通过        | `.ansa` + `.nas`；已交付但需要人看一眼的 deck          |
| `08_焊点` / `09_焊缝` / `10_粘胶` | `--refs` + `--beads`               | 连接参考 CAD（硬链接）、焊缝候选清单        |

`07` 正是这次拆分的意义所在：“产出了一个 deck”和“产出一个  
信得过的 deck”是两个不同的说法。一个划出了网格、却变成两个不连通  
体的零件进 `07` 而不是 `02`，所以交付计数永远不会把它藏起来。

`08/09/10` 只有在你传入连接库时才会填上：

```
python scripts/organize_output.py --out <out> --refs <dir with R*_WELD/R*_ADHESIVE> \
       --beads <weld_beads.json> --apply
```

R 零件是硬链接的（每个几十 MB，绝不要复制），  
不改名，并列入 `清单.csv`；`09_焊缝` 收下所有最长维度 >= 20 mm 的焊接体，  
作为*候选*清单。要说“候选”，不要说“焊缝”：一条 8 mm  
的焊核链被 0.35 mm 的容差并在一起也会显得很长。在 553 个参考件的  
BIW 模型上，13 个 R 零件展开成 6 288 个体，P50 = 8.0 mm，其中 599 个  
>= 20 mm——这个库里大部分是焊点参考，不是缝焊。

这个脚本处理了两个陷阱，两个都实实在在踩到过：

- **同一个件号存在两份。** Skin 那一遍把 `<id>.ansa` 写在  
  输出根目录；Casting 那一遍把*好的*那份写进 `out/casting/`。根目录  
  的副本是失败的 Skin 数据库，而且总是更小（某个零件上 8.2 MB 对  
  13.6 MB）。脚本优先取 `casting/`，把过时的副本停放到  
  `_工作目录/_旧版本_Skin阶段/`。信任任何一份之前先按大小核一下。
- **在 `汇总.csv` 里没有行的零件**是失败运行的遗留物。它们被送到  
  `05_最终失败`，不是悄悄丢掉。

这个脚本是幂等的：已经分好类的文件原地不动，所以部分批次之后重跑  
是安全的。它的对账表会打印 `应有件 / 待移动 / 已在位`，  
并标出任何文件数与汇总对不上的文件夹——把  
非空的 `差 N` 列当成 bug，不要当成舍入误差。

## 真正要紧的决策规则

**`max_thickness` 是过滤，不是截断。** 超过上限的零件返回 0，  
变得与实体无法区分；`T` 等于上限并不能证明发生了  
截断（有四个零件在 3.0 和 6.0 两个上限下都确实是 3.000 mm）。

**关于“这是不是钣金”，Skin 给不出可靠答案。** 在一个模型上，即使上限放到 40 mm，  
它仍对 13 个零件返回 0。先修复，再 Casting——按这个顺序。

**放弃之前先修复。** 先 `base.checks.general.Geometry()`，然后循环调用 `try_fix()`，  
盯着 FACE 数量（`try_fix` 什么都不返回）。**不要**在后面接  
`RebuildTopology`——在 B#### 上它让 Skin 直接掉回 0，而且  
在检查本来能修好的地方它也会失败。`base.CheckAndFixGeometry` 在 v24 已弃用，  
并且会悄悄跳过 GUI 默认检查中的两项。

**中面归谁。** `base.Skin(apply_thickness=True, new_pid=True,
new_part=True)` 把它放进自己的 part，并带一个 `T` 等于实测  
壁厚的 PSHELL。要通过新建的那个属性来选中它，**绝不**用 face-id 的差集——  
Skin 会重新编号面。

**一个零件一个 T，取自中位数。** `CreatePropertiesFromShellsThickness` 会在冲压件上把  
圆角区域拆出一个虚假的第二料厚；只把它用于真正  
变厚度的几何。

**厚度是量出来的，不是提示。** Skin 把它写进去；`MidSurfAuto` 的 `thick`  
参数只用来给检测播种；Casting 的料厚落在单元上。三者一致。

## 真正费过时间的坑

- `base.GetShellThickness(deck, entity)` 接收的是**实体**，不是 id。
- 重新打开保存过的 `.ansa` 之后，即使单元存在，  
  `CollectEntities(deck, prop, "SHELL")` 也返回 0。要通过单元卡片的 `PID` 关联壳。
- NASTRAN 节点是 `GRID`，不是 `NODE`；计数为零不是不存在的证据。  
  坐标是 `X1/X2/X3`，连接关系是 `G1..G4`；用  
  `CollectEntities(deck, shell, "GRID")` 读取连接关系。
- `base.ElementQuality` 能解析 `ASPECT`、`SKEW`、`WARP`、`TAPER`、`CRASH`、  
  `SQUISH`；`JACOBIAN` 与 min/max length 返回字符串 `'error'`——那些要用  
  `base.CalculateOffElements(details=True)`。
- `base.checks` 只有 `general`、`geometry`、`mesh`、`penetration`。
- `base.SaveAs` 与 `Output*` 返回 `0`/`1`；要检查写出文件的大小。
- `base.IsPartForSkin` 两个方向都会错，而且对它的容差并不单调  
  （螺栓返回 False，6 个面的实体块返回 True）。绝不要单凭它  
  做决定。
- 命名约定不是分类：在某个保险杠模型上，`_P_` 与 `_WP_` 只是  
  碰巧对得上。
- `mesh.BatchGenerator()` 忽略目标尺寸，改 `SaveMeshParams` 也修不好  
  （`references/field-notes.md`）。
- 一个文件一个零件：`session.New("discard")` + `base.Open(cat)`，然后 `SaveAs`。  
  再打开第二个 CATPart 会**替换**数据库，而不是合并。


## 汇报

报出单元数、实际量得的单元尺寸，以及逐零件的  
厚度表。三个声明要分开：网格存在、厚度是  
量出来的、模型在工程上有效（没有任何自动步骤断言第三点）。  
还要说明零件是各自独立划网格的，因此彼此不共享节点。

## 随附资源

- `scripts/split_step.py`——**装配 STEP 的起点**：每个零件一个 STEP，  
  装配变换已烘焙进去，分类到 `01_sheet` … `11_solid`，  
  并附 `_parts.csv` 供人工复核。纯 Python，不需要 ANSA。
- `scripts/process_part.py`——单件流水线：名称/件号门禁、分类、  
  修复、`Skin`、命名、划网格、保存 + 导出。
- `scripts/process_folder.py`——文件夹驱动：`_progress.jsonl`、续跑、分块、  
  worker 子集、强制异常清单。
- `scripts/mesh_engine.py`——只做网格划分（`mesh.Mesh` 或批处理网格）。
- `scripts/casting_midsurf.py`——**第二遍处理**：`MiddleGeometry`（只出面）然后  
  用选定的引擎。每个 Skin 拒绝的零件都用它。接受 `folder` 或单个  
  `catpart`。
- `scripts/casting_batch.py`——同样的第二遍处理，但**每个零件一个 ANSA 进程**，  
  带单件超时：挂住的零件只损失它自己，不会拖累整个队列。
- `scripts/parallel_batch.py`——在一个文件夹上跑 N 个 ANSA 批处理进程，走 MCP 之外  
  的路径：硬链接切片、每 worker 进度、卡死看门狗、自动重启。  
  这是跑几百个零件唯一理智的办法。
- `scripts/make_summary.py`——为跑完的 `parallel_batch` 出报告的纯 Python 工具：  
  读取 `_progress.jsonl`，套用 0f 的门禁（包括“`.nas` 是否真的带了  
  `MAT1`”和“两行是否共用一个输出路径”），写出四份  
  交付 CSV，并能扫描每个 deck 找出不连通分量。
- `scripts/organize_output.py`——把平铺的输出目录分拣进 0h 的各阶段  
  文件夹（包括 `07_有疑问_需复核` 以及连接文件夹  
  `08_焊点`/`09_焊缝`/`10_粘胶`），每个文件夹写一份 `_清单.csv`，根目录写一份  
  `README.md`。幂等，默认 dry-run。每次  
  移交之前都要跑它。
- `scripts/volume_geom.py`——**体积门禁，第 1 部分**：封闭 CAD 体 -> 在 2.5 mm 面片网格上  
  用散度定理算体积。在 ANSA 内运行，每个体约 40 s。  
- `scripts/volume_check.py`——**体积门禁，第 2 部分**：逐零件把 `A_mesh x T` 与该  
  参考值比对。纯 Python，读取 `.nas` deck，任何零件超出容差就以退出码 1 结束，写出  
  `体积校验.csv` / `体积超差清单.csv` / `体积无法校验清单.csv`。  
- `scripts/deck_stats.py`——直接从 `.nas` 出逐 deck 统计：四边形比例、每 1k 单元的自由  
  边，以及用 `--blocks` 出各分量面积与 bbox。靠它才能  
  把真正碎片化的中面和内外壁式的零件区分开。
- `scripts/casting_midsurf.py`——**第二遍处理**，两条路径：`autosurf`（默认，  
  `MidSurfAuto`，一张连续补片，约 70 s/件）与 `middle`（`MiddleGeometry` +  
  你自己的引擎，约 8 s/件，离散面）。见 0e。
- `scripts/rescue_midsurf.py`——较早的独立 `MidSurfAuto` 封装；已被  
  `casting_midsurf.py --casting autosurf` 取代，留作零散单件使用。
- `scripts/inspect_model.py`——只读体检：实体计数、逐零件的 bbox 与  
  面积、属性厚度、deck 判决。
- `scripts/nas_checks.py`——**导出门禁**：只用标准库把 `.nas` 解析回来，
  证明壳、属性/节点引用、每个 PSHELL 一个材料、厚度、边长门禁和分量数。它运行在
  `process_part.py` 内部、逐 deck 运行于 `make_summary.py`，或
  对单个文件单独运行。
- `scripts/material_binding.py`——项目材料 -> 零件已经指向的那个 MAT1，
  带回读，且不回退到导入占位符。
- `scripts/delivery_io.py`——暂存命名、原子发布，以及 `_failed/`
  保留：被拒的运行永远不会覆盖好的 deck。
- `tests/`——四个离线测试套件（49 项检查）：`test_nas_checks.py`、
  `test_material_binding.py`、`test_delivery_io.py`、
  `test_process_part_glue.py`。不需要 ANSA，不需要 licence：
  `python skills/ansa-midsurface-mesh/tests/test_nas_checks.py`
- `references/ansa-api-verified.md`——精确签名、版本、阴性结果。
- `references/step-splitting.md`——*一个文件，多个零件* 背后的测量：
  实体计数、7 800 个面的验证、三个入度为 0 而会弄坏导入的实体、
  bbox 误差倍数、变换方向。
- `references/field-notes.md`——上面那些规则背后的测量。
