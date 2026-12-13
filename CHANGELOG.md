# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Fixed（2026-12-13：DGM 论文 HTML 解析回归）

- `figure.ltx_table` 内以 `span.ltx_tabular` / `ltx_tr` / `ltx_td` 排版的表格（arXiv 2505.22954 表 1–2）不再展平成一行长文本，现构建为 TableIR 并输出管道表格；沿用既有 span 展开逻辑，colspan / rowspan 语义不变。
- 含长段 verbatim 文本的 `svg.ltx_picture`（如附录 C.3 Self-Improve Prompt）不再栅格化为 PNG：从 `foreignobject` 还原原文（保留缩进、规范化排版引号）输出为 Markdown 代码块；短 SVG 仍按图片处理。
- 算法伪代码题注的结构标签尾随空格不再丢失（`Algorithm 1Darwin` → `Algorithm 1 Darwin`）；`for` / `foreach` / `if` 关键字即使在加粗 span 内也参与嵌套判定，`end foreach` 正确闭合，缩进层级恢复。
- 测试基线 1083 passed / 4 skipped。

### Fixed（2026-12-09 第三批：静默失败消除）

上一轮审计确认、本轮修复的「不报错但结果不对」类问题：

**幂等 / 落盘**

- 幂等判定没有完成哨兵：主文件写完、sidecar/manifest 未写时崩溃，下一次运行会把它当成功跳过。现在只有在全部产物落盘后才写 `.arxiv2md-complete`，`find_completed_output_dir` 与批量索引都要求 marker 匹配 + 哨兵存在 + 非空 Markdown。注意：升级前生成的旧输出目录没有哨兵，会被重新转换一次（内容覆盖写，不会丢数据）。
- 单篇 `paper.manifest.json` 改为原子写（`.part` + rename），崩溃不再留下半截 JSON。
- 本地归档/HTML 的缓存目录原本每次调用都生成新的 `uuid4`，同一文件永远不命中缓存且目录无限累积；现以「解析后路径 + mtime + size」派生稳定 key，同一文件重复转换复用同一目录（旧 UUID 目录为惰性残留，可随缓存根清理）。

**Web 旁路**

- `--emit-result-json`、`--no-front-matter`、`--concurrency` 对 web 文章静默无效：现在分别输出结果 JSON 行、抑制 front matter、传入图片下载并发上限。

**Builders（LaTeX）**

- 表格单元只保留 `Plain`/`Para` 块，单元内的列表、嵌套表、引用块整块丢失；其余块类型现展平为文本保留。
- abstract 走文本扁平化时 `$...$` 丢失数学定界符、`\cite` 节点直接消失；abstract 现优先从 Pandoc meta inlines 重建为完整 IR（数学/引用保留），纯文本仅作 metadata 字段。
- 表格单元内的公式文本保留 `$...$` 定界符（原先与其他非段落块一起被丢弃）。

**Sources / Network**

- TeX 源文件读取用 `errors="ignore"`，非 UTF-8 字符被静默丢弃；新增 `utils/text.py::read_text_lossless`（UTF-8 失败退 latin-1，字节零丢失），TeX 读取点全部改用它。
- `UnsupportedProtocol` / `TooManyRedirects` 等确定性传输错误仍会耗尽整个重试预算；现立即返回/抛出 `NonRetryableNetworkError`，零退避。

**References**

- HTML bibitem 文本自带 `[1]` 时输出 `- [1] [1] ...`；权威顺序编号现在替换源文本里的旧编号。

**Tests / 守卫**

- 新增 HTML（默认解析路径）golden 快照（主文 / References），与 LaTeX golden 同一套 regen 流程。
- 测试基线 1079 passed / 4 skipped。

### Fixed（2026-12-09 第二轮全项目审计：锚点、公式、图形与参数断链）

**IR / Emitters**

- 非浮动块（带 label 的定理段落、代码清单）的 `anchor` 被 Markdown emitter 丢弃，`\ref` 交叉引用变成死链；所有块类型统一输出锚点。
- figure/table 优先用未去重的 `figure_id`/`table_id` 发锚点，重复题注 id 时输出两个相同 `<a id>` 且去重后的 `-2` 锚点无人引用；改为 anchor 优先。
- NumberingPass 的链接重定向只扫顶层 inline（两处 sweep 各有一份实现），List/BlockQuote/Algorithm 内的内部链接不被重指向；统一递归子块。
- 原始 `<a id>` 预扫描排在编号之后，自动编号可能抢占后文已有 span id；提前到编号前（块锚点仍按文档顺序认领，首个保留原名，重复者去重）。
- caption-only 表格丢失 anchor；空标题 section 输出裸 `#`；`$x$ $y$` 合并注解被误当作一对数学定界符剥壳；`\tag{\text{...}}` 不被识别导致 emitter 追加第二个 `\tag`；TAG_RE 现支持一层嵌套花括号。

**Builders（HTML / LaTeX）**

- 无 `<img>/<svg>/<object>` 的 figure 整块被丢弃（含代码清单、`span.ltx_tabular` 表格、caption + 面板文字；181 篇语料实测 270/3586）；现在按子内容构建，纯题注图仍不产出孤儿引用。
- LaTeX 图中嵌在 Link/Span/子图里的图片不被收集（语料约 2 张/篇丢失）；现递归收集并合并子图题注。
- `\newtcblisting` / `\newcolumntype` 等带 `#N` 的宏定义未清洗导致 Pandoc 中止；可选参数扫描在 `]` 处提前截断（`[title={x [y]}]`）；均已修复。
- 多行公式组在 `<table>` 形态下被合并成一个公式且只留首个编号；无编号行（`\nonumber`）被丢弃；现在逐行发射、保留无编号行。
- 嵌套表格的 `<caption>` 不再遮蔽外层题注。

**Sources / Network**

- TeX `/src/` 的确定性 404 / PDF-only 响应被当作瞬时错误重试（每主机 4 次 + 退避，镜像再一轮）；`TexSourceNotFoundError` 改为 `NonRetryableNetworkError`：实测每主机 1 次请求、零退避。
- `\input` 展开与孤立 `\end` 修复在 verbatim/注释内同样生效，可能吞掉示例代码或被注释的 `\end` 弹掉活动栈；新增共享 `utils/latex_mask.py`（laTeX builder 与 include resolver 共用同一掩码实现）。
- 归档解压无大小/成员上限（zip bomb）；新增 2 GiB / 20k 成员上限，单 gz 流式计数。
- 新鲜 tarball 配旧解压目录会被当缓存命中；新增 extract stamp，并在 tarball 新鲜时跳过重复下载。
- `is_cache_fresh` 的 exists→stat 竞态、`_EXPANDED_TEX_CACHE` 多线程竞态、PDF 缓存复制非原子、abs 页硬编码 arxiv.org（改走 `urls.arxiv_abs_template`）。

**Web 旁路**

- 微信代码块被二次 HTML 解析（`#include <vector>` → `#include`，`a<b && c>d` → `ad`）；直接使用已解码文本。
- 带凭据的 URL 仍写入 `index.md` front matter 与错误日志；`utils/urls.py` 统一敏感参数集合，front matter 与 CLI 错误输出均脱敏。
- `--no-images` 对 web 路径无效；现已生效。
- 图片下载不校验内容类型、无大小上限（HTML 错误页会落成 `.jpg`）；现要求 image content-type 或魔数，单图 64 MiB 上限。
- markdownify 兜底路径的相对链接不转绝对；`javascript:`/`data:` 链接与 `on*` 事件属性未净化；og:title 与短 h1 的取舍；图片 alt 丢失。均已修复。

**Tests / 仓库卫生**

- 测试套件不再联网下载 tiktoken 词表（整套运行 55s → 32s，且离线 CI 行为确定）。
- 修复两个泄漏未 await 协程的测试（信号量测试从未真正耗尽；batch recorder 的 flush 假实现误写成 async）。
- 原本不发请求、不断言的 5xx 重试空测试改为真正断言重试与最终成功。
- `monkeypatch_client` 改用 monkeypatch；删除未使用的 fixture、常量与参数。
- `.gitignore` 的 `build/` 锚定为 `/build/`：真实源码目录 `src/arxiv2md_beta/ingestion/build/` 及其 `__init__.py` 曾被 git 静默忽略。

### Added（结构防线：本轮新增）

- `tests/ir/test_anchor_closure.py`：所有内部链接目标必须存在对应 `<a id>`，且锚点不得重复——一次覆盖「锚点被丢弃 / 未去重 / 嵌套容器未重定向」整族问题。
- `tests/test_flag_threading.py`：AST 断言所有 `create_paper_output_dir` 调用都传递 `naming_scheme`；目录名与主文件名共用同一方案。
- 测试基线 1067 passed / 3 skipped。

### Fixed（2026-12-09 全项目审计：数据丢失、错误输出与静默降级）

**LaTeX / Pandoc 路径**

- **描述列表整段丢失（P0）**：Pandoc `DefinitionList` 无分支，`\begin{description}` 内容只剩 `<!-- unhandled pandoc block -->`（真实论文 2602.14778，181 篇缓存 TeX 中 7 篇）。新增 `DefinitionList → ListIR`（粗体条目 + 定义块）。
- **Pandoc 预清洗**：`\newtcolorbox{promptbox}[1]{...#1}` 等样式宏定义与带参数的 `\def\name#1#2...` 会让 Pandoc 直接中止（24/181 真实 TeX）。样式宏定义整体移除，delimited `\def` 改写为 `\newcommand`；不再让 13% 语料静默变成 exit 4。
- **参考文献编号错位**：`\bibitem` 计数未跳过注释/verbatim，注释掉一条会让其后所有 `[N]` 整体错位；计数复用 `_build_ignored_mask`。
- **`\citeyearpar` 等变体**：原始 LaTeX 泄漏并按 `[key]` 重复；匹配改为 `cite*` 前缀族。

**HTML 路径**

- **块级 `<img>/<object>` 裸 HTML**：挂在 `div.ltx_para` 下的图片走 RawBlockIR，图片既未本地化又泄漏标签（2611.21373）；新增块级图片分支。
- **嵌套 figure 的 caption 被覆盖**：`find("figcaption")` 取首个后代，panel 图注覆盖外层 Figure 11 图注并丢失编号；改为只在直接子节点中取。
- **扁平形状脚注正文丢失**：只认 `span.ltx_note_content`，`ltx_note_outer`/无内层 span 的脚注只剩上标；增加外层与整节点回退。
- **列表项内 `<dl>` 裸 HTML**：`<li>` 内的描述列表此前走 inline 路径；`dl/table/figure` 改走块级构建。
- **多行公式组被合并**：align/gather 的每个 `<tr>` 合成一个 `$$`，只保留首个编号（2410.02506）；按行拆成多个 `EquationIR`。
- **数学 glue 未清理**：HTML 侧未剥离 `\vskip/\hskip/\mskip`，KaTeX 报未定义控制序列；`_normalize_math_latex` 统一剥离。
- **HTML 注释当正文**：`NavigableString` 分支未排除 `Comment`；已跳过。
- **未识别块标签兜底**：`details/summary/aside/form/fieldset/...` 与孤立 `<li>` 不再泄漏裸 HTML，而是按内容降级为块/段落。

**IR / Emitters**

- `--remove-inline-citations` 对数字引用无效（`flush_run` 绕过开关）；现在合并引用组也一并移除。
- 代码 span 内的 `$$` 被插入换行（`` `echo $$HOME` `` 被拆行）；显示公式换行只在代码 span 之外处理。
- caption-only 空表整块被丢弃（Pandoc 可产出 0 行表）；保留题注。
- `--sections` include 命中父节时丢弃全部未命中子节；命中父节现在保留整棵子树。
- `NumberingPass` 未遍历 `doc.footnotes`，脚注内图表无编号、锚点/链接不重定向；五个遍历点全部纳入。
- JSON 导出漏 `footnotes`、`SectionIR.unnumbered/number_prefix`；内容指纹与 graph 也漏 front matter/abstract/脚注；全部补齐，graph 不再产生重复 `sec_unknown`。
- `paper.yml --migrate` 用 `{arxiv_id,title}` 重建，真实 `venue/type/doi` 被 arXiv 默认值覆盖；迁移改为直接写迁移后的现有文档。
- `--naming-scheme` 只影响文件名，目录名仍按 settings 默认方案；`naming_scheme` 现由调用方显式传入 `create_paper_output_dir`。
- 引用锚点：`include_anchors=false` 时不再产出悬空 `[vicuna](#vicuna)`；拆分 References 时主文件链接改写为 `References.md#ref-N`。
- persist 在 PDF 下载期间吞掉 `CancelledError`，被取消的转换仍按成功收口；现在向上传播。
- 无 HTML 改走 LaTeX 成功时未记 `parser_override`，manifest 误报 `parser: html`；已修正。
- manifest 只有 `status: ok`：结构体检告警现在写入 `warnings` 并给出 `degraded` 布尔值。
- `--output "  "` 不再创建双空格目录；纯标点/emoji 标题回退占位名；目录冲突兜底路径会创建 marker。
- 本地输入不存在时抛 `UserInputError`（exit 2），与其它输入错误一致，不再落到 exit 1。
- `config show --format json` 被 Rich 折行破坏、`Logs:` 行混入 stdout；JSON 走纯 echo，日志提示改 stderr。
- 用户 YAML 的 `app.environment` 现在真正选择 profile；`ARXIV2MD_BETA_CONFIG_PATH` 不再被当作未知配置键告警。
- PDF 下载校验 `%PDF-` 魔数（200 的 HTML 错误页不再落成 `paper.pdf`，缓存中的坏文件会失效重下）；`application/xhtml+xml` 不再当作可重试的内容类型错误。

**Web 旁路**

- ≥11 张表格时占位符前缀互撞，后面的表格顶替前面的内容；改为逆序还原。
- `_absolutize_page_images` 覆盖全部 `img.attrs` 丢掉 width/height，非 Wikimedia 配图被静默丢弃；保留尺寸属性。
- 文章图片下载补上速率/并发槽、Chrome UA、原子写与 `StorageError` 映射；`index.md` 改原子写，避免残稿被幂等检查当完成。
- `names_match` 仅按姓氏判定同一人，同姓作者拿到同一份 OpenAlex 单位/ORCID；现要求 given name 兼容（首字母/前缀），并补同姓双作者用例。

### Added（结构防线：让同类问题无法静默复发）

- `tests/ir/test_visitor.py` 改为**字段级**反射对账：遍历 pydantic 模型的可递归字段，要求与 `_CHILD_SPECS` 精确对应（旧测试只查类型，新增字段漏登记仍会通过）。
- 新增 `tests/test_architecture_deps.py`：解析真实 import 图，断言包间无环、低层不倒置依赖高层。
- 产物体检新增 `raw_html_block` 签名：`<dl>/<div>/<svg>/...` 泄漏进 Markdown 即告警（有意保留的 grid `<table>/<img>` 豁免），`tests/test_markdown_structure.py` 覆盖正负例。
- 新增 builder 回归：块级图片、嵌套 figure 图注、扁平脚注、列表内描述列表、常见未识别块标签、公式组、数学 glue、Pandoc 宏清洗、注释 bibitem。
- `HtmlCompletenessIssue` 从 `sources/html/completeness.py` 移到 `contracts.py`，消除 `contracts ⇄ sources` 的类型级环。

### Changed（文档与产物契约）

- `paper.manifest.json` 新增 `degraded` / `warnings`；README 修正 sidecar 与 PDF 的真实命名，以及 manifest 状态集合。
- 文档修正：`docs/OPERATIONS.md` 仓库路径（3 处过期路径照抄会失败）、`docs/architecture.md` 删除已不存在的 `PlainTextEmitter`、修正 `ir/resolvers.py` 路径、补「产物健康检查」一节与实测包间依赖图。
- `CONVENTIONS.md` 固化三条不变式：IR 遍历单一来源与字段对账、命名方案显式传递、包间依赖可执行守卫。
- golden 快照随 `paper.document.json` 新增 `footnotes` / `unnumbered` / `number_prefix` 有意再生。

### Fixed（4 篇论文实测：摘要丢失、SVG 不落图、描述列表裸 HTML）

- **SVG 重指向覆盖整篇文档**：`ingestion/finalize/finalize.py` 的 `_repoint_svg_srcs` 原来只遍历 `doc.sections` 的 `FigureIR`，题头/摘要中的 SVG 栅格化后 Markdown 仍指向不存在的 `.svg`（2611.22299v1 触发 `missing_image` 告警）。改为全树 visitor 扫描，与资产位置无关。
- **SVG 资产独立命名（用户可见输出路径变化）**：`ir/builders/html.py::_register_svg_asset` 改用 `images/svg-figure-N.svg`，栅格化产物为 `images/svg-figure-N.png`（原 `figure-N.svg` / `figure-N.png` 与 TeX 派生图同名，存在覆盖风险）。已有产物中的 `figure-N.png` 不会自动迁移，需重转或按新路径更新引用。
- **题头图不再丢**：2609.06396v2 的摘要被嵌进题头 SVG，既无 `.ltx_abstract` 也无降级摘要段落，导致 front matter 整段未提取、Figure 1/2 连图带注消失。`sources/html/parser.py` 的 `_extract_front_matter_html` 在无摘要锚点时改以文档根为起点，仅收 figure 与含 SVG 的段落，并在首个 section 被 div 包裹时正确终止；`HTMLBuilder` 将 `<figure>` 外的 `svg.ltx_picture` 注册为图，并把 caption-only figure 与相邻（前/后）题头 SVG 配对成**一个** `FigureIR`（避免孤儿图注与图文分离，双重注册已由兄弟认领检查消除）。实测 4 → 13 个 SVG 落盘，Figure 1/2 图注与图同时恢复。
- **双摘要 div 选错**：2611.23068v1 的 HTML 有空的 `abstract1` 与有正文的 `abstract2`，`soup.find` 取到空 div 使 `## Abstract` 整段丢失。新增 `_find_abstract_div` 供三处摘要消费者共用，选可见文本非空者。
- **描述列表裸 HTML**：2602.14778v3 的 `<dl>/<dd>` 落进 `RawBlockIR`，整段 `<dl class="ltx_description">` 泄漏到 `paper.md`；`HTMLBuilder` 新增 `_build_description_list`，`<dd>` 走块级递归转换，实测裸标签清零（仅保留刻意的多图 strip HTML）。
- **Atom 摘要 LaTeX 宏泄漏**：2611.41696v1 的 HTML 无摘要时回退到 API summary，`\emph{}` / `{\em}` / `~` 原样进 Markdown。新增 `utils/latex_inline.py` 在回退点做行内宏转换：数学段用占位符保护（宏参数内含 `$...$` 时括号仍平衡）、转义 `\$` 不再误判为数学。
- **遍历加固**：`ir/visitor.py` 把 `footnotes` / `FootnoteIR.blocks` 纳入子节点表，使全树重指向不遗漏脚注中的图片。
- 新增回归：`tests/test_html_abstract_selection.py`、`tests/test_latex_inline.py`，以及 `test_html_builder.py` / `test_orchestrator_run.py` 中 10 个用例；全量 1009 passed / 3 skipped，ruff + mypy 绿。四篇论文重转实测无 `missing_image` 告警。

### Added（HTML 渲染不完整检测 + LaTeX 回退提示）

- 新增 `sources/html/completeness.py`：解析时检测 arXiv LaTeXML 的**静默截断**签名（正文泄漏 `\newtcbox` / `\definecolor` / `\newcolumntype` 等原始 TeX 宏 + 节数异常少）。此前 stub 质量门只看字节/token 数，截断但页数不少的 HTML 会以 `status: ok` 写出半截 `paper.md`（实测 47 页论文停在 §5.1）。
- 新增 CLI 选项 `--html-incomplete {warn,fallback,ignore}`（配置 `cli_defaults.incomplete_html`，默认 `warn`）：`warn` 在日志与 Summary 打醒目警告并给出 `arxiv2md-beta convert <id> --parser latex` 建议；`fallback` 自动改用 TeX 源重转；`ignore` 静默。
- `ParsedArxivHtml.completeness_issue` 与 `IngestionResult.warnings` 承载结构化发现；远程 HTML 与本地 HTML 两条路径均接入。
- 新增 `tests/test_html_completeness.py`（10 个用例：真实截断签名、代码清单不误报、置信度分级、策略开关、解析集成）。

### Added（Markdown 产物结构体检：让「转换成功」不再掩盖结构退化）

- 复用 `sources/html/completeness.py` 扩展产物侧检测 `detect_markdown_structure_issues()` / `report_structure_issues()`：检测复杂表格单元格残留 `ltx_inline-block` / `ltx_markedasmath`（提示表格若承载结论应改 mineru 按 PDF 重转）、本地图片链接目标文件缺失（给出缺失路径）、残留 TeX 宏 `\cref` / `\corremail` / `\usepackage` / `\documentclass`、v0.15.1 压行签名（单行长度 >2000 且含 `|`、标题粘连到前文）、破损数学 `$\<br>$`。`\newtcbox` / `\definecolor` 已由原有截断检测器覆盖，产物侧不重复告警。
- `ingestion/finalize/persist.py` 在 stub 门控之后、落盘之前接入体检；告警一律非致命（warn），走 `IngestionResult.warnings` → CLI Summary 与 loguru 日志，不改变退出码，也不重写表格内容——「表格保留原始 HTML」的刻意取向不变。
- 新增 `tests/test_markdown_structure.py`（15 个用例：每类检测器正负例、合法行首标题不误报、围栏代码块不误报、远端/锚点图片不校验、多签名独立上报、告警日志与 Summary 通道、finalize 集成验证「有告警仍成功落盘」）。
- 复核修正：`inline_heading` 旧正则 `\S#{2,}\s` 会把合法行首 `##`/`###`/`####` 标题全部误报（实测 36/36 Multi-Agent 论文命中），改为 `(?<=[^#\s])#{2,}\s`，仅 `...text### 3.1 Method` 这类粘连写法命中；`ltx_tabular` 纳入原始表格签名，与 `long_pipe_line` 互补提醒。
- 版本决定：保持 `0.16.1`。仓库约定版本单源于 `pyproject.toml` 且在发版时递增（AGENTS §八、CONVENTIONS §2.1/§3.2）；同批未提交的 HTML 截断检测也仍列在 `[Unreleased]`，故本次新条目同样追加到 `[Unreleased]`，不在功能落地时单独发版。`default_config.yml`、`contracts.py`、CLI 均无硬编码版本号（运行时经 `importlib.metadata` 解析），无版本追踪处需要同步。

## [0.16.1] - 2026-11-16

### Added（batch 清单支持行内注释）

- `batch` 输入文件每行支持行尾 ` # 注释`（`#` 前须有空白字符才会被剥离，URL fragment 与整行 `#` 注释不受影响）；便于清单带 ref 编号/标题备注，`ids.txt` 无需再为行内注释预清洗。

## [0.16.0] - 2026-11-11

### Changed（顶层小包按领域溶解——schemas/、query/、settings/ 消失，images 拍平）

行为零变化（每阶段全量 968 passed，ruff + mypy 门禁绿；纯移动/合并 + import 重写，无逻辑改动）。顶层条目 15 → 11，消除「按技术类别组织」的 grab-bag 包：

- **`schemas/` 解散**（130 行空心包）：查询模型 `ArxivQuery`/`LocalArchiveQuery`/`LocalHtmlQuery` 与输入解析合并为 `ingestion/query.py`（输入语义单文件）；`IngestionResult`/`IngestionMetadata` → `ingestion/results.py`；`SCHEMA_VERSION` 常量归位唯一消费者 `ir/emitters/json_emitter.py`（structured.py 此前只剩这一个常量）。
- **`query/` 按消费者裂解**：`parser.py` + `sections.py` 的解析职能并入 `ingestion/query.py`（查询对象本就是 ingestion 统一签名 `(params, query, sections, dir)` 的组成部分）；`web_urls.py` → `web/urls.py`（`WebQuery` 本就是 Web 语义，web 包不再外向依赖 query）。
- **`settings/` 并入 `config/`**：`loader.py`/`schema.py` 与其加载的 `default_config.yml`/`environments/` 同处一包——一个关注点不再拆成两个顶级包。
- **`images/` 拍平为单模块 `images.py`**：35 行的 `extract.py` 胶水内联进 `cli/runner/images.py`（唯一消费者）；`processor.py` 成为顶层模块。
- **`ir/resolvers/` 单文件包拍平**为 `ir/resolvers.py`。
- 测试侧确定性修复：`test_user_file_mtime_invalidates_cache` 改用不同长度重写，规避同尺寸文件落进同一 mtime 粒度的偶发假阴性（全量跑约 1/3 概率抖动）。
- 文档同步：AGENTS.md 模块地图、README 项目结构（顺带删除不存在的 `schemas/json/*.schema.json` 陈旧断言）、architecture.md 总分层图 + 实测包间依赖图。

### Changed（2026-11-11：包组织按数据流重构——sources/ 源适配层、web/ 独立旁路、ingestion/output 内部分包）

行为零变化（全程 968 passed / 0 failed，ruff + mypy 门禁绿；纯目录移动 + import 重写，无逻辑改动）：

- **新增 `sources/` 源适配层**：原顶级 `html/` → `sources/html/`（ar5iv/arXiv HTML 解析），`latex/` → `sources/latex/`。数据流分层由此显式成级：`network`（取源）→ `sources`（解析为契约对象）→ `ir/builders`（契约 → DocumentIR）→ `transforms` → `emitters` → `output`。`ir/builders` 成为 ir 中唯一依赖 sources 的成员（前端桥，定位记入 architecture.md）。
- **`web/` 独立顶级包**：`ingestion/web.py` + `ingestion/browser.py` → `web/{ingest,browser,constants}.py`。Web 文章（微信/知乎/通用博客）与论文 IR 管线在包结构上彻底分离；`CHROME_USER_AGENT` 常量随唯一消费者迁入 `web/constants.py`（原 `ingestion/_constants.py` 整个删除）。
- **`ingestion/` 内部分包**：共享构建 `ingestion/_builders.py` / `_files.py` → `ingestion/build/{builders,files}.py`；共享收尾 `ir_finalize.py` / `persist.py` → `ingestion/finalize/{finalize,persist}.py`。编排 4 件（orchestrator/latex/local/local_html）+ build 2 件 + finalize 2 件的层级一目了然。
- **`output/` 内部分包**：markdown 后处理 `markdown_postprocess.py` / `markdown_utils.py` / `front_matter.py` → `output/markdown/{postprocess,utils,front_matter}.py`；`metadata.py` → `output/metadata/paper_yml.py`、`paper_yml_path.py` → `output/metadata/paper_yml_path.py`；`layout.py` / `manifest.py` / `quality_gate.py` 留在 output 顶层。
- **三处越层依赖修复**（import 方向倒置，行为不变）：
  - `output → latex`：`output/metadata_tex.py`（TeX 机构富化编排，本就不碰输出层）→ `sources/latex/enrichment.py`；
  - `network → citations`：`clean_citation_key_token` / `extract_citation_surname`（纯文本工具）→ `utils/text.py`，Atom-feed BibTeX 生成不再依赖 citations 包；
  - `ingestion/web → ingestion` 随 web 独立自然消除。
  修复后包间依赖实测无环且沿数据流单向（图见 `docs/architecture.md`「总分层」）。
- **文档同步**：AGENTS.md 模块地图按新树逐文件重新生成；README 项目结构、docs/architecture.md（总分层图 + 包间依赖图 + sources/ 节）同步更新。

### Changed（2026-11-11：全库代码审计四批次：死代码清理、Bug 修复、重复合并、大文件拆分）

4 个并行审查 agent 全库审计（118 文件 / 23.4k 行，调用路径级证据）后按四批次落地，全程 968 passed / 0 failed，golden 快照仅随死字段删除有意再生一次：

- **批次 A 死代码清理（`ec57dec`，38 文件 −167 行）**：删除经全仓 grep 验证零调用的符号——`apply_cli_overrides`（已被 `apply_convert_cli_settings` 取代）、`determine_images_dir`、`_extract_authors`/`_clean_author_text`（parser 兼容壳）、`FigureIR.kind`（从未写入非默认值也从未被读）、死配置链（`paths` 节 / `default_log_file` / `resolved_*`）、`orchestrator._parse_query` no-op 壳、citations 的 pmid/url 死提取、cli/params 的 `ConvertParams` 转出 shim 等；连带 `search --json` 漏 `return` 的一行修复（此前 stdout 同时输出 JSON 与表格）。
- **批次 B Bug 修复（`a464ca4`，5 高 + 13 中低）**：bibtex 作者名乱序（formatter 补 "Family, Given" 短路）；LaTeX 脚注改发射真 `[^N]:` 定义（新增 `FootnoteIR` + `DocumentIR.footnotes`）；嵌套 Header 统一 `_clamp_heading_level`（修 ValidationError 崩溃与 `#`/`##` 漂移）；`_populate_assets` 下沉 `_builders` 使四路输入 `paper.assets.json` 齐全（顺带修 `iter_assets` 从不 yield `path_map`）；Crossref 负缓存区分「确认 404」与「重试耗尽」（`not_found` 哨兵）；输出目录名总长改按字节；web front matter 改 `yaml.safe_dump`；abstract 过滤/剥题下沉 `ir_finalize` 四路统一；tex_source swap 后完整性复验；`_GLUE_STRIP_RE` verbatim 保护；列表折行豁免链接 token；TikZ 编译加 `images.tikz_snippet_cap`（默认 50）等。
- **批次 C 重复合并（`7118af4` + `e92f852`，净约 −240 行）**：LaTeX 流与本地 HTML 流各自二合一（共享核心入 `_builders` / `_files`）；`tex_source._collect_graphics` 去重；括号扫描 5 处手写副本统一到 `utils/text.macro_brace_group`；display-math 双层清理合并为单 pass（64 例对抗电池 + golden 验证字节一致）；`inlines_to_plain_text` 五旋钮收敛 `style="builder"|"citation"`；`_CHROME_UA` 统一 Chrome/130；bibtex 业务流下沉 `cli/runner/bibtex.py`；builder `image_map=` 兼容参数删除；JsonEmitter 收窄为 `write_bundle`/`build_graph`。
- **批次 D 大文件拆分（`075eeee`）**：`html/parser.py` 1136 → 346 行（作者解析 → `html/authors.py` 671 行、降级 LaTeXML 启发式 → `html/degraded.py` 133 行）；`ir/builders/_algorithm.py` 620 → 147 行（通用提取器 → `_html_extract.py` 489 行）。纯移动，函数体逐字节不变。
- **测试基线变化**：`.venv` 补装 `pypandoc_binary` 后 12 个 golden error 转为可运行（859+12 → 968 passed / 0 failed）；golden fixture 随 `FigureIR.kind` 死字段删除再生（仅移除 `"kind": "image"` 行）。

### Changed（2026-11-11：构建后端 setuptools → uv_build，项目完全 uv 化）

- **构建后端**：`[build-system]` 换为 uv 原生 `uv_build`（`requires = ["uv_build>=0.9.3,<0.10"]`），删除三段 `[tool.setuptools]` 配置。src 布局与 uv_build 默认期望一致，零 module 配置；`config/*.yml` 与 `environments/*.yml` 作为 module 内数据文件自动打包（wheel 实测含全部 yml）。清理后遗留的 `src/arxiv2md_beta.egg-info/` 构建残留不再生成。
- **版本单源翻转**（audit5 T-6 后续）：uv_build 明确不支持 dynamic version（astral-sh/uv#14946 open），版本源从 `arxiv2md_beta.__version__` 翻转为 pyproject 静态 `version`；`__init__.py` 改为运行时 `importlib.metadata.version("arxiv2md-beta")` 解析（未安装的裸 checkout 回退 `"unknown"`）。T-6 守护测试 `test_version_single_sourced` 重写为比对 pyproject 声明值 ↔ `__version__` ↔ 安装元数据三方一致，可捕获「改了版本号忘跑 `uv sync`」的 stale editable dist。发版流程记入 `docs/OPERATIONS.md`「版本号」节。
- **文档 uv 化**：README「安装」与 AGENTS「开发安装」由 `pip install -e ".[dev]"`（该 extra 已不存在，照抄必报错）改为 `uv sync [--extra latex|browser]`；AGENTS 技术栈「构建工具 setuptools」更新为 uv_build；`.pre-commit-config.yaml` 安装注释改 `uv run pre-commit install`，mypy hook exclude 移除已删的 `demo/`。
- **验证**：`uv build` 产出 sdist + wheel（版本 0.15.1、数据文件齐全）；全量 pytest 与迁移前基线逐项一致（859 passed + 3 既有 failed + 12 既有 pypandoc errors，连续三轮稳定）；`uv run arxiv2md-beta --version` 正常。

Web article ingestion（2026-11-08：微信公众号 + 通用博客页 → 博客风格 Markdown 目录）。

### Added（2026-11-09：知乎专栏 zhuanlan.zhihu.com 支持）

知乎专栏文章 URL → 博客风格 Markdown。以 `zhuanlan.zhihu.com/p/2065227313973825752`《自进化（Self-evolving／RSI），一篇就够了》端到端实测驱动（5.2s，16 图全本地化，31 行内 + 3 独立公式）：

- **路由**（`query/web_urls.py`）：`zhuanlan.zhihu.com` → 新 kind `zhihu`；`www.zhihu.com` Q&A/pin 等仍走通用 `webpage`。
- **抓取**（`ingestion/web.py::_fetch_zhihu_page` + 新模块 `ingestion/browser.py`）：知乎对纯 HTTP 客户端返回 403 `zse-ck` v4 JS 挑战页，先试一次普通抓取（404 直接判死），未拿到正文则降级 Playwright 无头浏览器渲染（系统 Chrome `channel="chrome"`，无则回退 bundled Chromium；challenge 页自种 Cookie 后等待 `h1.Post-Title/.Post-RichTextContainer` 出现）。Playwright 为可选依赖（uv tool 安装：`uv tool install --force --editable --with playwright <repo>`；pip：`pip install 'arxiv2md-beta[browser]'`），缺失时给出可操作的报错——注意 `uv tool install` 不支持 `--extra`，需用 `--with`。
- **抽取**（`_extract_zhihu`）：正文取 `.RichText.Post-RichText`（外层 `Post-RichTextContainer` 含自动生成目录卡片，排除）；公式两代 markup 都还原——渲染态 `span.ztext-math[data-eeimg]`（MathJax 壳，LaTeX 在 `data-tex`）与 SSR 态 `img[eeimg]`（`data-tex`/`alt`）→ 行内 `$tex$`、独立 `$$tex$$`（`eeimg/data-eeimg="2"`）；`link.zhihu.com/?target=` 跳转链接解码为真实 URL，`zhida.zhihu.com/search` 词条弹窗链接解包为纯文本；图片取 `data-original`/`data-actualsrc` 原图并丢弃 `srcset`；零宽字符（U+200B 等）从元数据与正文剥离。
- **数学防转义**：公式经 `ZHIHU-MATH-PLACEHOLDER-{i}` 占位（markdownify 会把 `_`→`\_`、`*`→`\*` 破坏 LaTeX），转换后按序号**降序**还原（升序时 `-1` 是 `-10` 的前缀会咬掉尾巴，回归用例 12 公式覆盖）。
- **测试**：`tests/test_web_ingestion.py` 16 → 30 用例（zhihu 路由检测、双代公式还原、链接解码/解包、零宽剥离、占位符碰撞回归、markdownify 不转义数学、403→浏览器降级 mock、正文缺失报错）。既有 3 failed + 12 pypandoc errors 与本次无关（stash 对照验证）。

### Fixed（2026-11-08：Wikipedia 页实测回归，web ingestion 抽取质量门控）

以 `Recursive_self-improvement` 词条端到端实测驱动的 4 项修复（全部离线测试覆盖，`tests/test_web_ingestion.py` 24 用例）：

- **chrome 剪枝前置**（`_prune_chrome`）：trafilatura/markdownify 抽取前统一 decompose `nav/aside/header/footer/.navbox/.sidebar/.infobox/.mw-editsection/.noprint/.catlinks/#siteSub/#toc` 等 chrome——此前 Wikipedia 页每节标题下泄漏 `\[edit](…action=edit…)` 垃圾行、页顶 "Part of a series on" 侧栏表整体漏入。`<noscript><img></noscript>` 懒加载真身先解包再剪枝，防误删内容图。
- **图片可用性门控**：DOM 有内容图（`upload.wikimedia.org`/`/thumb/` 或宽高 ≥150px）而 trafilatura 产出零图时降级 markdownify 整页——此前 Wikipedia 图（thumb 结构）被 trafilatura 全部丢弃且无兜底。
- **标题候选取最短**：`og:title`/`h1` 中选最短——MediaWiki 的 `og:title` 带站名后缀（"… - Wikipedia"）而 `h1` 干净；另支持 `og:site_name` 后缀剥离。
- **日期只信 head 元数据**：`article:modified_time > dcterms.modified > og:updated_time > article:published_time > dcterms.created`（优先修改时间）；不再采信 trafilatura 文本扫描日期——此前把引文里的年份（dcterms.created 2004-11-14）当文章日期写入 front matter。

### Added（2026-11-08：web article ingestion，微信单篇 + 任意博客 URL）

`convert` 新增两条可插拔输入路径（复用既有 HTTP 客户端池/限速、`.arxiv2md-paper` 认领 marker、幂等机制；不走论文 persist 尾部——博客风格输出无 paper.yml/sidecars/PDF）：

- **路由**（`query/web_urls.py` + `cli/runner/convert.py::_process_web`）：绝对 `http(s)` URL 且非 arxiv.org → web 源。`mp.weixin.qq.com` → `wechat`；其余 → `webpage`。identity = 去 fragment/尾斜杠的 URL。
- **输出契约**（`ingestion/web.py`）：`<slug-of-title>/index.md`（YAML front matter：title/account/author/date/source）+ `images/` 本地化图片，md 全部重写为相对路径。
- **微信抽取**：`#js_content` 正文；`data-src` 懒加载修复；`code-snippet` → `code_language_callback` 带语言围栏；Chrome UA + 空 Referer（绕 mmbiz 防盗链）；扩展名取 `wx_fmt` 参数。实测量子位 RSI 对谈（35 图）4.6s 全部落盘。
- **通用页两级降级**：trafilatura 主内容抽取（`output_format="markdown"`，相对图片 URL 经页面 URL 解析）→ 空结果或 mega-paragraph（单行 >5000 字符，如整页 references 表被拍平）时降级 markdownify 整页（nav/header/footer/script 先剪枝）。表格保留原始 HTML（markdownify 会把 `<table>` 拉平成巨行）——`_soup_to_markdown` 以占位符换出 `table.prettify()`。`<img>` HTML 标签与 `![]()` 语法同样本地化。实测 Schmidhuber RSI 页（15 图）最长行 88k→782 字符。
- **依赖**：`markdownify>=0.13`、`trafilatura>=1.12`、`lxml>=5.0` 入硬依赖。
- **测试**：`tests/test_web_ingestion.py` 16 个离线用例（检测/解析/identity/slug、微信抽取、两级降级、图片本地化重写、端到端落盘 + 幂等 marker、dry-run 路由）。全套 837 passed；3 个失败与 12 个 pypandoc ERROR 均为既有（stash 验证）。

批量下载实战复盘（download-papers-playbook）驱动的健壮性与自动化改进；以及 2026-09-20 全面审计（docs/REVIEW_2026-09-20.md）驱动的确定性 bug 修复与工程化加固。

### Fixed（2026-11-01：OpenAlex 机构串污染，20_Papers 全库清洗实战回归）

以 20_Papers 论文库 1278 篇 `paper.yml` 元信息清洗为回归基准，修复 OpenAlex 合并管线把解析器残片写入机构字段的缺陷：

- **`_merge_openalex_into_authors` 拼接 raw 串泄漏脏值**：此前把 `institutions[].display_name` 与 `raw_affiliation_strings` 直接拼接（上限 5 条）写入 `affiliation`/`affiliations`，raw 串里的 `#TAB#` 哨兵（`Google Inc., Mountain View, CA#TAB#`）、堆叠 `Affiliation:` 前缀（`Affiliation: Affiliation: Google`）、TeX 转义（`Montr\'eal`）、`\at` 宏（`Betti \at DINFO`）全部入库。新策略：**规范 `institutions[].display_name` 优先**（逐条经 `clean_affiliation` 清洗）；raw 串仅在 authorship 无规范机构名时兜底（上限 3 条，同样清洗）。`clean_affiliation` 为新增公共函数：循环剥 `Affiliation:` 前缀、去 `#TAB#`、TeX 重音组合（`\'e`→`é`、`\"u`→`ü`）、去转义反斜杠与 `\at`、空白折叠。
- **行为变更**：institutions 与 raw 并存时不再两条都保留（`OpenAlex Lab` + `Dept. of AI` → 仅 `OpenAlex Lab`）。`test_author_enrichment.py` 断言同步更新，并新增 3 个回归测试（raw 残片清洗、规范名优先、`clean_affiliation` 单元）。
- 全套 `pytest tests/` 611 passed；`test_golden_snapshot` 2 个失败为既有问题（stash 后复现，与本修复无关）。

### Fixed（2026-10-26：arXiv 2610.10310 实测回归）

以真实论文（2610.10310,RSIGym）端到端转换复测,发现并修复 3 个 HTML 管线缺陷：

- **字面美元跨块配对把整节压成一行**：正文货币数额（"a $500 platform-service budget"）的裸 `$` 被 `finalize_markdown` 的行内公式扫描器（`_clean_math_and_spacing`）跨块配对——`$500` 因 flanking 规则无法就近闭合,扫描器一路前进到数千字符外 `$\pi$` 的闭合 `$`,跨行 region 触发换行折叠 `re.sub(r"\s*\n\s*", " ")`,把 Abstract→§3.1 之间约 1.4 万字符的标题、段落、Table 1、图全部压成一行并误标为公式。三层修复：① 扫描器拒绝内容跨空行（块边界）的配对候选——行内与 `$$` display 两个分支都加守卫,字面美元保持字面;② emitter 层新增 `escape_literal_dollars`——`TextIR` 为字面文本（数学走独立的 `MathIR` 节点）,裸 `$` 一律转义为 `\$`（奇数反斜杠串判定规则同 `escape_math_pipes`）,code span 内容原样豁免;③ 扫描器跳过 `\$` 转义美元。回归测试 8 个：跨块配对不再压行、display 对跨空行拒绝、转义美元跳过、emitter 转义/数学节点不转义/code span 原样。
- **参考文献条目泄漏重序列化 HTML**：ar5iv 参考文献块里的裸 `<a>`（"External Links: Link"）与 `<sup>`（"Agent² RL-Bench"）落在块级上下文,`_tag_to_blocks` 无对应分支而落入 `RawBlockIR` 兜底,输出 `<a class="ltx_ref ltx_bib_external" ...>` 原始 HTML。现已知内联标签（`a`/`em`/`strong`/`b`/`i`/`sup`/`sub`/`cite`/`label`/`small`）在块级经 `_tag_to_inline` 转换（`<a>` 保留 href 为 `LinkIR`）,References.md 输出干净的 `[Link](url)`。
- **同一 `ltx_personname` 内 `<br>` 分隔的多作者被粘成一人**：论文 HTML 把 "Qiguang Chen<br class=\"ltx_break\">Ziqi Zhao" 放进单个 personname span,单名路径空白折叠后输出 "Qiguang Chen Ziqi Zhao"（"Mengkang Hu Michael Qizhe Shieh" 同源）。现在 personname 含 `<br>` 时先尝试既有的 br 分隔多作者解析（经典 1706.03762 的 name/affiliation/email 模式不受影响）,9 位作者全部正确分开。

### Fixed（2026-10-15：batch 并发进度条 LiveError）

- **batch 并发条目被误记为 error（`LiveError: Only one live display may be active at once`）**：下载/图片处理的 rich `Progress` 都建在同一模块级 stderr `Console` 上（`utils/progress.py`），而 rich 每个 Console 只允许一个活动 Live——`--max-concurrency > 1` 时多个 worker 的下载/图片处理阶段时间重叠，后进入者抛 `LiveError`，穿透 retry 循环后被 batch `run_one` 的 `except Exception` 兜底记成该条目的 error（并发 1 全部成功、最小复现并发 3 出 2 个 LiveError；冲突发生在图片阶段时文件已写好但 manifest 状态不一致）。三层修复：① `run_batch_flow` 经新增的 `template_for_workers` 在 worker_count > 1 时对模板强制 `no_progress=True`（`dataclasses.replace`），并发批量不再启动任何 Progress/Live，单并发 batch 保留进度条；② CLI `--no-progress` 打通到下载路径——`download_file_with_retries`/`fetch_arxiv_pdf`/`fetch_and_extract_tex_source` 新增 `disable_tqdm: bool | None` 形参（`None` 回落 `settings.images.disable_tqdm`），由 `ConvertParams.no_progress` 沿调用链（persist/orchestrator/latex）传入，不突变全局 settings 单例（此前该 flag 只作用于图片路径，对下载进度条无效，注释却声称 maps images.disable_tqdm）；③ `utils/progress.py` 进入 Progress 上下文时捕获 `LiveError` 降级为 disabled 模式并 log 一条 warning——任何未预见的第三调用点从"转换失败"降级为"无进度条"，其余异常照常上抛。回归测试：3 个并发 `async_byte_download_progress` 上下文零异常（修复前精确复现 2 个 LiveError）、并发 batch 模板强制 no_progress、单并发不强制。

### Added（2026-09-24：算法排版与 SVG 栅格化）

- **算法伪代码嵌套列表排版**：`AlgorithmIR.steps` 由平铺段落改为单个嵌套 `ListIR`——每行伪代码一个条目，`while`/`for`/`if`/`loop`/`function` 之后各行自动缩进一层，`end ...` 行回到 opener 自身层级，与印刷版算法的视觉缩进一致。列表发射器对含行内 display-math（`$$...$$`）的条目按多行内容处理：fence 独立成行并缩进到条目内容列（此前 "text: $$" 行中开 fence 会破坏后续 Markdown 渲染）；含 `$` 的条目跳过 `_wrap_line` 折行（字符级硬折行会把无空格 LaTeX 公式拦腰截断，如 `\mathcal` 被劈成 `\ cal`）。
- **内联 SVG 自动栅格化为 PNG**：`persist_inline_svgs` 现优先用 headless Chrome/Chromium 把内联 SVG 截图为 2x PNG 并把文档内 `ImageRefIR.src` 重指向 `.png`——LaTeXML 面板 SVG 的文字是 foreignObject 里的 HTML/MathML，多数 Markdown 查看器不渲染独立 `.svg`，而 cairosvg 只能画出背景色块。Chrome 不可用时回退 cairosvg（对含 `foreignObject` 的输入视为失败，宁写原始 `.svg` 也不产出坏 PNG），再回退为直接写 `.svg`。`cairosvg` 加入可选依赖建议（`pip install cairosvg`），Chrome 为可选系统依赖。

### Fixed（2026-09-24：arXiv 2601.18734 实测回归）

以真实论文（2601.18734）端到端转换复测，发现并修复 6 个 HTML 管线缺陷：

- **`<object>` 矢量图整图丢失**：LaTeXML 把 `\includegraphics` 的矢量图渲染为 `<object type="image/svg+xml" data="...svg">` 而非 `<img>`；图像 figure 收集只认 `img`/`svg`，`object` 落空导致整个 FigureIR（含 caption）被丢弃（如该文 Figure 1 `opsd.svg`）。现 `<object>` 按图收集（`data` 属性取址，stem 匹配复用 TeX 侧已处理 PNG），`<object>` 内嵌 `<img>` fallback 去重。
- **算法伪代码退化为乱码（C2 修复的回归）**：`_algorithm_steps` 把 `ltx_listing` 交给 `_build_listing` 的裸 `get_text` 重建——内联数学退化为 unicode+LaTeX 叠加（`pS(⋅∣x)p_{S}(\cdot\mid x)`），且 LaTeXML 可能把整个算法体塌缩进单条 `ltx_listingline`、algorithmic 关键词留为 `<span class="ltx_ERROR undefined">\State</span>`，输出 `\StateLet` 之类粘连。现逐行经通用 inline 通道重建（数学保留 LaTeX），`ltx_ERROR` 标记转为换行（`\While`→`while`、`\EndWhile`→`end while` 等可读关键词，`\State` 为纯换行）。
- **caption 标签双重加粗**：`ltx_tag` 浮动标签（"Algorithm 1"、"Table 2"）内部 span 带 bold，与发射层 caption 级 `**` 叠加成 `****Algorithm 1** ...**`。现标签 span 递归时剥离 `ltx_font_*` 样式，保留其内部精确间距（"Table 2: " 冒号紧贴）。
- **display-math 定位符错配吞 `$`**：`_DISPLAY_MATH_RE`/`_DISPLAY_MATH_BLOCK_RE` 要求 `$$` 在行首，段内行中收尾的 `$$`（"...rollout: $$"）被跳过后，孤立的收尾 `$$` 行被复用为**下一个** opener，后续所有 fence 错位、其间文本的 `$` 全部被 simplify 剥掉。现去行首锚定，按文档序配对。
- **独立空格文本节点被丢弃**：`_tag_to_inlines` 跳过纯空白字符串节点，LaTeXML 的 `<span>Figure</span> <span>2</span>` 粘成 "Figure2"（内链文本 "Table8"/"AppendixD" 同源）。现空格节点折叠为单个空格保留；块级纯空白 run 仍由 `_flush_current` 丢弃。
- **anchors 关闭时死链**：`include_anchors=False` 剥掉 `<a id>` 后，`[Figure 2](#figure-2)` 类 fragment 链接永不解析；现一并摊平为链接文本。

### Fixed（2026-09-22 audit5 S1，详见 docs/REVIEW_2026-09-22b.md）

三路并行审计发现 6 个 P1（全部人工读码复核），S1 阶段 6 个 PR 全部落地：

- **内链指向错误图表（C1）**：builder 曾把 ar5iv 节内局部 id `#S2.F1` 急切翻译成 `figure-1`，而 caption 全局编号的 anchor 是 `figure-2`——§2+ 的图表交叉引用静默指向**另一张**图，label→anchor repoint 因 fragment 被污染而永远失效。现 builder 保留原始 fragment（与 B4 对 section 的处理对齐），翻译完全交给 NumberingPass；算法链接（`#alg1`）同修。
- **算法伪代码整块丢失（C2）**：`AlgorithmIR.steps` 全库无任何赋值点，带 algorithm 浮动体的论文只输出标题行。现从 `ltx_listing` 容器（base64 优先）重建伪代码，无 listing 时回退段落扫描。
- **范数被降级（C3，audit4 B2 修复自身的回归）**：cell 数学转义把 `\|`（‖ 范数）里的 `|` 也换成 `\vert`。新增 `escape_math_pipes`（escapes.py 单源），按反斜杠 run 奇偶只替换裸管道符，`\\|`（换行+裸管）语义保持。
- **注释掉的 `\if0` 吞掉文档后半身（C4）**：条件块扫描器对注释/verbatim 无感知——`\if0` 开在注释里、`\fi` 在另一注释中时，中间**真实正文**被剥掉；无配对 `\fi` 时 `i = n` 丢弃文档剩余全部内容且常以 exit 0 收场。现扫描器带 ignored-mask（反斜杠奇偶感知的注释 + verbatim/lstlisting/minted/`\verb` 区），未闭合块降级为保留原文 + warning；顺带修复 `author_affiliations._strip_tex_comments` 把 `\\%` 误当转义 `\%` 的同型缺陷（R6）。
- **Crossref title 恒为期刊名（C5）**：解析从不读取 `message["title"]`，BibTeX 导出 `title = {Nature}`。现提取文章题名，container-title 归位 journal；顺带落地 G4-4（同 DOI 重复引用不再导出重复 BibTeX key）、R5（DOI URL 编码）、R12（DOI 尾随标点平衡剥离 / 缓存键大小写归一 / 死 DOI 负缓存）。
- **重跑 convert 仍覆写用户字段（C6，audit4 A4 修复只堵了 `--update` 入口）**：`save_paper_metadata` 现在目标文件存在时可读则走同一 merge 路径，不可读才降级全量覆盖（保留 `.bak`）。

### Fixed（2026-09-22 audit5 S2：编号/链接家族，详见 docs/REVIEW_2026-09-22b.md）

- **rowspan 被丢弃 → 整列左移（G1-5，audit4 只修了 colspan）**：HTML `rowspan` 属性与 pandoc Cell 的 rowspan（`\multirow`）此前直接丢弃，跨行单元格之后所有行左移一列。新增共享模块 `_table_spans.expand_table_spans`：rowspan 单元格在后续行同列位补空占位、colspan 重复填充、span 越过行尾时补齐网格宽度，两个 builder 的表格提取统一走同一网格算法（含 `colspan=0`/`rowspan=9999` 一类退化值的 clamp）。
- **单公式双 `\tag`（G1-2）**：源码已带 `\tag{2.1}` 的公式再叠加提取出的 equation_number，输出 `\tag{(7)}\tag{2.1}`；现 number 覆盖源 tag（ar5iv 编号优先），仅存源 tag 时保留。
- **有序列表起始号丢失（G1-3）**：`<ol start="7">` 与 pandoc ListAttributes 的 start 被忽略，续接列表从 1 重排；`ListIR.start` 全链路贯通（None 不落 JSON），marker 按 start 偏移。
- **章节编号剥离误伤（G1-1）**：SectionNumberingPass 用正则盲剥标题开头数字，"2000 Years of X" 被剥成 "Years of X"；现记录自身加的前缀、只剥自己加的。
- **引用链接误分类（G1-4）**：latex builder 用 `"cite" in url` 子串猜链接类型，`https://citecorp.example` 一类 URL 被错标；现按 pandoc 锚点模式（`#bib.bibN` / `#ref-N`）识别。
- **References 条目静默丢弃（G1-6）**：空段落与子块全被过滤的 Div 条目被跳过，后续 `[N]` 引用错位；现所有不可解析的条目槽位发占位段落（此前仅 `ref_ir=None` 有），纯数字 bibitem 标签段落保留其印刷编号。
- **Div 锚点重复（G1-7）**：带 id 的 Div 把锚点摊给所有无锚点子块，emitter 每块渲染一个重复 `<a id>`；现只标第一个子块，子块自带锚点不受影响。
- **front_matter 不进编号/重指向（I-4）**：标题页图表条不参与编号（无 figure_id/anchor）也不进 fragment 重指向，内链全死；现按文档顺序最先编号、预登记、统一扫描。
- **遍历器覆盖面漂移（I-5）**：numbering.py 五个手写遍历器只下钻 list/blockquote，algorithm.steps 与 figure.grid 均被漏过（嵌套图不编号、面板链接不重指向）；新增 `_child_block_lists`/`_figure_grid_inline_lists` 共享下钻，与 ir/visitor.py 子节点规格单源对齐。
- **附录编号形态不可见（I-6）**：`_SECTION_FRAGMENT_RE` 只认 S 系 fragment（补 A1/A1.SS1）；`split_ir_sections` 前缀正则只认数字（"A References" 归组失败）；`normalize_section_title` 要求字母后带点（"A Overview" 剥不掉）。
- **重复图 id 互覆（I-7）**：figure_reorder 以 figure_id 为 dict key，附录图与正文图同 caption id 时后者覆盖前者、前者永不重排；现按 id 维护文档序队列，引用逐个认领。

### Fixed（2026-09-22 audit5 S3：发射转义族，详见 docs/REVIEW_2026-09-22b.md）

- **代码围栏被内容击穿（G2-1）**：围栏硬编码三个反引号，正文含 ``` 即破块；新增 `escapes.code_fence`，按 CommonMark 取 `max(3, 最长反引号 run + 1)`。
- **行首语法位零转义（G2-2）**：以 `#`/`-`/`1.`/`>`/`---` 开头的正文段落渲染成伪造标题/列表/引用线；新增 `escapes.escape_line_start`，只处理首行（有序列表转义标点位而非数字位）。
- **inline code 反引号定界（G2-3）**：固定单反引号定界遇内容反引号即断；新增 `escapes.inline_code_delims` 按内容长度选 run、首尾反引号加空格 pad。
- **svg→图片单一入口（G2-4）**：img+svg 混合 figure 完全跳过 svg 登记（svg 丢失、共享 src 指向过期 counter 的文件）；现 img/svg 统一文档序成条，每个 svg 走 `_register_svg_asset` 登记。
- **HTML attr 转义位收口（I-1/I-11/I-12）**：全部 `<a id>` 位过 `escape_html_attr`（共享 `_a_id`）；多图/grid alt 去掉双重转义（`\` 不再显示为 `\\`）、`img.width` 不再裸插值；grid 单元格非图片内容转义 `<`/`>`。
- **ref 锚点贴列表（I-2）**：`<a id="ref-N">` 前后补空行，与其他锚点路径一致。
- **占位页检测（R-3）**：ar5iv "No content available" 检测从精确字符串改为大小写/空白容忍正则。
- **list 内标题拍扁（I-13）**：`_is_block_level_in_list` 补 heading，标题不再变字面 `# Foo`。

### Performance（2026-09-23 audit5 S6：性能热点清账，详见 docs/REVIEW_2026-09-22b.md §四）

- **batch manifest 全量重写（X-Manifest）**：每条 record 都全量 json.dumps + 同步重写整个 `download_manifest.json`（n=1000 ≈ 150MB 写 + 事件循环停顿）；现按 `min_flush_interval_s` 节流（首条即时落盘作 crash 快照），批末显式 flush，`arecord` 把写入下放线程池，并发 flush 加锁串行（74c3fc1）。
- **幂等预检 O(n²)（X1）**：每行 2 次全目录扫描（batch 预检 + run_convert_flow 内权威检查）；现 `CompletedIdentityIndex` 批首一次扫描，经 `ConvertParams.completed_index` 共享（11dabe1）。
- **全文 tiktoken 编码 ×3（X3）**：质量门槛、门槛错误详情、manifest token_estimate 各自全文编码；现 finalize 编码一次透传（5d9aeeb）。
- **逐字符全文循环（X4 + C4 I 侧）**：title/affiliation 剥离与假条件块剥离逐字符 Python 循环（~0.1-0.4s/篇）；现全部改为逐匹配推进 + 切片拼接，对旧实现做了 800+ 随机用例的逐字节等价验证（aa01fa7）。
- **includegraphics 线性扫描（X5）**：每个引用对 all_images 线性扫两遍；现 `_ImageIndex` 每次解析建一次 stem 索引 + 路径集合，精确匹配仍优先于大小写折叠（d6037fd）。
- **fence 保护 3 遍全文扫描（X6）**：clean_markdown_output 及其两个子步骤各自 lift/restore 一遍；现整个 cleanup 只 lift 一次，子步骤在受保护文本上运行（bbba402）。
- **inline-math 候选 join O(n²)（X7）**：每个候选关闭符重新 join 整个 token 窗口；候选首尾字符即首末 token 首尾字符，判定 O(1)，14k 随机 token 窗口等价验证（0e4bf4f）。
- **事件循环同步 IO 残留（X8/X9）**：TeX 解压后的 rmtree+rename、local_html/local 关联图片批量复制同步跑在循环上；现 to_thread 下放（7328431）。
- **include 展开 ×3 + 每 miss 全树 rglob（X2）**：图片解析 / figure-env 解析 / 作者机构解析各自展开 include 树且用两份分歧实现；现合一到 `resolve_latex_includes`（tex-only 模式），展开按 (主 tex, 解压目录 mtime) 记忆化共享，miss 回退走惰性预建的文件名索引（9e6f3eb）。
- **超宽 token 折行（X-Wrap）**：列表项折行只按空格切，URL/无空格公式/整段 CJK 产出上万字符单行；现超宽 token 按 width 硬切（续行带缩进），正常词折行不变——行为修复，红绿回归覆盖（bc87397）。

### Added（2026-09-23 audit5 S8：功能增强，详见 docs/REVIEW_2026-09-22b.md §六）

- **`--dry-run`（convert/batch，F1）**：计划模式——解析输入模式、输出基础目录与幂等判定后即停；不建目录、不下载、batch 不写 `download_manifest.json`（`_NullRecorder` 保持逐行调用点一致）且跳过限速延迟；`--force` 时明确报告将跳过幂等检查。诚实限制写入输出：最终论文目录名依赖真实运行才能取到的元数据，计划只给到基础目录 + 命名方案。附带收益：跳过已转换条目时不再顺带创建空的输出目录（8940bf6）。
- **`--concurrency/-c`（convert，F2）**：单篇转换的图片处理并发度（`images.max_concurrency`）不再只能改配置文件；走与其他 convert 选项相同的合并路径，未传时不动配置；batch 的 `-j` 仍是并行论文数，两个旋钮不混淆（34e776c）。
- **`paper-yml --refresh`（F3）**：`--update` 保护用户字段（audit4 A4）的反向操作——API 值覆盖 `USER_OWNED_PATHS`（阅读状态/标签/bibtex）；两条非破坏边界：用户自建键（urls.website 等）仍保留，API 未提供值的键不丢（bfd862d）。
- **Crossref 落盘缓存 + 负缓存（F5）**：`fetch_crossref_metadata` 结果进 `cache.dir/crossref/`（小写 DOI sha 键名），TTL 复用 `cache.ttl_seconds`（≤0 禁用）；未命中（死 DOI）同样缓存，R-12 的单进程去重扩展为跨运行；`use_cache=False`（`--no-cache`）读写全旁路，写走原子写、IO 下放线程（c43def8）。
- **settings 注入库化（F7）**：`ConvertParams.settings` + `settings_context()`（ContextVar）——`run_convert_flow` 内一切 `get_settings()`（含子任务与 to_thread worker）看到注入对象，进程全局单例不动，并发流各自隔离；CLI 路径（未注入）行为不变；batch 共享 base_output_dir 与 `find_completed_for_input` 同步接线（e0a7390）。

### Tests / Build（2026-09-23 audit5 S7：基建与测试，详见 docs/REVIEW_2026-09-22b.md §八）

- **pytest-cov 接入（T-1）**：覆盖率配置入 pyproject（term-missing），工具依赖迁入 uv `[dependency-groups].dev`（`uv sync` 不装 `[project.optional-dependencies]` 的教训）；benchmarks 目录 `norecursedirs` 排除，`pytest tests` 不再误收集（c69a257）。
- **测试缓存隔离（T-3）**：conftest 把 `ARXIV2MD_BETA_CACHE__DIR` 指到 tmp_path，`-m real_paper` 不再读/写用户真实缓存（b39a712）。
- **对抗性 corpus 入 golden（根因 5）**：新增 `adversarial_paper.tex`（注释 `\if0`、假条件、verbatim、行首语法、特殊字符标题、ol start、multicolumn/multirow、CJK、内联 thebibliography）+ 6 个 golden 快照；当轮抓到并修复 2 个真 bug——`\end{document}` 被 orphan-end 修复注释掉导致 pandoc 全文解析死亡、CodeBlock `[attr, text]` 被读成三元组导致 verbatim 全部消失。已知限制 N-3（内联 thebibliography 合并渲染）钉住缓议（edb23f0）。
- **golden regen 可审查（T-4）**：`GOLDEN_REGEN=1` 输出 unified diff、无漂移时报错而非静默通过（a1b2c52）。
- **dynamic version（T-6）**：版本单源自 `__init__.__version__`，删除漂移的 requirements.txt（2362e8d）。
- **visitor walk 单源化（根因 4）**：`child_block_lists`/`iter_block_descendants`/`iter_inline_lists` 由 `_CHILD_SPECS` 驱动，NumberingPass 删除 ~60 行自持树遍历（algorithm.steps 被 3 个 walker 之一漏掉的漂移类根除）（076ae5f）。
- **契约 docstring 校正 + 死代码清理（T-12/T-13）**：白名单实为 3 项、删除无引用的 escape 别名（3044484）。

### Fixed（2026-09-23 audit5 S5：配置与数据族，详见 docs/REVIEW_2026-09-22b.md）

- **`paper-yml --update --force` 不可达（G4-1）**：CLI 层硬编码 `force=False`，报错文案让用户 "pass --force" 却永远复现同一拒绝；现透传。
- **settings 缓存键（G4-2 + T-8）**：缓存键只含 (user_path, environment)，进程内 env 变更 / YAML 编辑永远返回陈旧对象；现键含 env overlay 内容与用户文件 (mtime_ns, size)。附带：带引号的 env 值保持字符串（`USER_AGENT="true"` 曾被强转为布尔）；未知 env 键获得与 YAML 相同的 typo 告警。
- **search 排序映射（G4-3）**：`--sort submitted` 不是合法 arXiv sortBy 值，API 静默回落 relevance；对外语法保留，进 URL 前映射为 `submittedDate`。
- **BibTeX key Unicode（G4-5）**：`[^a-zA-Z]` 把 "Müller" 剥成空串、key 退化为 `{year}{yymm}` 易撞；改 Unicode 感知（与 formatter 一致），纯符号姓回退占位符。
- **config init 漂移（G4-6 + T-9）**：手写 starter 与 schema 漂移（dpi 200 vs 150、backoff 1.0 vs 3.0、整节缺失）且把版本号写死进 user_agent 使占位符注入永不更新；现直接产出经过 schema 校验的内置 default_config.yml（注释与占位符保留）。`config show --resolve-paths` 帮助文案改为只声明 cache.dir 解析。
- **settings 级 allow_stub 可审计（R-10）**：质量门槛按 "CLI 或 settings" 放行，但 manifest 只认 CLI 旗标；现 `_manifest_stub_status` 与门槛语义完全一致。
- **paper.yml 备份轮换（R-11 + T-10 + T-11）**：`.bak` 只有一代深，连续两次坏写失去原始副本；现先轮换到 `.bak2`。`date_added` 改 UTC（本地时区在午夜附近日期漂移）；`content.language` 优先取元数据值。pyyaml 可选导入为死代码（硬依赖），连同 metadata.py 的 E402 per-file ignore 一并移除。
- **bibliography 解析放宽（R-13）**：只认 `<section class="ltx_bibliography">`，ar5iv 变体（div/ul 顶层）落碎片化兜底；现按 class 匹配任意标签。
- **Crossref 结构化作者直传（R-14）**：display name 喂姓氏启发式，对 "van der Berg S."/"Y. Chen Jr."/"Jun Liu" 全错；现保留 given/family/suffix 结构化字段，resolver 直出 "Family, Given"（key 生成与 BibTeX formatter 均原生支持）。
- **幽灵 validator（T-7）**：`expand_cache_dir` 名不副实（原样返回，实际展开在 `resolved_cache_path`）；删除并在字段描述中注明。

### Fixed（2026-09-22 audit5 S4：运行时与并发族，详见 docs/REVIEW_2026-09-22b.md）

- **图片同名覆盖 + 并发撕裂（G3-1）**：不同子目录同名图都写 `images/fig.png`——并发下撕裂、后写覆盖前写的 stem 映射；现并发前预分配唯一名（`fig_1/_2`，对齐 local 路径既有消歧），全部写入走临时文件 + `os.replace` 原子替换。
- **batch 状态误导（G3-2）**：pdf_only（PDF 下载失败只剩 paper.yml）与 allowed_stub 产物被记 `status="ok"`；现 manifest 状态透传为 batch 记录与结果元组状态。
- **marker 认领硬失败（G3-3）**：FAT/exFAT/部分网络挂载 `os.link` 抛普通 OSError 使整次转换失败；现回退 `open("x")` 独占创建，已存在 marker 仍判占用。
- **`\input` 路径逃逸（G3-4）**：zip 层有 zip-slip 防护但两个 include 解析器没有；候选路径与 rglob 回退全部加 base_dir 包含校验（`Path.rglob` 会跟随 `..` 模式分量越界）。
- **batch worker 死亡挂死（G3-5）**：BaseException 杀死 worker 后 `queue.join()` 永久挂起、None 槽位被过滤导致后续行号静默前移；现 worker 记录槽位后优雅退出、producer 检测全员死亡后放弃投递、每行保槽（缺槽记 not-run）。
- **`--delay-seconds` 起始突发（G3-6）**：per-index sleep 使 j 个 worker 同时在 t=delay 齐发；改锁保护的全局 next-slot 门真实错峰。
- **CancelledError 分支未 await 子任务（G3-7）**："Task was destroyed but it is pending" 噪音；与 BaseException 分支对齐。
- **杂项（R-1/R-2/R-4/R-7/R-8/R-9）**：下载中途异常不再留孤儿 `.part`；PDF 魔数嗅探只读 5 字节；`foo % \input{x}` 行中注释不再内联（转义感知 `%` 检查，覆盖两解析器四处）；信号量注册表改 WeakKeyDictionary（id 复用继承耗尽信号量 + 无界增长）；`config validate` 失败恢复全局 settings；`-o ""` 告警而非静默回退。

### Fixed（2026-09-22 audit4，详见 docs/REVIEW_2026-09-22.md）

三路并行审计新发现 11 个 P1 + 20 余个 P2，分 6 阶段修复（S1-S5.2 + S6.1 本轮落地，~20 commits）：

- **转换正确性（上轮盲区）**：单图 emitter 零转义（alt 含 `]` 即断链）；表格 cell 转义破坏 `$P(a|b)$`（`\|` 变范数符号）；sidecar 重复 front matter；LaTeX 内链 target_id 语义错误 + label 缺失致交叉引用 repoint 失效；local.py 清洗连参删字（`\textbf{fast}` 丢 "fast"）
- **管线/网络**：orchestrator 非取消异常泄漏 tex_task；403/410/451 满重试（`http.non_retryable_status_codes` 可配置）+ raise_for_status 丢失 status_code；退避加 jitter；marker 认领竞态（`os.link` 原子认领）
- **输出/配置**：半截 paper.md 被幂等收养（原子写 + 主产物校验）；`~/path` 字面目录；paper-yml --update 覆写用户字段（`USER_OWNED_PATHS` 保护）+ 降级拒绝空壳覆写 + `.bak` 备份；CJK 标题字节截断（255B 限制）；`ARXIV2MD_RESULT_JSON` 移到落盘后
- **IR 加固**：FigureReorder 匹配 "Figures N" 复数/续接列表 + LaTeX label-ref 引用；SectionNumberingPass 幂等；thebibliography 后内容保留；ref-N 占位保号；colspan 保列对齐；菱形包含递归栈判环；`_fix_orphan_ends` 位置感知
- **语义卫生**：search 无结果 exit 1；引号剥离（透传保留）；host 精确匹配；ingest_paper 陷阱默认值 + 最后一个裸 ValueError 消失；citation 缓存扩展 arXiv id；real_paper 门槛改连通性探测

### Fixed（2026-09-20 审计，P1 确定性 bug）

- **Markdown 后处理不再破坏代码块**：`$5 and $10` 曾被当作 inline math 改写、fence 内 `**Table N**` 被改成引用块、fence 内空行被折叠；现所有后处理规则先摘出 fenced code 再处理（inline code 亦保护 math 清理），`$` 配对采用 pandoc flanking 规则（内容首尾空白视为字面量）。
- **math 清理 IndexError**：`$x$$$$$` 一类输入在 inline 区后跟空 display 区时崩溃。
- **引用年份解析**：fallback 年份提取 `group(1)` 恒取 "19"/"20"，所有无 ID 引用条目年份全错；改 `group(0)`。
- **`ltx_table` 表格题注丢失**：ar5iv 把题注放在 `figure.ltx_table > figcaption`，此前整体被丢（表格无题注、编号与正文引用错位）；现 figcaption 兜底进入 `TableIR.caption`，并新增 `TableIR.label` 携带元素 id。
- **LaTeX 图片 label 错配**：`\includegraphics` label 映射此前用被 float 重排过的位置索引查全量图片列表，有内联图或失败图时标签会拿到别的图；现按源文件身份（`ProcessedImages.source_paths`）直查。
- **引用 run 吞空格**：`[12] the method` 曾渲染为 `(12)the method`；分隔符现仅在其两侧都是引用时才合并。
- **`\if0` 内 bibitem 占号**：bibitem 编号统计先于 `\if0` 死代码剥离执行，其后所有 `\cite` 编号整体偏移；已调整顺序。
- **TeX 下载限流不再杀死 HTML 转换**：镜像回退失败抛出的裸 `NetworkError`（如 429）此前未被降级捕获，整篇转换失败；现按设计降级为无图转换。
- **PDF-only 论文的 PDF 兜底可用**：质量门槛此前在任何写入（含 PDF 下载任务）前执行，PDF-only 论文默认必抛 exit 5 且 PDF 不落盘；现 `pdf_only` 路径跳过门槛、不写 paper.md（stub 永不落盘）、正常下载 PDF 并记录 `status="pdf_only"` manifest。
- **输出目录并发覆盖**：并发转换同一论文的 v1/v2（不同 identity、同名目录）此前互相覆盖 marker 与输出；现以 marker 排他创建选举 + 确定性碰撞后缀，各得各目录，同 identity 重跑仍幂等复用。
- **demo 脚本重写**：旧 demo 使用两代前的 API（一跑即 TypeError/ValueError），现走与 CLI 相同的 `run_convert_flow` 公开入口。

### Fixed（2026-09-20 审计，P2 健壮性）

- `close_http_client` 同步重置全局限速锁（跨 `asyncio.run` 复用进程时曾抛 "bound to a different event loop"）；stale client 重建时尽力关闭旧连接池；删除显式 proxy 读取（恢复 httpx `trust_env` 的 NO_PROXY 语义）。
- 毒化 HTML 缓存自愈：占位页守卫命中缓存时删除坏缓存并重取，不再在 TTL 内每次运行都失败。
- arXiv API 重试收敛到 `request_with_retries`：404 立即放弃、不可重试 4xx 不再满重试、不再吞异常；删除 `_merge_metadata` 恒假 elif 死代码；Atom feed `author.name=null` 不再导致整条 bibtex 静默丢失。
- orchestrator `tex_task` 与 finalize `pdf_task` 在异常路径上不再泄漏；sidecar `unlink` 加 `missing_ok`；manifest `pdf_path` 仅下载成功后记录。
- pass 顺序修正：`SectionFilterPass` 移到 `SectionNumberingPass` 之后，`--sections sec_x`（struct_id 选择）此前**静默无效**，现生效；被滤节连同编号前缀一起删除，"过滤节不编号"语义保持。
- struct_id 去重：unnumbered 节子节不再与正常编号节撞车；JSON emitter 位置回填跳过已占用 id（unnumbered References 曾与 §4 撞出重复 `sec_4`）。
- ar5iv `#S4` 式节内链接以元素 id 为权威映射 key，过滤删节后不再被位置推导改写到错误锚点。
- Abstract 双重标题消除：metadata 与正文均剥 "Abstract " 前缀/标题块。
- 作者解析：机构关键词改词边界匹配（"Smith" 不再因含 "mit" 被当机构丢弃）；bold/italic 配对改共享根文档序遍历（片段重解析下不再全部 bold 优先）。
- 嵌套有序列表缩进按父标记宽（CommonMark），嵌套结构不再退化为段落延续文本。
- IR visitor 补 `figure.images`（文本统计/内容指纹不再漏图）；`emit()` 与 `write_bundle()` 统一 struct_id 回填；graph 资产节点按 path 去重。
- TeX 解压改任务私有临时目录 + 原子替换（并发同论文时一方失败不再删掉另一方的解压目录）。
- `math.GT/0309136` 等带点旧式 arXiv ID 现可解析。
- real_paper 测试缓存路径改由 settings 解析（尊重 XDG），并默认排除出常规测试运行（见下）。

### Changed（2026-09-20 审计）

- **golden 快照改锁实跑产物**：`test_golden_snapshot` 弃用手搭 pass 序列（含已废弃 AnchorPass），改用 `build_default_pipeline`；补 `sample_paper.bbl` + `\cite` fixture，references 路径首次纳入快照；LaTeX 节标题现带编号（`## 1 Introduction`）、`paper.meta/document.json` 的 struct_id 与 tool_version 修正。
- **user_agent 版本单源**：default_config.yml 改为占位符，加载时由包 `__version__` 注入；JSON meta 的 `tool_version` 以 `__version__` 为主（dist 元数据可能陈旧）。pyproject 与 `__init__.py` 仍需发版时同步（见 REVIEW §六）。
- settings：user YAML 未知键打 warning（`extra="ignore"` 保留）；`real_paper` 标记测试默认排除（`addopts = "-m 'not real_paper'"`，显式 `-m real_paper` 运行）。
- pre-commit：`core.hooksPath` 现已配置（`.githooks/`），hook 追加 ruff + mypy 强制门禁（此前 ruff/mypy/密钥扫描三道门实际均不生效）。
- `mypy src` 清零（原 17 错集中收敛于 pandoc AST 提取点与 `arxiv_abs_html.py`）。

### Removed（2026-09-20 审计）

- 恒写空的 `paper.bib.json`（无下游消费者；参考文献在 split References markdown 中）。
- 永久 skip 的占位测试文件 `tests/test_integration.py`；`test_query_parser.py` 中从不调用被测函数的恒真断言（改为真实调用）。
- `_merge_metadata` 中恒假 elif 的 30 行作者匹配合并死代码。

### Added

- **退出码语义化**：`NetworkError`→3（下载失败/ID 不存在）、`ParseError`/`IngestionError` 等管线错误→4、`StorageError`/`ImageProcessingError`→6；新增 `EmptyContentError`（5，stub 被拒）与 `PdfFallbackCompleted`（7，TeX 失败但 PDF 兜底完成）。batch 汇总仍为任一失败→1。
- **stub 质量门**：写 `paper.md` 前按 `output.stub_min_bytes`（默认 5000）/`output.stub_min_tokens`（默认 1000）双门 OR 校验，不达标抛退出码 5 而非静默写空文件；`--allow-stub`（或 `output.allow_stub`）放行，放行时 manifest 记 `allowed_stub`。
- **幂等跳过 / 断点续传**：convert 与 batch 在转换前按 `.arxiv2md-paper` identity + 非空 Markdown 检查已完成输出并跳过（batch 结果标 `skip-done`）；`--force/-f` 跳过检查强制重转。
- **batch ID 去重**：重复行（含 URL/裸 ID 混写、本地路径 resolve）只转换一次，结果标 `duplicate of line N`，不消耗并发槽。
- **export.arxiv.org 镜像回退**：arxiv.org 的 HTML/PDF/TeX 下载遇 404 或重试耗尽仍 429 时，自动经 export 镜像重试一次（`urls.arxiv_mirror_host`，置空禁用；`http.mirror_on_404`/`http.mirror_on_rate_limit` 可分别关闭）。`NetworkError` 新增 `status_code` 属性支撑。
- **产物自描述 manifest**：每篇论文目录写入 `paper.manifest.json`（id、标题、来源 URL、字节数/token、耗时、状态 ok|allowed_stub|pdf_fallback）；batch 结束在输出根增量维护 `download_manifest.json`（totals + entries，原子重写，崩溃后重跑自动预填已完成条目）。
- **TeX 失败 PDF 兜底**：`--parser latex` 下 TeX 源损坏/缺失时自动下载 arXiv PDF 到输出目录并提示 mineru-parse 命令，抛退出码 7；不写 Markdown 以免污染幂等判定。batch 中记为 `pdf_fallback`（非硬失败）。
- **`search` 子命令**：`arxiv2md-beta search "title phrase" [--author ...] [--field ti|all|abs] [--sort ...] [--json]`，封装 arXiv Atom API 搜索（复用限速与重试），供转换前核对 ID。
- batch 结果表新增 status 列（ok / error / skipped / skip-done / duplicate / pdf-fallback）。

### Changed

- **HTML 日期兜底防漂移**：Atom API 缺失时，HTML 解析日期与 arXiv id 推导的 YYMM 做年月一致性校验，不一致信 id（页面日期可能是 latest version 的 updated 日期）；抽取为 `resolve_submission_date()`。
- `output/markdown_utils` 新增 `count_tokens()`（返回原始 int），`format_token_count` 改为基于它格式化。

## [0.15.1] - 2026-08-20

PDF-only 论文（无 TeX 源、无 HTML 渲染）导致的两类失败。

### Fixed

- **TeX 下载崩溃**：arXiv `/src/` 端点对 PDF-only 提交返回 HTTP 200 + `application/pdf`（非 404），PDF 字节被当作 tar.gz 解包，报 `Invalid tar file: not a gzip file` 且 `ImageExtractionError` 直穿杀死整个 convert。现按 content-type + `%PDF-` magic bytes 双重检测，抛 `TexSourceNotFoundError` 走既有降级路径（无图继续转换），坏文件不再进缓存。
- **占位页静默产出垃圾**：arXiv HTML 404 时 ar5iv 对 PDF-only 论文返回 HTTP 200 的 "No content available" 占位页，管线把它当正文，产出 0 sections、标题为 "No content available" 的空 `paper.md`。现检测占位页（主 URL / ar5iv 回退 / 缓存命中三条路径）并抛明确 `NetworkError`。

## [0.15.0] - 2026-08-18

图片链路正确性（R1）+ 编号单一事实来源（R2）。含两处输出格式变更（见 Changed）。

### Fixed（R1 — 图片链路）

- **ImageResolver 错配收紧**：stem 子串匹配降为最后一级 fallback 并加词边界约束（"fig" 不再错配 "fig2.png"，下划线包裹名仍可命中）；索引 fallback 不再"向前顺延"偷取其他 figure 的图片——同一 figure 的重复解析（多子图）按 base/base+1/base+2 连续分配，基索引被占则返回 None；1 基向后兼容分支仅在 map 无 0 键时生效。
- **本地路径 SVG 不再丢失**：`ingestion/local.py` 与 `local_html.py` 此前不传 SVG 输出目录，内联 `<svg>` figure 整图被静默丢弃。
- **LaTeX 无扩展名探测**不再把临时目录绝对路径写进 Markdown，改为 `<images_subdir>/<name>` 相对路径（`LaTeXBuilder` 新增 `images_subdir` build 参数）。
- **图片失败可见化**：`ProcessedImages` 新增 `failed` 列表，处理失败的图片汇总 warning（此前逐条静默消失）。
- **TikZ 快速失败**：pdflatex 不可用（FileNotFoundError）只探测一次并跳过全部 snippet，不再每个 snippet 等待 45s 超时。

### Changed（R2 — 编号单一来源；⚠️ 输出格式变更）

- **NumberingPass 成为唯一编号源**：HTMLBuilder 停止为无 caption figure 预写 `figure-N`；pass 预扫描全部 caption 派生 id，自动编号跳过已占用号；anchor 全局唯一——重复 caption id（附录 "Figure 1" 重现）时 `figure_id` 保留 caption 语义、anchor 去重为 `figure-1-2` 等；equation anchor 由公式自身编号驱动（`eq-3`，去括号），不再用位置计数。
- **JSON bundle 不再改写语义**：`_assign_struct_ids` 只补缺失的 struct_id（不再把 `sec_1_2` 覆盖为 0 基 `sec_0_1`）；block 的 `order_index` 保留 builder 的文档级值（缺失才补）；`write_bundle` 深拷贝后工作，不再 mutate 输入 doc。
- **图内链锚点表化**：figure/algorithm 携带 arXiv 元素 id（如 `S1.F1`）为 label，NumberingPass 构建 label→anchor 映射并把内部链接重定向到真实 anchor（替代 `S1.F1 → figure-全局计数` 的猜测）。
- **Markdown emitter 转义**（⚠️ 输出格式变更）：链接文本 `[`/`]` 转义、URL 空格/括号百分号编码；表格单元格内换行转 `<br>`（不再撕开表格）；figure/table caption 多行时逐行加 `>` 前缀；上/下标由 `^1`/`_i` 改为 `<sup>1</sup>`/`<sub>i</sub>`（裸前缀与 Markdown 强调/数学符号冲突）。
- SVG 持久化从 HTMLBuilder（文件 I/O 副作用）移至 ingestion 层 `persist_inline_svgs()`，文件名使用配置的 `images_subdir`（消灭硬编码 `images/`）。
- `config init` 模板与 `default_config.yml` 的 user_agent 版本串统一为当前版本（此前分别为 0.6.1 / 0.1）。


## [0.14.0] - 2026-08-18

全项目架构评审与重构：修复 11 个确定性 bug、收敛 4 份复制的收尾代码、消除 ingestion→cli 依赖倒置。评审由三位并行探索代理完成全面扫描后按 P0-P3 分阶段实施。

### Fixed（P0 确定性 bug）

- **配置合并链**：`--include-anchors` / `--linked-citations` 改为三态 flag（`--flag/--no-flag`），仅显式传参时覆盖 YAML/env（此前 CLI 默认 `False` 无条件覆盖用户 YAML）；`apply_cli_overrides` 补上缺失的 `linked_citations` 分支。
- **LaTeX 路径功能漂移**：`--remove-inline-citations` / `--linked-citations` 现已接入远程 LaTeX、本地归档、本地 HTML 全部 ingestion 路径（此前被静默忽略）。
- **图编号 0/1 基混用**：HTML builder 无 caption 图的 `figure_id` 与 `figure_index` 统一为 1 基。
- **元数据抓取失败降级**：orchestrator 中 arXiv API 失败改为回退 HTML 解析的作者/日期，而非取消整个转换。
- **batch 三个语义 bug**：`--delay-seconds` 移入信号量内（真正限速）；未预期异常不再从 `gather` 冒出炸掉整个 batch。
- **arXiv ID 去 version**：新增 `utils/arxiv_ids.strip_version()`（正则 `v\d+$`）替换全部 7 处脆弱的 `split("v")[0]`。
- **下载缓存原子写**：PDF/TeX 缓存改为 temp+rename，并发转换同一论文不再写坏缓存。
- **arXiv tarball 路径穿越防护**：`_extract_archive` 合并到已加固的 `_extract_tar_archive`（本地路径版本本有检查，远程版本缺失）。
- **Crossref DOI 误判**：`is_arxiv_doi` 由子串匹配收窄为 `10.48550/arxiv` 前缀匹配。
- **图像子进程超时**：`subprocess.TimeoutExpired` 纳入 orchestrator 降级捕获，不再中断转换。

### Fixed（P3 边界 bug）

- `FigureReorderPass` 改为按对象身份定位 figure 与引用段落（修复多图交错移动时的错位/IndexError）。
- unnumbered section 子树编号延续同级序列（消除重复 `struct_id`/anchor）；equation anchor 不再产出非法的 `eq-(3)`。
- LaTeX 多引用（`target_id="35,2,5"`）正确渲染并支持逐个 `#ref-N` 链接；内联图片不再把 width/height 拼进 URL（破坏 GFM 链接目标）。
- 本地归档 `_copy_local_images` 同名图加 `_1/_2` 后缀防静默覆盖（与 local_html 行为一致）。
- Section 过滤统一为规范化精确匹配（`utils/section_titles.py` 单一来源），消除 sections tree 与实际输出内容的语义分叉（子串匹配导致的矛盾）。

### Changed（架构收敛）

- **收尾代码收敛**：新增 `ingestion/ir_finalize.finalize_ingestion_output()`，替换 4 份复制的 summary/tree/paper.yml/structured-export 尾巴（漂移曾导致 LaTeX 路径丢失 flags）。
- **网络重试统一**：新增 `network/retry.request_with_retries()` 收敛 Crossref/OpenAlex/abs-page 三个 best-effort 重试循环；不可重试 4xx 不再浪费重试。
- **convert/batch 选项共享**：新增 `cli/options.py`，21 个选项注解单一定义，杜绝两份签名漂移。
- **依赖倒置消除**：`ConvertParams` 下沉至包根 `params.py`，ingestion 层不再 import `cli/`。
- **naming scheme 单一来源**：`FIXED_INTERNAL_SCHEMES` 移入 `output/layout.py`；删除失效的 `ConvertParams.naming_scheme`（实际读取走 settings）。
- **paper.yml 单一序列化路径**：`save_paper_metadata` 委托 `write_paper_yml_file`。
- `config show` 改为全量 model_dump（手工枚举已落后 schema）；`config validate` 不再把被验证文件写入全局 settings。

### Removed

- `--remove-toc`（全链路 no-op 死参数）、`split_sections_at_reference`、`_fix_citation_links`、僵尸结果侧车 `write_result_json_sidecar`、`PlainTextEmitter`、`FigureCollector`、`_used_image_indices`、`cache/` 与 `html/serializers/` 残档。


## [0.13.1] - 2026-07-13

### Fixed

- **LaTeX parser: 修复 figure* 环境中多图片丢失问题**：`_build_figure_from_pandoc` 现在通过 `_inlines_from_pandoc` 处理 figure body 中的 Para 块，正确提取嵌套在 Span 节点中的所有 Image。之前的实现只检查 Para 的直接子节点，导致 Pandoc 将多个 `{\includegraphics{...}}` 转换为 `Para → Span → Image` 结构时，只有第一个图片被提取，其余图片丢失。修复后，Appendix 中的 5 个图片（1706.03762 论文）全部正确输出。

## [0.13.0] - 2026-07-13

### LaTeX IR Builder — 引用、编号、侧边栏对齐

LaTeXBuilder（Pandoc JSON AST IR Builder）在远程 arXiv LaTeX 路径（`--parser latex`）上实现与 HTML 路径（ar5iv）一致的输出质量。本次修改完成了 Phase 5（LaTeX 迁移到 IR）的收尾工作，修复了 6 个真实论文 1706.03762（Attention Is All You Need）测试中发现的准确性问题。

### Added

- **`SectionNumberingPass`**（`ir/transforms/numbering.py`）：LaTeX section 的分层编号（`1`, `1.1`, …）。跳过 unnumbered（`\section*{}`）和 paragraph-level（`level>=5`）标题。结果直接写入 `SectionIR.title`，使 MarkdownEmitter 输出 `## 1 Introduction` 而非 `## Introduction`。
- **`SectionIR.unnumbered`** 字段（`ir/document.py`）：标记 starred LaTeX sections，供 `SectionNumberingPass` 和 `split_ir_sections` 使用。

### Fixed

- **引用解析**：`\cite{key}` 和 `\citep{key}` 现在解析为引用编号（如 `[[13]]`），通过从 `\bibitem{key}` 顺序提取的 `_cite_key_to_num` 映射实现。多引用渲染为 `[[35], [2], [5]]`，与 ar5iv HTML 格式一致。
- **标题层级**：Pandoc AST 层级偏移 +1（`\section=1` → IR level=2），现与 ar5iv（`\section` → `h2`）对齐。
- **References 格式**：thebibliography Div 现在渲染为带 `- ` 前缀的无序列表，而非纯段落。参考文献部分标记为 `unnumbered`，避免 `## 8 References` 被主编号方案计数。
- **Sidecar 分割**：`split_ir_sections` 现在在匹配参考文献/附录标题之前，会去除标题中的编号前缀（如 `"8 "`），使分割逻辑与 `SectionNumberingPass` 兼容。
- **杂散 bibitem 标签**：pandoc 生成的 bibitem 标签段落（如 `10`，来自 `\bibitem[10]{key}`）会被过滤，不会在参考文献列表中渲染为杂散条目。
- **杂散 `\cite` RawInline**：未被 pandoc 解析为 Cite 节点的原始 LaTeX 引用命令（如图注中）现在会被丢弃，而非泄漏到输出中。
- **无扩展名图片**：`_resolve_image_src` 现在通过探测 `base_dir` 中的常见扩展名（`.png`、`.jpg` 等），为没有扩展名的 LaTeX `\includegraphics` 路径执行回退。
- **插图前块丢弃**：在第一个 section 标题之前积累的块（权限声明、maketitle 产物）会被丢弃，避免产生空的 `## ` 标题。
- **无标题文档**：没有 section 标题的极简文档（如 `\begin{document} Hello. \end{document}`）会获得一个包罗万象的无名 section，而非静默丢弃所有内容。
- **Sidecar 中的摘要重复**：在发出 References/Appendix sidecar 之前临时清除 `doc.abstract`，防止摘要在每个 sidecar 文件中重复出现。

### Changed

- **LaTeXBuilder**：`_build_sections` 完全重写——基于栈的层次结构替换为扁平列表 + `_build_section_hierarchy` 后处理。参考文献提取从 `doc.bibliography` 移除；参考文献现在作为普通 `SectionIR` 包含在 `doc.sections` 中。
- **_hooks.py**：导出列表包含 `SectionNumberingPass`。
- **Ingestion pipeline**：`SectionNumberingPass` 在 LaTeX 路径中添加到 `PassPipeline`（位于 `NumberingPass` 之后，`FigureReorderPass` 之前）。

## [0.12.0] - 2026-06-24

### Performance

- **HTTP client 全面复用**：PDF 下载、TeX source 下载、OpenAlex API 统一使用共享 `httpx.AsyncClient`（`network.http.get_http_client()`），配合请求级超时，避免每次网络请求新建连接池。
- **LaTeX 解析异步化**：HTML 旧路径、LaTeX 路径、本地归档路径的 `parse_latex_to_markdown()` 均通过 `asyncio.to_thread()`  offload 到线程池，避免阻塞 pandoc 调用阻塞事件循环。
- **图片处理全异步**：旧 HTML/本地归档路径中的图片处理改为 `await process_images_async()`，与 IR 管线保持一致，使用 `ProcessPoolExecutor` + 线程池并发。
- **IR builder 与 visitor 类型基础加固**：`IRNode` 基类补全 `type` 字段，消除 visitor 中的类型盲区。

### Engineering

- **静态检查清零**：`ruff check`、`ruff format`、`mypy src/arxiv2md_beta` 均通过。
- **CI/CD**：新增 `.github/workflows/ci.yml`（lint/type/test 矩阵）和 `.github/workflows/release.yml`（tag 触发 PyPI 发布 + 版本校验）。
- **Pre-commit 统一**：`.githooks/pre-commit` 末尾追加 `exec pre-commit run --show-diff-on-failure`。
- **入口统一**：`ingest_paper()` 的 HTML 模式默认委托给 `IngestionOrchestrator`，旧路径保留用于 LaTeX/本地归档。
- **死代码清理**：删除 `html/markdown.py::convert_html_to_markdown_v2` 及 `latex/parser.py` 中 7 个未调用函数。
- **文档更新**：重写 `AGENTS.md`，更新架构图、CLI 示例与配置说明。

### Changed

- **Version**: 0.11.0 → 0.12.0

Wrapped up by Kimi (kimi-k2.7 via kimi-code) on 2026-06-24

## [0.11.0] - 2026-06-19

### Performance

- **IR HTML pipeline image processing is now asynchronous and parallel**: `process_images_async()` uses a `ProcessPoolExecutor` for PDF→PNG conversion and a thread pool for raster copies, significantly speeding up papers with many figures.
- **HTML and API metadata are fetched concurrently** in `IngestionOrchestrator.run()`, reducing network wait time.
- **Shared `httpx.AsyncClient` is reused** across arXiv API, Crossref, and author-enrichment requests to preserve connections and avoid repeated TLS handshakes.
- **IR builder reuses `ParsedArxivHtml`**: `HTMLBuilder.build()` now accepts a `ParsedArxivHtml` instance, avoiding a second full-HTML BeautifulSoup parse.
- **tiktoken encoding is cached** in `_format_token_count()`, removing repeated `tiktoken.get_encoding()` calls.

### Added

- New CLI flag `--download-pdf / --skip-pdf-download` to control whether the arXiv PDF is downloaded into the output directory. Default remains `True` for backward compatibility; downstream `paper-pipeline` defaults to skipping it for speed.
- `ParsedArxivHtml` now carries `document_root` so downstream builders can reuse the already-parsed DOM.

### Changed

- **Version**: 0.10.6 → 0.11.0

Wrapped up by Kimi (kimi-k2.7 via kimi-code) on 2026-06-19

## [0.10.7] - 2026-06-19

### Fixed

- **IR pipeline HTML→Markdown formatting issues**:
  - Display math inside list items is now rendered with proper `$$` block delimiters and indentation, instead of leaking as raw LaTeX or breaking list structure.
  - Paragraphs containing display math (e.g. `<span class="ltx_p">` with an inline `<table class="ltx_equation">`) are now split into separate paragraph/equation blocks so display math is emitted as a block-level element.
  - The Markdown post-processor now preserves indentation on multi-line display math blocks, keeping list-item equations correctly nested.
  - The `_format_markdown_output` display-math regex now matches indented `$$` fences, preventing it from accidentally consuming equations inside list items.
  - List item block-level content (equations, figures, code, etc.) is indented at least 4 spaces per nesting level so standard Markdown parsers recognise it as part of the list item.

### Changed

- **Version**: 0.10.6 → 0.10.7

Wrapped up by Kimi (kimi-k2.7 via kimi-code) on 2026-06-19

## [0.10.6] - 2026-06-18

### Added

- New `--include-anchors` flag (and `output.include_anchors` setting) to optionally emit `<a id="..."></a>` anchor tags in generated Markdown. Default is `false`, so anchors are stripped from the final output.
- Final Markdown post-processing now cleans math formulas by removing trailing LaTeX spacing commands such as `\,`, `\ `, `\;`, etc.
- Inline math formulas are now padded with spaces around the `$` delimiters when adjacent to words.

### Fixed

- **IR pipeline HTML→Markdown formatting issues**:
  - `<br class="ltx_break"/>` tags at block level no longer leak as raw HTML; they are now ignored so paragraph/section spacing stays clean.
  - Code listings mis-labelled as Python (e.g. `pip install causal-learn`) are reclassified to `bash` when the content is an obvious shell command, or `text` when it is not valid Python syntax. Both base64 payload and line-by-line listing paths are covered.
  - Pipe characters `|` inside Markdown table cells are now escaped as `\|` so they do not corrupt the table layout.
  - `<math display="block">` elements are now emitted as display math (`$$...$$`) instead of inline math.
- **Legacy pipeline HTML→Markdown formatting issues**:
  - Ordered lists (`<ol>`) are now rendered with `1.`, `2.` numbering instead of always using `- ` bullets.
  - Tables without `<tbody>/<thead>/<tfoot>` no longer duplicate cells into every row due to an incorrectly nested `rows.append(values)`.
  - Code listings mis-labelled as Python are reclassified to `bash`/`text` using the same content-based heuristic as the IR pipeline.
- **v2 serializer registry**:
  - Inline tags (`em`, `i`, `strong`, `b`, `code`, `a`, `sup`, `sub`, `br`, `math`, `cite`, `span`) are now registered to their concrete serializer classes instead of the base `InlineSerializer`, so formatting and links are preserved when the v2 serializers are used.

### Changed

- **Version**: 0.10.5 → 0.10.6
- Updated `.gitignore` to also ignore the runtime `outputs/` directory.

Wrapped up by Kimi (kimi-k2.7 via kimi-code) on 2026-06-18

## [0.10.5] - 2026-05-29

### Fixed

- **Exception specificity across core modules**: Replaced 8 instances of bare `except Exception` with concrete exception tuples, improving error transparency and preventing unintended swallowing of programming errors.
  - `html/serializers/block.py`: `(UnicodeDecodeError, base64.binascii.Error)` for base64 decoding of `<pre>` code blocks.
  - `ingestion/local.py`: `(OSError, UnicodeDecodeError)` for LaTeX metadata extraction; `(OSError, ValueError, RuntimeError)` for HTML parsing; `OSError` for image file copy failures.
  - `ingestion/local_html.py`: `OSError` for HTML file read; `(ValueError, RuntimeError, OSError)` for HTML parse failures.
  - `ir/builders/latex.py`: Fixed a precedence bug in the section-stack pop condition—`while stack and stack[-1][0] >= current_level if current_level is not None else True` was parsed as `(while stack and stack[-1][0] >= current_level) if current_level is not None else True`, which could skip the pop loop entirely when `current_level` was `None`. Now correctly written as `while stack and (current_level is None or stack[-1][0] >= current_level)`.
  - `latex/structured.py`: Replaced a local `from importlib.metadata import version` with a top-level `import importlib.metadata` and catches `PackageNotFoundError` specifically.
  - `output/metadata_tex.py`: `(RuntimeError, ValueError, OSError)` for TeX affiliation merge failures; `(NetworkError, Arxiv2mdError, OSError)` for TeX fetch failures.
  - `settings/loader.py`: `(yaml.YAMLError, OSError, IOError)` for default config load failures.

### Changed

- **Project hygiene**: Moved `OPTIMIZATION_PLAN.md` to `docs/old_OPTIMIZATION_PLAN.md` and removed stale `.prompts.md` from the repository root.
- **Version**: 0.10.4 → 0.10.5

Wrapped up by Kimi (kimi-k2.6 via kimi-cli) on 2026-05-29

## [0.10.4] - 2026-05-13

### Fixed

- **LaTeX figure numbering and positioning bugs**:
  - `_remove_pandoc_divs` no longer strips blank lines inside `::: wrapfigure` divs, preventing anchor/image/caption blocks from collapsing into a single block.
  - `_renumber_figures_by_position` now renumbers all `> Figure N:` captions sequentially by document order, eliminating duplicate numbers caused by wrapfigure/figure/markdown-image handlers running in type-order rather than document-order.
  - `reorder_figures_to_first_reference` in `output/formatter.py` now detects merged figure blocks and skips caption blocks when searching for figure references, preventing figures from being relocated to the wrong section.

- **LaTeX reference "公式" false positive**: `_fix_references` only prepends the "公式" prefix when the label actually starts with `eq:`, so `\autoref{fig:xxx}` is rendered as `[fig:xxx](#fig:xxx)` instead of `[公式 fig:xxx](#fig:xxx)`.

### Added

- **Test coverage**: New `tests/test_latex_parser.py` with 7 tests for `_beautify_math_display` covering inline display-math blockification, trailing text, multiple blocks, boundary conditions, and internal newline collapsing.

### Changed

- **Version**: 0.10.3 → 0.10.4

Wrapped up by Kimi (kimi-k2.6 via kimi-cli) on 2026-05-13

## [0.10.3] - 2026-05-13

### Fixed

- **LaTeX Parser Ignored by IR Pipeline**: The default IR pipeline (`IngestionOrchestrator`) only supports HTML content parsing and silently ignored the `--parser latex` flag, producing empty "Untitled Document" output with 0 sections.
  - Fix: `run_convert_flow()` in `cli/runner/convert.py` now routes `--parser latex` requests to the legacy LaTeX pipeline, which correctly resolves TeX includes, extracts titles/sections, and emits full Markdown.
  - Affected: arXiv papers with multi-file TeX sources (e.g., `\input{sec/...}`) where HTML parsing yields no meaningful content.

### Changed

- **Version**: 0.10.2 → 0.10.3

Wrapped up by Kimi (kimi-k2.6 via kimi-cli) on 2026-05-13

## [0.10.2] - 2026-04-29

### Fixed

- **ImageResolver Stem Matching Too Permissive**: `_try_stem()` previously used `stem.lower() in src.lower()`, which caused false matches when a directory name in the HTML img `src` path happened to contain a valid stem. For example, `/html/.../Modality_Consistency/Modality_Consistency_Challenge.png` was incorrectly resolved to `Modality_Consistency.png` because the directory `Modality_Consistency` matched as a substring.
  - Fix: Stem matching now restricts substring checks to the **basename only** (`src_basename.lower()`), preventing directory-name collisions. Exact stem matches are still tried first.
  - `_try_index()` now guards against reusing already-consumed indices, eliminating duplicate image assignments.

- **JSON Schema Drift**: Regenerated `paper.document.schema.json` and `paper.meta.schema.json` to match the current Pydantic 2.9.2 output.

### Changed

- **Version**: 0.10.1 → 0.10.2

Wrapped up by Kimi (kimi-k2.6 via claude-code) on 2026-04-29

## [0.10.1] - 2026-04-28

### Fixed

- **BeautifulSoup Duplicate Parsing Elimination**: `HTMLBuilder._tag_to_blocks()` no longer re-serializes container children via `"".join(str(c) for c in tag.children)` and re-parses with `BeautifulSoup(...)`. Instead, the new `_children_to_blocks()` helper traverses children directly, avoiding O(n²) DOM operations.
  - Affects: `section`, `article`, `div`, `span` containers and `blockquote` blocks.

- **HTMLBuilder Footnote Queue**: `list.pop(0)` replaced with `deque.popleft()`, eliminating O(n²) list shifts when flushing pending footnotes.

- **Exception Specificity**: Replaced 5 instances of bare `except Exception` in core paths with concrete exception tuples.
  - `ir/emitters/json_emitter.py`: `(ImportError, ModuleNotFoundError)` for `importlib.metadata` fallback.
  - `images/resolver.py`: `(OSError, ValueError, TypeError, RuntimeError)` for image processing failures.
  - `network/arxiv_api.py`: `(ValueError)` for `datetime.fromisoformat`, `(AttributeError, ValueError, TypeError, KeyError)` for XML metadata extraction, `(httpx.RequestError, httpx.HTTPStatusError, ValueError, TypeError)` for Crossref fetch.

### Changed

- **Legacy Pipeline Deprecation**: `--legacy` flag now emits a `DeprecationWarning` on use. Help text updated to indicate deprecation and planned removal in v1.0.0.

- **Version**: 0.10.0 → 0.10.1

Wrapped up by Kimi (kimi-k2.6 via claude-code) on 2026-04-28

## [0.10.0] - 2026-04-28

### Added

- **IngestionOrchestrator**: Extracted the monolithic 340-line `_process_arxiv_paper_ir()` into a stateful 15-step orchestrator (`ingestion/orchestrator.py`).
  - Each step (`_fetch_html`, `_parse_html`, `_build_ir`, `_run_transforms`, etc.) is a discrete, testable method.
  - Pipeline state (HTML, parsed DOM, API metadata, image resolver, DocumentIR) is held as instance attributes.
  - `_merge_affiliations()` implements three-layer merge (API → HTML → TeX) with NFKD Unicode normalization.

- **ImageResolver**: Unified image path resolution layer (`ir/resolvers/images.py`).
  - Supports three resolution strategies: `index_map` (HTML figure index), `stem_map` (TeX filename stem), `path_map` (exact path match).
  - Strategy priority: exact path > stem match > index match > original fallback.
  - Result caching per resolver instance eliminates redundant lookups.
  - Both `HTMLBuilder` and `LaTeXBuilder` now delegate to `ImageResolver`.

- **LaTeXBuilder Footnote & Citation Support**:
  - `\footnote{...}`: Converted to `SuperscriptIR` marker (`¹`) + footnote content blocks (flushed at block boundaries).
  - `\cite{...}`: Extracted citation IDs rendered as superscript markers (e.g., `[smith2020]`).
  - Previously both were silently discarded (`return None`).

- **Exception Hierarchy**: Expanded `exceptions.py` with domain-specific errors.
  - `ParseError` — HTML/LaTeX parsing failures (with optional `source_snippet`).
  - `BuilderError` — IR builder failures.
  - `TransformError` — Transform pass failures.
  - `EmitterError` — Markdown/JSON emitter failures.

- **Tests**:
  - `tests/ir/test_image_resolver.py`: 16 unit tests covering exact/stem/index matching, priority, caching, case insensitivity, combined maps.
  - `tests/ir/builders/test_latex_builder.py`: 2 new tests for footnote and citation conversion.
  - `tests/test_integration_real_papers.py`: 5 LaTeX pipeline integration tests (TeX download → expansion → DocumentIR → Markdown emission).

### Changed

- **Transform Pipeline Order**: `SectionFilterPass` now runs before `NumberingPass`.
  - Reduces work for downstream passes when `--section` filtering is active.
  - Order: `SectionFilter` → `Numbering` → `FigureReorder` → `Anchor`.

- **BeautifulSoup Footnote Queue**: `list.pop(0)` replaced with `deque.popleft()` in `HTMLBuilder`, eliminating O(n²) list shifts.

- **Broad Exception Handling**: Replaced 4 instances of bare `except Exception` in `orchestrator.py` with specific exception tuples `(OSError, ValueError, TypeError, RuntimeError)`.

- **Version**: 0.9.2 → 0.10.0

Wrapped up by Kimi (kimi-k2.6 via claude-code) on 2026-04-28

## [0.9.2] - 2026-04-28

### Fixed

- **Author affiliation extraction for <br>-delimited personname**: Papers like 1706.03762 (Attention Is All You Need) put all authors in a single `ltx_personname` with `<br>` separators. The parser previously returned empty affiliations because the combined text exceeded the 80-char threshold.
  - Fix: Added `_parse_br_delimited_authors()` in `html/parser.py` to split by `<br>`, detect names vs affiliations, and build proper `ParsedAuthor` records.

- **Author affiliation enrichment from API metadata**: IR pipeline now prefers arXiv API author affiliations over HTML-parsed ones.
  - API metadata provides complete affiliations (e.g. "Google Brain; Google (United States), Mountain View, United States").
  - HTML parser catches edge cases when API lacks data.
  - Unicode name normalization (`NFKD` → ASCII) ensures `Łukasz Kaiser` (HTML) matches `Lukasz Kaiser` (API).

- **HTTP proxy support**: `httpx.AsyncClient` now reads `HTTP_PROXY` / `HTTPS_PROXY` environment variables.

### Changed

- **Version**: 0.9.1 → 0.9.2

Wrapped up by Kimi (kimi-k2.6 via claude-code) on 2026-04-28

## [0.9.1] - 2026-04-28

### Fixed

- **IR Pipeline Equation LaTeX extraction**: Fixed duplicated Unicode math symbols in generated markdown equations.
  - Root cause: ar5iv HTML renders equations as both Unicode text (in `<span class="ltx_text">`) and LaTeX (in `<math><annotation encoding="application/x-tex">`); `_get_text()` concatenated both.
  - Fix: Added `_extract_equation_latex()` to prefer `<math>` annotation LaTeX exclusively, falling back to plain text only when no math annotations are present.
  - Affects: `HTMLBuilder._build_table()` for equation tables (`ltx_equationgroup`, `ltx_eqn_table`, `ltx_eqn_align`).

- **IR Pipeline Table formatting**: Fixed broken markdown table output with excessive blank lines in cells.
  - Root cause: `_tag_to_inlines()` converted whitespace-only `NavigableString` nodes (newlines/indentation inside `<td>`) into `TextIR("\n")` entries.
  - Fix: Filter out whitespace-only text nodes in `_tag_to_inlines()` before creating `TextIR`.

- **IR Pipeline Footnote rendering**: Fixed footnote markers and content being merged inline as unreadable text (e.g. `^1^11To illustrate...`).
  - Fix: `_process_footnote()` extracts only the marker as `SuperscriptIR`, queues content as `BlockQuoteIR`, and flushes after each paragraph block.

- **IR Pipeline Ordered list numbering**: Fixed all ordered list items rendering as `1.` instead of sequential numbers.
  - Fix: Pass index through `_emit_list_item()` and use `f"{prefix}{index + 1}. "` for ordered markers.

- **IR Pipeline Author affiliations in summary**: Added author affiliations to markdown header summary output.

### Changed

- **Version**: 0.9.0 → 0.9.1

Wrapped up by Kimi (kimi-k2.6 via claude-code) on 2026-04-28

## [0.9.0] - 2026-04-27

### Added

- **IR Pipeline Full Feature Parity**: The IR pipeline (`_process_arxiv_paper_ir`) now supports all features of the legacy pipeline, enabling direct equivalent replacement:
  - **arXiv API metadata**: Fetch and save submission date, author ordering, DOI, categories via Atom XML API
  - **paper.yml generation**: Complete metadata YAML with authors, affiliations, publication info, identifiers, URLs
  - **Image processing**: Download TeX source, extract images, resolve local paths in markdown output
  - **Affiliation enrichment**: Merge TeX-author affiliations into paper metadata when configured
  - **Reference/Appendix sidecars**: Three-file split (main + References + Appendix) via `_split_ir_sections`
  - **Summary with token count**: Formatted title/authors/sections/tokens header matching legacy output
  - **Recursive sections tree**: Indented section hierarchy in markdown output
  - **Abstract heading normalization**: Strip redundant HTML-generated "Abstract" heading via `_strip_abstract_heading`
  - **full IR-based structured JSON**: Sections now contain nested blocks with full typed IR structures

- **IR-based Structured JSON (schema v2.0)**: Replaced legacy `write_structured_bundle` with `JsonEmitter.write_bundle()`:
  - `paper.meta.json` — Metadata with SHA-256 content fingerprint
  - `paper.document.json` — Section tree with full typed IR blocks (paragraphs with inlines, figures with images/captions, tables with headers/rows, equations, etc.)
  - `paper.assets.json` — Deduplicated asset list with paths, TeX stems, figure indices
  - `paper.graph.json` — Heterogeneous graph (paper → section → block, block → next, paper → asset)
  - CSV exports for graph nodes and edges

- **`--version` CLI Flag**: Check installed version via `arxiv2md-beta --version`

### Changed

- **IR Pipeline is now default**: `arxiv2md-beta convert` uses the IR pipeline by default; use `--legacy` to fall back to the original pipeline
- **`JsonEmitter`**: Complete rewrite with `write_bundle()`, `build_graph()`, CSV export, and support for all export modes (meta/document/full/all)
- **`HTMLBuilder`**: Enhanced with `image_map`/`image_stem_map` for local image path resolution and front matter block processing
- **`convert.py`**: Reorganized with asset population from image maps, API metadata enrichment on `DocumentIR`, and streamlined structured export
- **Version**: 0.8.0 → 0.9.0

Wrapped up by deepseek-v4-pro (deepseek-v4-flash via claude-code) on 2026-04-27

## [0.8.0] - 2026-04-27

### Added

- **IR (Intermediate Representation) System**: Three-tier compiler architecture for paper parsing
  - **Frontend (Builders)**: `HTMLBuilder` (BeautifulSoup → `DocumentIR`) and `LaTeXBuilder` (Pandoc JSON AST → `DocumentIR`) convert raw sources to structured IR
  - **Middle-end (Transforms)**: Composable `PassPipeline` with 5 passes — `NumberingPass` (figure/table/equation/algorithms), `AnchorPass` (stable anchors), `SectionFilterPass` (include/exclude), `FigureReorderPass` (move to first citation), and `PassPipeline` for ordering
  - **Backend (Emitters)**: `MarkdownEmitter` (→ Markdown), `JsonEmitter` (→ structured JSON), `PlainTextEmitter` (→ plain text) serialize `DocumentIR` to target formats
  - **Data Model**: 9 Inline types + 11 Block types + 3 Asset types via Pydantic v2 discriminated unions (`type: Literal[...]`)
  - **Visitor Pattern**: `IRVisitor` + `walk()` for depth-first traversal, with built-in `NodeCounter`, `TextCollector`
  - **RawBlockIR / RawInlineIR**: Fallback nodes preserve original format (HTML/LaTeX) for unrecognized content
- **`--ir` CLI Flag**: Opt-in IR pipeline via `--ir` on `convert` and `batch` commands
- **Python API**: Full programmatic access to `HTMLBuilder`, `LaTeXBuilder`, `PassPipeline`, `MarkdownEmitter`, `JsonEmitter`, `PlainTextEmitter`
- **137 IR Unit Tests**: Comprehensive coverage of builders, emitters, transforms, models, and visitors

### Changed

- **Project Structure**: New `ir/` package with 20+ files organized as `builders/`, `transforms/`, `emitters/`
- **Version**: 0.7.1 → 0.8.0

Wrapped up by Claude Opus 4.6 (claude-code) on 2026-04-27

## [0.7.1] - 2026-04-14

### Added

- **Figure Reordering**: Images are now moved to immediately after the paragraph where they are first cited, improving readability when figures appear far from their first reference in the source HTML/LaTeX
  - Works for both HTML and LaTeX parsers via a unified Markdown post-processing step in `format_paper`
  - Multi-panel figures (e.g. `<div align="center">` with multiple `<img>` tags) move as a single block
  - Unreferenced figures remain at their original position

### Fixed

- **Table Misplacement**: Tables (`Table N`) are no longer incorrectly treated as figures during reordering
- **Figure Citation Matching**: Added support for `Figure [N](#figure-N)` style markdown links when locating the first citation

Wrapped up by Kimi (kimi-for-coding via kimi-cli) on 2026-04-14

## [0.7.0] - 2026-04-14

### Added

- **LaTeX Parser Enhancement**: Full feature parity with HTML parser
  - **File Splitting**: LaTeX mode now generates separate files (`xx.md`, `xx-References.md`, `xx-Appendix.md`)
  - **Table of Contents (TOC)**: Auto-generated TOC with section links for LaTeX output
  - **Section Structure Parsing**: Full hierarchy extraction from `\section`, `\subsection`, `\subsubsection`
  - **Citation Links**: `\cite{key}` converted to `[N](#ref-N)` format with working anchors
  - **Figure/Table/Equation Anchors**: `\label{fig:X}` generates `<a id="fig:X"></a>` for cross-referencing
  - **Section Filtering**: `--sections` and `--section-filter-mode` now work with LaTeX parser
  - **Bibliography Recognition**: Automatic detection of References/Bibliography sections
  - **Appendix Detection**: Recognizes `\appendix` command and `Appendix X` sections
  - **Markdown Beautification**: Enhanced table formatting, figure captions, code blocks, math display
  - **Structured Export**: Full support for `paper.*.json` exports in LaTeX mode

### Changed

- **LaTeX Ingestion**: Now uses `split_for_reference=True` and `include_toc=True` by default
- **CLI Parameters**: `--remove-refs`, `--remove-toc`, `--sections` now work with `--parser latex`
- **CLI Cache Flag**: Renamed `--no-use-cache` to `--no-cache` for simplicity

### Fixed

- **Result Cache Removed**: Eliminated result-level caching that incorrectly bound output directory paths; now only download-level caches (TeX source, HTML, PDF) are kept
- **Cache Propagation**: `--no-cache` now properly disables caching for TeX source, HTML, and PDF downloads across both parsers
- **SectionNode Shadowing Bug**: Fixed a variable name collision in `ingest_paper_latex` that caused `'SectionNode' object has no attribute 'strip'` when section filtering was active

## [0.6.3] - 2026-04-08

### Added

- **Citations**: Inline citation links now generate clickable anchors to specific reference entries.
  - Citations like `[7]` are converted to `[[7](#ref-7)]` format.
  - References in the bibliography get `<a id="ref-N"></a>` anchors.
  - This enables navigation from inline citations to their corresponding bibliography entries.

### Changed

- **Citations**: Changed citation output from plain text `[N]` to linked format `[[N](#ref-N)]`.

## [0.6.2] - 2026-04-08

### Fixed

- **Cache**: Fixed validation error when loading cached results after `IngestionResult` schema added `summary` and `sections_tree` fields. Bumped `CACHE_VERSION` from `"1.0"` to `"1.1"` to invalidate old cache entries automatically.
- **Cache**: Added `default=str` to `json.dumps()` in `async_write_json()` so `pathlib.Path` values in metadata (e.g., `paper_output_dir`) serialize correctly instead of raising `TypeError`.

## [0.6.1] - 2026-04-06

### Fixed

- **Tests**: `tests/benchmarks/test_performance.py` no longer passes `timer="time.perf_counter"` as a string to `pytest.mark.benchmark` (pytest-benchmark requires a callable; a string broke timer calibration).
- **Tests**: Mocked `fetch_arxiv_html` integration tests now call `use_cache=False` so results do not come from `~/.cache/arxiv2md-beta` and bypass the mocked HTTP layer.

### Changed

- **`__version__`**: Aligned `arxiv2md_beta.__version__` with `pyproject.toml` (was stale).

## [0.6.0] - 2026-04-04

### Added

- **Async image parallel processing**: `images/resolver.py` gained `process_images_async()`.
  - PDF-to-PNG conversions run in a `ProcessPoolExecutor` (CPU-bound).
  - Raster copies run via `asyncio.gather` with a thread pool and semaphore-controlled concurrency.
- **HTTP connection pool reuse**: `network/http.py` now exposes `get_http_client()` for a shared module-level `httpx.AsyncClient`, while `async_http_client()` is kept for scoped custom timeouts.
- **Async file I/O**: New `utils/aiofiles_compat.py` wraps `aiofiles` for non-blocking reads/writes; integrated into `network/fetch.py` and `cli/output_finalize.py`.
- **Performance monitoring**: New `utils/metrics.py` provides `timed_operation` / `async_timed_operation` context managers; wired into `run_convert_flow`, `run_batch_flow`, `run_images_flow`, `run_paper_yml_flow`, and `ingest_paper_latex`.
- **Compiled regex patterns**: Module-level pre-compiled regexes in `output/formatter.py`, `latex/parser.py`, and `html/markdown.py` to reduce CPU overhead during parsing.

### Changed

- **CLI runner split**: `cli/runner.py` (369 lines) refactored into `cli/runner/` subpackage:
  - `base.py` – shared helpers (`merge_convert_params`)
  - `convert.py` – convert flow
  - `images.py` – images flow
  - `batch.py` – batch flow
  - `paper_yml.py` – paper-yml flow
- **Exception handling refined**: Replaced overly broad `except Exception` with specific types (`Arxiv2mdError`, `httpx.*`, `OSError`, `ValueError`, etc.) in `cli/runner/`, `network/fetch.py`, `images/resolver.py`, and `latex/parser.py`.
- Added `aiofiles>=24.0.0` to core dependencies.

### Fixed

- Tests updated to `await` the now-async `write_split_markdown_sidecars` and `write_result_json_sidecar` helpers.

## [0.5.0] - 2026-04-03

### Added

- **Local HTML file ingestion**: Support for processing locally saved HTML papers (e.g., from Science.org, IEEE, ACM).
  - New `LocalHtmlQuery` schema and `local_html.py` ingestion pipeline.
  - Auto-detects HTML files by extension (.html, .htm) or path pattern.
  - Extracts title, authors, abstract, and sections from HTML structure.
  - Copies associated files (images) from `_files/` or `.files/` directories.
  - CLI help text updated to mention local HTML file support.

### Changed

- **Citation format**: Changed from `*N*` to `[N]` for better readability and standard academic formatting.
- **External citation links**: Removed URL from citation links (e.g., `[1]` instead of `[*1*](https://...)`).
  - Supports arXiv bib links (`#bib.*`), Science.org collateral links (`#core-collateral-R*`), and common citation patterns.
- **Figure rendering**: Improved figure output format with proper Markdown image syntax and blockquote caption.

### Fixed

- **Content extraction for local HTML**: Fixed `_collect_content_until_next_heading` to properly handle headings with nested elements (e.g., `<i>` inside `<h4>`).
- **Duplicate content**: Fixed nested section content being collected twice in parent sections.
- **`div role="paragraph"`**: Added support for Science.org HTML paragraph structure.

## [0.4.1] - 2026-04-03

### Fixed

- **TeX image order**: Strip ``\affiliation[...]{...}`` blocks before enumerating ``\includegraphics``. Fairmeta / NeurIPS-style papers put institution logos (e.g. ``unc_logo``) in affiliations; those are not ar5iv numbered figures. Counting them shifted ``image_map[0]`` so opaque HTML assets (``xN.png``) paired with the wrong file (often the first affiliation logo).

## [0.4.0] - 2026-04-03

### Added

- **TeX author affiliations**: Parse ICML (`\icmlauthor` / `\icmlaffiliation`), IEEE, and common `\author` layouts from expanded TeX; merge into metadata when `ingestion.enrich_affiliations_from_tex` is true (default in `default_config.yml`). Implemented in `latex/author_affiliations.py` and `output/metadata_tex.py`.
- **`paper.yml` merge**: `merge_paper_yml_preserve_user_fields` keeps user-added keys when re-running conversion (fresh API output wins on overlap; missing keys preserved).
- Tests: `test_tex_image_order.py`, `test_author_affiliations.py`, `test_metadata_tex.py`; extra Markdown figure-order coverage in `test_markdown.py`.

### Fixed

- **Figure images vs ar5iv HTML**: ar5iv renames raster assets to `x1.png`, `x2.png`, … which do not match TeX filenames. Positional pairing then depended on TeX `\includegraphics` order; **logos inside `\icmltitle{...}` / `\title{...}`** were counted first while those graphics are often absent from numbered HTML figures, shifting every caption. TeX parsing now **strips title blocks** before enumerating graphics so `image_map` indices align with body figures.
- **HTML → Markdown**: Raster paths prefer matching `<img src>` basename/stem via `stem_to_image_path`; shared `used_image_indices` avoids reusing slots; smallest-unused index only when the URL is opaque.
- **Images resolver**: Register `source_image_path.name` in the stem map when the processed output basename differs.

### Changed

- Settings: `ingestion.enrich_affiliations_from_tex`; CLI runner and HTML ingestion wire TeX enrichment; `metadata.py` save path uses merge when file exists.

## [0.3.0] - 2026-03-25

### Changed (breaking)

- **Package layout**: Public modules are reorganized into subpackages. Update imports, for example:
  - `arxiv2md_beta.query_parser` → `arxiv2md_beta.query` (or `arxiv2md_beta.query.parser`)
  - `arxiv2md_beta.fetch` / `arxiv_api` / `crossref_api` → `arxiv2md_beta.network.*`
  - `arxiv2md_beta.output_layout` / `output_formatter` / `paper_metadata` → `arxiv2md_beta.output.*`
  - `arxiv2md_beta.image_resolver` / `image_extract` → `arxiv2md_beta.images.*`
  - `arxiv2md_beta.html_parser` / `markdown` / `sections` → `arxiv2md_beta.html.*`
  - `arxiv2md_beta.latex_parser` / `tex_source` → `arxiv2md_beta.latex.*`
  - `arxiv2md_beta.ingestion` / `html_ingestion` / `latex_ingestion` / `local_ingestion` → `arxiv2md_beta.ingestion.*`
- **CLI**: Entry point unchanged (`arxiv2md-beta`); implementation lives under `arxiv2md_beta.cli`.

### Added

- `CHANGELOG.md` for release notes.

### Fixed

- Lint: missing `shutil` import in local ingestion; minor unused imports/variables in network/latex/html.
- **Git**: `.gitignore` rule `output/` accidentally ignored the Python package `arxiv2md_beta/output/`; only repository-root `/output/` is ignored now (for local conversion output).
