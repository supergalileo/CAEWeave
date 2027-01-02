# CAEWeave 本地工程知识库 V0.6

可以查书籍正文、规范中的表格行、过去的报错和类似案例，也可以核对模型文件版本。基础命令行和 DOCX 提取需要 Python 3.10+ 和带 FTS5 的 SQLite。MCP 服务使用项目已有的 MCP SDK。整个流程无需 ANSA、META 或求解器。

如需提取 PDF 文字层及检索相关段落，在仓库根目录运行 `python -m pip install ".[knowledge]"`。后续建库和启动服务都使用这个 Python 环境。从 V0.2 或更早的库升级后运行一次 `python -m caeweave_kb index --cards-only`。重新连接服务，在 `kb_status` 中确认版本为 `0.6`。

## 公式与表格复核

打开个人库的 `processed/index.html`，在书名下选择“公式与表格复核”。也可以在阅读页点“本页复核”，按当前 PDF 页序筛选。用“清除筛选”回到全书。页面在浏览器内运行，可以直接搜索公式编号、LaTeX 命令、表号、单元格文字及三套模型的读数。

| 视图 | 适用范围 | 建议核查 |
|---|---|---|
| 公式 | 含文字层页面中的居中独立图片、扫描页右侧编号公式和部分居中算式 | 对照裁图检查上下标、导数、希腊字母、正负号和括号。原始 LaTeX、对照读数分别显示 |
| 表格 | 有表题和格线的扫描表、带“续”标记的相邻页、手册中已有的材料表格 | 黄色格、合并列、表内插图和空值应核对原图。空白未必代表原表为空 |
| 低分行 | v6-small 识别时置信度低于 80% 的行 | v4 和 v5-mobile 在原行裁图上复读。可定位另外两套一致但不同于原文的行，以及没有一致读数的行 |

模型一致性仅反映读数是否匹配。比对时忽略空白和常见负号形态，保留小数位与大小写。v4 和 v5-mobile 仅用于交叉核对。已有的整书 OCR 测试要求保持不变。未检测出的行、无框表、行内公式以及复杂多行算式可能遗漏。脚本不执行 LaTeX，也不将候选结果自动写入正文索引、材料库或 MCP。

### 本机生成

使用 `.[materials]` 环境和已导出的 V0.5 阅读副本。新书先按下一节完成阅读副本导出。将 `BOOK_ID` 换成目标书籍卡片编号。

```powershell
python -m caeweave_kb ocr-models --install latex --install v5-mobile --install v6-small
python -m caeweave_kb ocr-detail BOOK_ID --json
```

公式模型使用 [RapidAI/RapidLaTeXOCR 的发布文件](https://github.com/RapidAI/RapidLaTeXOCR/releases/tag/v0.0.0)，由 ONNX Runtime 在本机 CPU 上推理。安装会校验 `encoder.onnx`、`decoder.onnx`、`image_resizer.onnx` 和 `tokenizer.json` 的指纹。离线安装可使用 `ocr-models --install latex --from-dir 本地目录`。推理和阅读均无需联网。

复核页位于当次完整导出目录的 `review/index.html`。页内可下载公式 Markdown 和全部结果 JSON。每次执行 `ocr-detail` 会生成一组独立数据文件，保留旧结果并更新入口。重新执行 `ocr-export` 会创建新阅读副本，需对新版重新执行 `ocr-detail`。模型缓存位于 `indexes/ocr-v06/`。

`results.json` 中，`math` 记录公式图、识别原文与问题提示。`tables` 中的扫描格坐标对应旋转校正后的页面，`rotation` 单位为度。`unassigned` 保留没有对应格线的表题候选，包括正文提及的表号。`votes` 保存原始框、图像尺寸和各模型读数。所有页序从 1 开始。像素坐标和 PDF 点坐标均以左上角为原点，分别标注 `raster_px`、`deskewed_px` 或 `page_pt`。

如需保留逐式对照记录，在个人库 `reviews/原书SHA256/equations.json` 中保存 `source` 和 `items` 数组。每条记录使用 `results.json` 对应公式的 `key`、`proof`，并填写 `latex` 和 `by`（`AI` 或 `user`）。再次运行 `ocr-detail` 时会核对原件及裁图指纹，读数并列展示。请与原书一起保护这些文件。

公式还可填写 `note` 和 `state`。默认状态 `checked` 表示已对照图像。`source` 表示印刷内容可读但原式存疑，`unresolved` 表示符号无法确定。复核页可分别筛选这两类疑点。统计中的 `checked` 包含全部已有对照记录的公式，其中仍有疑点的数量单列为 `formula_questions`。复核页地址末尾可以加 `#` 和公式或扫描表的 `key`，直接定位到同页中的指定项目。

扫描表逐格记录放在同目录的 `cells.json` 中，顶层包含 `source`、阅读版本 `edition` 和 `tables`。每张表需要 `key`、`code`、`page`、裁图指纹 `proof` 和 `items`。每格以原网格的 `row`、`col`（从 1 起）、`box`、`original` 定位，记录 `by`、`value`、`note` 和 `state`。可选状态包括确认原读数 `confirmed`、修正 `corrected`、插图说明 `figure`、空白 `blank` 及上述两类疑点。推断值可另存为 `normalized`，不覆盖原文。表格结构错位时，可在表内附 `structure`，用 `xs`、`ys` 和 `rows` 记录格线坐标与逐行单元格（`value`、`rowspan`、`colspan`），合并格只记录左上角。导出保留 `original_rows`。原件、阅读版本、图像或原格读数不匹配时会停止发布。请先核实差异再更新记录。

## 本地 OCR 与扫描书阅读

已有阅读副本时，直接打开个人库的 `processed/index.html`。输入关键词、选择章节或输入 PDF 页序定位原页。勾选“仅看需复核页”可筛出含置信度低于 80% 的行或未读出文字的 OCR 页。高置信度也可能认错数字、上下标和符号。原 PDF 保留为核对依据，分章 Markdown 用于阅读和整理。

### 首次运行

本版的批量识别以**指定手册和已完成逐格复核的材料库**为测试依据。先按下文完成登记和表格建库。将下例的 `BOOK_ID` 换成这本手册的卡片编号。若已完成测试且模型和材料库未变动，可直接从 `coverage` 开始。

```powershell
python -m pip install ".[materials]"
python -m caeweave_kb ocr-models --install v5-mobile --install v6-small
python -m caeweave_kb ocr-test BOOK_ID
python -m caeweave_kb coverage --scans
python -m caeweave_kb ocr-export BOOK_ID --jobs 2
python -m caeweave_kb ocr-scans --model v6-small --jobs 4
python -m caeweave_kb text "拓扑优化" --kind reference
```

- 模型在 CPU 上运行。`ocr-models` 单独执行时只查本机。加 `--install` 时从 RapidAI 的 RapidOCR 固定版本下载检测与识别权重到 `ocr-models/`，核对 SHA-256。离线安装可同时指定 `--from-dir 模型目录`，目录应直接包含同名 ONNX 文件。v4 随 RapidOCR 运行库提供。识别、测试和检索均在本机完成。
- `ocr-test` 默认比较 v4、v5-mobile 和 v6-small。只安装一个候选时使用 `--model v6-small` 等限定本轮对比。结果保存在 `reports/ocr-v05/对比报告.md`、`benchmark.json` 和 `cells.json`。重跑会更新本轮结果。
- `ocr-scans` 只处理已登记的最新版、未处理、整份无文字层且含图像的书籍卡片（`reference`）。`ocr-export 编号` 可单独导出已固定指纹的 PDF，也可以重新导出。两个命令只在无文字层且含图片的页面启动 OCR。图文混排页保留文字层和预览图。指定材料手册还会带入原材料库的表格和原图链接，保留复核结果。其他书的复杂表格和公式仍需查看原件。
- `--jobs` 可取 1 至 8，机器繁忙时建议 1 至 2。每页完成后写入 `indexes/ocr-v05/`，原件、模型、页序及测试协议匹配才复用。中断后重复同一命令即可继续。完整导出后自动重建已登记卡片的索引。若发布索引时被占用，可关闭相应的长事务后运行 `index --cards-only`，无需重复识别。

### 测试标准和适用范围

| 检查项 | 测量方法 | 允许批处理的条件 |
|---|---|---|
| 中文正文 | 将固定 12 页渲染成图片，逐页计算文字层中连续三字中文片段被找回的比例，重复片段按出现次数计算 | 至少 90% 且不低于 v4 |
| 复核难格 | 从原图按坐标裁出 1,539 格，盲识别后与复核记录逐格比对，只忽略空白和常见负号差异 | 比 v4 提高至少 5 个百分点 |
| 普通数字 | 从旧版两路读数相同的格子中按位置固定抽取 400 格 | 至少 98% 一致 |

三项均满足才允许该模型识别扫描页。原件、材料库、测试协议或模型指纹变化时需重新验证。正文指标不惩罚额外识别出的文字，不衡量英文、公式或版面顺序。难格与普通数字都使用已有记录作参考，不能推算整书准确率。通过测试只表示可用于正文检索。OCR 结果不会回写材料参数库。

### 产物和权限

`processed/编号/v版本/current.json` 指向完整的导出目录。目录内有离线阅读页、`README.md`、`chapters/`、预览图、`manifest.json` 和 `pages.jsonl`。JSONL 每页一行，包含提取方式、原书页序和文字。OCR 行还保留识别图的宽高、像素四角坐标与置信度。普通 `index` 只合并与原件匹配的已发布 OCR 页，跳过 Markdown，避免重复入库。扫描命中标注“OCR 待核”。`coverage --scans` 仍列出已处理的扫描书，`ocr_empty_pages` 标出 OCR 后无文字的页序。

阅读副本、缓存、报告和索引均含个人资料，请和原件一起保护。OCR 不改变 MCP 权限，已有的正文授权同样适用于新增 OCR 文字。分享前请检查卡片上的 `mcp_catalog`、`mcp_text` 和 `external_sharing`。

## 按牌号查材料参数

已建库时直接用浏览器打开个人库的 `materials/index.html`。查询页在本机运行，保留整个 `materials` 目录及原书相对位置即可查看表格、原图和原书。输入牌号会优先选择精确匹配，也列出同系列候选。按材料或状态切换后，再用模型、表号或表头筛选。表格下方可以展开原图、跳到 PDF 数据页，或者复制当前分表。

```powershell
python -m caeweave_kb material DP600
python -m caeweave_kb material Q235 --model Johnson-Cook
python -m caeweave_kb material A3 --table 2-220 --json
python -m caeweave_kb material 6061 --prefix --limit 10
```

命令行默认精确匹配，忽略大小写、空格和连字符。括号内的牌号也参与检索。热处理状态和强度等级按书中条目分别保留。Q235B 不会套用 Q235 的参数。只有正文或公式的条目显示原书页序。表格结果用 `--offset` 和 `--limit` 翻页。

### 首次生成与重建

V0.4 的表格识别只适配《有限元分析常用材料参数手册》2020 年第 1 版的一份已核对 PDF。会比对 SHA-256，其他排版或文件版本不会套用这套规则。安装包不含原书、图片或材料库。需要用自己的原件，在个人库中登记并查到它的卡片编号。

```powershell
python -m pip install ".[materials]"
python -m caeweave_kb search "材料参数手册" --kind reference
python -m caeweave_kb materials-build BOOK_ID --jobs 4
```

上面最后一条命令中的 `BOOK_ID` 需替换为实际编号。识别使用本地 RapidOCR，基于书签和表题配对图片，分割单元格，按字形复核数字和常见表头。缓存保存在 `indexes/handbook-v04` 以便中断后续跑。普通 `index` 不启动 OCR，材料库可单独重建。图片、识别缓存、数据库和查询页都含个人资料，应与原件一起保护。

### 结果和复核

- `materials/parameters.sqlite3` 保存材料、表题、页码、单元格坐标、OCR 原始读数以及可配对的参数。完整网格在 `fragments` 中，`parameters` 只收录可识别的表头和数值组合，不能覆盖所有复杂表格。JSON 输出的 `parts[].rows` 按单元格保存文字、识别状态和原始置信度。
- `agree` 表示两种识别读数一致，`symbol` 表示表头字形匹配，`ocr` 为单一 OCR 读数，`reviewed` 表示已对照原图。黄色的 `uncertain` 或 `conflict` 需优先核对，`unresolved` 表示对照原图后仍有歧义。待确认的表头或读数不生成参数对。置信度只反映 OCR 原始输出。空白格和合并延续格不能作为零值。
- 如有个人复核记录，务必备份 `materials/cell_reviews.json`。材料库重建时会逐条校验原书指纹、页序、分表、行列、裁切坐标、原图像素指纹和原读数。记录重复或校验失败时会停止发布。修改读数时保留原定位、原读数和指纹，修改 `value` 后重建。仍无法辨认的内容用 `null` 表示，并在 `note` 中说明原因。不要将个人记录或报告提交到仓库。
- 查询页中的“逐格复核记录”和“待确认清单”可查看本批修改前后的读数及原格图片，点击图片查看整张表。行列从分表左上角的 1 开始，表头计入行数。修改统计包含排版变化。数据库中的 `cell_reviews` 保存同一批记录，`fragments.observations` 保留原始识别结果。
- 同一格内有多个明确的参数时，可在该格的个人复核记录上设置 `"inline": true`，把 `value` 写为 `R₀=2×10⁻³ s⁻¹，K=0.0020` 这样的格式。全角逗号分隔各项，数值和单位间留一个空格。重建后各项共用原格行列，按参数名区分。没有显式标记的复合格保持原样。
- 识别结果保留原表单位，不自动换算。相同牌号下的多张表分别展示，需核对原书的来源、单位制、温度、应变率及材料状态。即使没有黄色标记，也不能据此认定数值已验证。材料库不直接写入求解器。
- MCP 的 `kb_material` 检查授权后的手册版本和来源指纹，只返回材料名、模型表题、表号、单位制和页序。参数与图片仅在本机查询。原书索引的状态以最近一次 `index` 为准。撤销授权并重建正文索引后，MCP 会停止提供该手册的材料定位。

## 先试三个公开样例

在仓库根目录打开 PowerShell。首次运行以下两条命令，建立演示库并登记三个样例。已有 `out/kb-demo` 和这三张卡时，直接查询即可。

```powershell
python -m caeweave_kb --root out/kb-demo init --repo .
Get-ChildItem examples/knowledge/*.json | ForEach-Object { python -m caeweave_kb --root out/kb-demo import-card $_.FullName }
```

```powershell
python -m caeweave_kb --root out/kb-demo search "ERROR #2452"
python -m caeweave_kb --root out/kb-demo search "副车架 扭转刚度" --kind case
python -m caeweave_kb --root out/kb-demo search "白车身" --kind model
python -m caeweave_kb --root out/kb-demo get case-subframe-torsion-showcase
```

第一个查询应定位到重复写入 `BEGIN BULK` 的报错行。最后一条能看到扭矩、测点、单位、质量告警、适用限制和证据路径。刚度数值只针对该案例的工况。合成 mini BIW 只用于测试卡片生成。

三种可编辑样例为[文献及排障记录](../examples/knowledge/reference.errors.json)、[副车架案例](../examples/knowledge/case.subframe.json)和[合成模型](../examples/knowledge/model.mini-biw.json)。导入时按当前签出的文件字节计算指纹。导入不会重新执行或验证案例中的工程计算。

## 建立个人资料库

安装 CAEWeave 后可将下文的 `python -m caeweave_kb` 换成 `caeweave-kb`。默认路径是用户主目录下的 `CAE-Knowledge`。自选位置可以在当前 PowerShell 会话设置 `$env:CAEWEAVE_KB_ROOT`。单次调用的 `--root` 优先级最高。每个库使用独立的配置、卡片和索引。

```powershell
python -m caeweave_kb init
```

首次初始化选择空目录，重复执行会保留已有配置和记录。资料库自带忽略所有内容的 `.gitignore`。正式资料建议保存在代码仓库之外。

| 目录 | 放入的资料 | 自动创建的卡片类型 |
| --- | --- | --- |
| `01-Books` | 教材、书籍 | `reference` |
| `02-Standards` | 规范 | `standard` |
| `03-Manuals` | 软件手册 | `manual` |
| `04-Papers` | 论文 | `paper` |
| `05-Cases` | 案例说明、计算摘要 | `case` |
| `06-Models` | 模型文件 | `model` |
| `07-Experience` | 个人经验和错误复盘 | `experience` |
| `08-Materials` | 材料资料 | `material` |

### 批量收录

将资料放入上述分类目录或其子目录，再运行以下命令。

```powershell
python -m caeweave_kb index
python -m caeweave_kb list
python -m caeweave_kb search "RBE2"
```

- `index` 递归扫描这八个目录，跳过点号开头的文件和目录、链接、未支持的扩展名和已经登记的路径。新文件按相对路径生成稳定编号。已有 JSON 卡片保留原文。
- UTF-8 的 MD、TXT、RST、CSV、JSON 支持正文检索，单个来源最多 8 MiB。超过限制或无法解码时会报告提示，只索引卡片。PDF 和 DOCX 按下节的规则提取。EPUB、HTML、旧版 DOC、Excel、PowerPoint 只登记文件和卡片信息。
- NAS、BDF、FEM、INP、K、KEY、ANSA、CDB、RAD、STEP、STP、IGS、IGES、X_T、OP2、H3D、ODB 在任一分类目录均按模型登记。模型目录只自动收录这些格式。模型和附件按块计算 SHA-256，不把节点、网格或结果文件正文放入全文索引。
- 文件状态以最近一次登记或重建为准。更新文件或手工编辑卡片后再次运行 `index`。仅重建已登记卡片可用 `index --cards-only`。完整重建会重新读取已登记文件计算指纹，大模型库应预留读盘时间。

### 查正文和扫描件

`index` 自动处理卡片主文件 `source`。模型和关联附件不参与 PDF、DOCX 正文提取。无需将原件传到外部服务。

```powershell
python -m caeweave_kb coverage --scans
python -m caeweave_kb coverage --json
python -m caeweave_kb text "白车身 灵敏度" --kind reference --limit 5
python -m caeweave_kb text "扭转刚度" --kind standard
python -m caeweave_kb text "BIW 板厚 灵敏度" --semantic
```

- PDF 逐页读取文字层，页序从 1 开始，包含封面。卡片没有手工目录时，`sections` 优先使用文件里的书签。整份 PDF 没有文字且检出图片时列为 `scan`，保留目录。普通索引不会启动 OCR，已有的匹配阅读副本会补上图片页正文。
- DOCX 从主文档按顺序读取段落和表格行。段号从 1 开始，空段落占号。表格单独按表号和行号定位。只检索非空内容。页眉、页脚、批注、图片和已删除的修订内容不在提取范围。正文 XML 上限为 64 MiB。
- `coverage --id 编号 --json` 提供逐文件统计。PDF 的 `no_text_pages` 列出无文字的页序，`table_image_candidates` 列出同时出现表号和图片的候选页。存在文字层并不能保证表内数值可检索。公式、参数和单位请核对原件。解析失败和缺少依赖分别标为 `error` 和 `unavailable`。已成功提取过的文件若遇到这两类错误，重建会中止并保留上次索引。
- `text` 返回本地摘录、文件编号和位置。可按 `--id`、`--kind`、`--revision` 筛选，用 `--offset` 和 `--limit` 翻页。默认要求所有词在同一位置的正文、标题、关键词或章节中命中，且至少一个词命中正文。相同文件指纹和位置只返回一次。
- `--semantic` 使用工程同义词扩展检索，从最多 240 条候选内容中用本地 TF-IDF 和潜在语义分析排序。例如 BIW 可以找到白车身。相关结果可能只匹配部分条件，需要复核上下文。

### 手工登记

无需原件即可记录一条经验。手工登记生成 JSON 文件并立即加入索引。

```powershell
python -m caeweave_kb add experience --id weld-check --title "焊缝刚域检查" --tag RBE2 --summary "记录重复从属自由度和刚域归并前提，复核焊缝表示。"
python -m caeweave_kb get weld-check
```

需要自定义编号、依赖或关键词的文件，建议先用 `add` 登记，再运行首次目录扫描。下面假设两份模型文件已放入默认库。所有命令行文件路径以当前工作目录为基准。

```powershell
$models = Join-Path $HOME 'CAE-Knowledge/06-Models'
python -m caeweave_kb add model "$models/main.fem" --include "$models/body.nas" --id frame-01 --title "副车架基线" --tag RBE2 --solver "OptiStruct 2020" --analysis "静力扭转" --units "mm-N-s"
python -m caeweave_kb get frame-01 --revision 1
```

`--include` 和 `--tag` 可以重复。依赖清单由使用者明确列出，程序不解析模型中的 INCLUDE 卡片。若修改了源模型，应保留旧版本文件，用相同编号和新的 `--revision 2` 登记新版及其完整依赖。不同版本的字段相互独立。程序不会猜测单位、材料、连接或验证结论。

### 引用原盘文件

`library.json` 中的 `roots` 存储外部目录别名。内置的 `personal` 指向本库目录。可以在初始化时用 `--repo .` 登记代码仓库，或在配置中追加映射，例如同级目录。

```json
{
  "format": 1,
  "roots": {
    "archive": "../CAE-Archive"
  }
}
```

映射路径相对资料库根目录解析，也可以使用绝对路径。用 `add` 指定外部原文件即可，无需复制大模型。外部目录不参与自动发现。换盘时只需修改映射并重新索引。只有可信目录才应加入映射，导入别人提供的卡片前请核对文件引用。

### 卡片与版本

`records/*.json` 是可用文本编辑器维护的原始卡片。每张卡片需要 `kind`、`id`、`revision`、`title` 和 `scope`。编号与正整数版本号的组合在库内唯一。可选 `keywords` 为字符串数组，也可以增加 `passages`、`runs`、`diagnosis` 和 `limitations` 等结构化字段。

文献用 `source`，模型用 `entry` 和 `includes`，多来源案例用 `sources` 具名对象。每个引用包含目录别名 `root` 和目录内的相对路径 `path`。批量手写的卡片可直接放入 `records` 后运行 `index`。单张导入使用 `import-card <文件>`，它会补齐可读取文件缺失的 SHA-256，已有指纹保持不变。

| 状态 | 含义 |
| --- | --- |
| `ok` | 未发现文件引用异常，也可能是无附件的笔记。与工程验收无关 |
| `missing` | 原件或列出的依赖缺失。卡片仍可查询 |
| `changed` | 文件与已登记指纹不同。重建时排除该文件的新旧正文，保留卡片 |
| `unverified` | 文件存在但卡片没有指纹。可搜索，需核对来源版本 |

同一条目存在多种问题时详见 `get` 的 `issues`。更换文件后用新版本登记。若需要取消收录，移出对应卡片并把原件移出自动发现目录，再运行 `index`。若只想停止自动登记，使用 `index --cards-only`。

## 检索与备份

中文按连续字串检索，英文和数字按词匹配。搜索 `RBE2` 不会命中 `RBE20`。多个词用空格分隔，同一张卡片及其某一个来源需同时满足所有词。`search` 合并卡片和正文结果，每个版本最多显示一次。命中文本文件时显示原文行号，PDF 和 DOCX 显示页、段或表格行，命中卡片时显示卡片位置。

```powershell
python -m caeweave_kb search "副车架 扭转" --scope personal --limit 10
python -m caeweave_kb list --kind model --all-revisions --json
python -m caeweave_kb search "RBE2" --kind experience --json
```

默认只检索每个编号的最新版本。命令成功返回 0，参数错误或读取失败返回 2。无命中时 JSON 输出空数组。重建会先生成临时数据库，遇到损坏卡片、重复版本或路径越界时保留上一次可用的索引。请串行执行资料写入和重建。

备份 `library.json`、`records` 和所有原件，包括外部映射目录中的文件。`indexes/knowledge.sqlite3` 可重新生成，含可读取的资料片段，需与原件同等保护。`scope` 是筛选标签，不能代替访问权限。不同保密范围请使用独立库和文件系统权限。

## 连接 AI 客户端

### 控制可见范围

知识库服务使用本机 stdio 通信。客户端可以将工具返回的内容交给所连接的模型处理。只开放允许该模型查看的资料。默认的个人卡片、自动发现的原件和旧卡片不会自动对 MCP 开放。

| JSON 卡片字段 | MCP 可查询内容 |
| --- | --- |
| 两个标记均缺省或为 `false` | 不可见，包括标题、数量和检索命中 |
| `"mcp_catalog": true` | 只开放编号、版本、类型、范围标签、标题、作者、出版社、版次、出版年、ISBN、总页数、关键词、章节、PDF 页序及文件状态。隐藏个人笔记、原件路径和正文 |
| 目录授权并设置 `"mcp_text": "locations"` | 允许查询 PDF、DOCX 正文，只返回命中位置和书目信息。可以据此判断某个词是否出现 |
| 目录授权并设置 `"mcp_text": "excerpts"` | 额外开放最多 180 个字符的正文摘录及对应章节，仍隐藏原件路径 |
| `"external_sharing": true` 且未开启目录模式 | 完整卡片、已索引正文片段、相对来源路径和异常明细。导入前须确认所有关联来源均可开放 |

两项均开启时以目录模式为准。手工修改卡片后运行 `python -m caeweave_kb index --cards-only`，服务将在下次请求时更新。每个历史版本单独授权。撤回资料时需检查所有版本。删除或修改卡片后到重建成功前，旧索引仍然可查询。需要立即撤回时先停用对应服务。三个仓库样例使用完整卡片授权。复制模板用于自己的工程项目时应先清除该授权。

正文授权默认为 `off`。单独设置 JSON 中的 `mcp_text` 不会开启目录授权。通过命令行登记时，选择 `--mcp-text locations` 或 `--mcp-text excerpts` 会同时开启目录授权。以下两条命令分别演示只开放目录和允许查正文位置。第二条假设该 PDF 已复制到库内并且尚未登记。

```powershell
python -m caeweave_kb add reference --id book-01 --title "结构优化学习笔记" --mcp-catalog
python -m caeweave_kb add reference "$HOME/CAE-Knowledge/01-Books/教材.pdf" --id book-02 --mcp-text locations
```

如有现成书签，在 `records/book-01.v1.json` 的顶层补充类似以下的 `passages` 字段，随后重建索引。页序从 PDF 第一个页面算起，封面计为第 1 页。印刷页码可在卡片另存。

```json
{
  "passages": [
    {"level": 1, "chapter": "第 1 章 结构优化基础", "pdf_pages_1_based": [8]},
    {"level": 2, "chapter": "1.1 灵敏度分析", "pdf_pages_1_based": [10]}
  ]
}
```

```powershell
python -m caeweave_kb index --cards-only
python -m caeweave_kb sections book-01 "灵敏度"
```

### 注册服务

在已安装项目依赖的 PowerShell 环境中，从仓库根目录执行以下命令。已有同名服务时直接检查配置。

```powershell
$python = (Get-Command python).Source
$server = (Resolve-Path kb_mcp_server.py).Path
$library = Join-Path $HOME 'CAE-Knowledge'
codex mcp add caeweave-kb -- $python $server --root $library --scope personal
codex mcp get caeweave-kb
```

使用已安装的 wheel 时，也可以将 MCP 客户端的启动命令设为 `caeweave-kb-mcp`。一个服务固定连接一个库。启动参数 `--scope` 可重复，用于进一步收窄可见标签，省略时检查所有标签下的授权卡片。工具调用无法切换目录或扩大授权。若想单独体验公开示例，指定演示库目录和 `--scope public`。

### 十个只读工具

| 工具 | 用途 |
| --- | --- |
| `kb_status` | 查看服务版本、可查询的资料和正文块数量、只读状态 |
| `kb_material` | 按 `grade` 查手册表号及具体页序，支持 `model`、`table` 和 `prefix`，每次最多 20 张表 |
| `kb_search` | 检索卡片与授权文本，目录命中最多附前三条章节，可按类型和范围筛选 |
| `kb_search_text` | 检索 PDF 与 DOCX 正文，按 `id`、`kind`、`revision` 筛选，`offset` 从 0 开始，每次最多 20 条。可选 `semantic=true` 查相关段落 |
| `kb_get` | 查指定 ID 和版本，默认最新可见版本 |
| `kb_sections` | 按章节关键词或编号过滤书签。起始偏移 `offset` 从 0 开始，单次最多 40 条 |
| `kb_find_cases` | 检索案例 |
| `kb_find_models` | 检索模型 |
| `kb_model_info` | 核对模型版本、已登记的单位、依赖和文件状态 |
| `kb_compare` | 比较案例运行记录与 `current_context` 的字段。多个运行需指定 `run_id`。不推测缺失值或换算单位 |

可向 Agent 提问“在知识库里找与白车身板厚灵敏度相关的书籍，列出章节和 PDF 页序”。使用公开案例时可问“把当前弹性支承、760 N·m 工况与副车架案例对比，列出不同和缺失项”。

服务不执行模型操作，也不接收入库、写文件或任意路径读取请求。查询使用最近一次索引的数据。每次响应最多 64 KiB。目录记录只提供定位线索，正文、公式和工程适用性需要回到原件核实。
